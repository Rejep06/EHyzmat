import json
from datetime import timedelta
from hashlib import sha256

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import BigIntegerField, F, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.access_control.authorization import is_restricted
from hyzmat.audit.services import record_event
from hyzmat.core.errors import DomainError

from .models import (
    MAX_MONEY,
    PaymentEventKind,
    PaymentEventOutcome,
    PaymentIntent,
    PaymentIntentStatus,
    PaymentRefund,
    PaymentTransaction,
    PaymentWebhookEvent,
)
from .providers import test_provider

INTENT_WINDOW = timedelta(minutes=15)
MAX_CLOCK_SKEW = timedelta(minutes=5)
WEBHOOK_BATCH_SIZE = 25


def intent_history(actor):
    queryset = PaymentIntent.objects.filter(user=actor)
    return queryset.filter(is_test=False) if settings.ENVIRONMENT == "production" else queryset


def _receipt_totals(queryset):
    return queryset.annotate(
        refunded_minor=Coalesce(
            Sum("refunds__amount_minor"), Value(0), output_field=BigIntegerField()
        )
    )


def intent_receipts(actor):
    return _receipt_totals(PaymentTransaction.objects.filter(intent__in=intent_history(actor)))


def ledger(*, synthetic=False):
    if synthetic and settings.ENVIRONMENT not in {"development", "test"}:
        return PaymentTransaction.objects.none()
    return _receipt_totals(PaymentTransaction.objects.filter(is_test=synthetic))


def reconciliation_events(*, synthetic=False):
    queryset = PaymentWebhookEvent.objects.filter(intent__is_test=synthetic)
    if synthetic and settings.ENVIRONMENT not in {"development", "test"}:
        return queryset.none()
    return queryset


def _lock_actor(user_id):
    return get_user_model().objects.select_for_update(no_key=True).get(pk=user_id)


def _conflict():
    return DomainError(
        "IDEMPOTENCY_CONFLICT",
        "Идентификатор уже использован с другими параметрами.",
        status_code=409,
    )


@transaction.atomic
def create_intent(actor, plan_version_id, key, *, provider=None):
    from hyzmat.billing.policy import purchase_version

    provider = provider or test_provider()
    actor = _lock_actor(actor.pk)
    if not actor.is_active or is_restricted(actor, "billing.purchase"):
        raise DomainError("FORBIDDEN_SCOPE", "Покупка недоступна.", status_code=403)
    existing = PaymentIntent.objects.filter(user=actor, key=key).first()
    if existing is not None:
        if (existing.plan_version_id != plan_version_id or existing.provider != provider.code
                or existing.payee != provider.payee or existing.is_test != provider.is_test):
            raise _conflict()
        return existing, False

    now = timezone.now()
    if not provider.is_test and PaymentIntent.objects.filter(
        user=actor, is_test=False, created_at__gt=now - timedelta(hours=1)
    ).count() >= 10:
        raise DomainError("RATE_LIMITED", "Слишком много попыток покупки.", status_code=429, retryable=True)
    plan_version = purchase_version(plan_version_id, now=now, for_test=provider.is_test)
    if not 1 <= plan_version.price_minor <= MAX_MONEY:
        raise DomainError("BAD_REQUEST", "Сумма тарифа вне допустимого диапазона.")
    return (
        PaymentIntent.objects.create(
            user=actor,
            key=key,
            plan_version=plan_version,
            provider=provider.code,
            payee=provider.payee,
            amount_minor=plan_version.price_minor,
            currency=plan_version.currency,
            is_test=provider.is_test,
            created_at=now,
            expires_at=now + INTENT_WINDOW,
        ),
        True,
    )


def _digest(data):
    values = {
        **data,
        "intent_id": str(data["intent_id"]),
        "occurred_at": data["occurred_at"].isoformat(),
    }
    return sha256(json.dumps(values, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _event_lock(event):
    actor_id = PaymentIntent.objects.values_list("user_id", flat=True).get(pk=event.intent_id)
    _lock_actor(actor_id)
    return PaymentIntent.objects.select_for_update().get(pk=event.intent_id)


def _set_outcome(event, outcome, code=""):
    if (event.outcome, event.result_code) != (outcome, code):
        event.outcome = outcome
        event.result_code = code
        event.save(update_fields=("outcome", "result_code"))


def _review(event, code):
    _set_outcome(event, PaymentEventOutcome.REVIEW_REQUIRED, code)


def _set_intent_status(intent, status):
    intent.status = status
    intent.version += 1
    intent.save(update_fields=("status", "version"))


def _constraint(exc):
    return getattr(getattr(exc.__cause__, "diag", None), "constraint_name", None)


def _capture(intent, event):
    from hyzmat.billing.entitlements import grant_paid_period

    if (
        event.amount_minor != intent.amount_minor
        or event.fee_minor + event.insurance_transit_minor > event.amount_minor
        or not intent.created_at <= event.occurred_at < intent.expires_at
    ):
        _review(event, "PAYMENT_DETAILS_MISMATCH")
        return
    existing = PaymentTransaction.objects.filter(intent=intent).first()
    if existing is not None:
        if (
            existing.external_transaction_id == event.external_transaction_id
            and existing.confirmed_at == event.occurred_at
            and existing.fee_minor == event.fee_minor
            and existing.insurance_transit_minor == event.insurance_transit_minor
        ):
            _set_outcome(event, PaymentEventOutcome.APPLIED)
        else:
            _review(event, "PAYMENT_REFERENCE_CONFLICT")
        return
    try:
        with transaction.atomic():
            payment = PaymentTransaction.objects.create(
                intent=intent,
                event=event,
                provider=event.provider,
                external_transaction_id=event.external_transaction_id,
                amount_minor=event.amount_minor,
                fee_minor=event.fee_minor,
                insurance_transit_minor=event.insurance_transit_minor,
                currency=event.currency,
                confirmed_at=event.occurred_at,
                is_test=intent.is_test,
            )
    except IntegrityError as exc:
        if _constraint(exc) != "payments_external_transaction_unique":
            raise
        _review(event, "PAYMENT_REFERENCE_CONFLICT")
        return

    grant_paid_period(
        intent.user_id,
        intent.plan_version,
        payment_reference=payment.pk,
        is_test=payment.is_test,
    )
    _set_intent_status(intent, PaymentIntentStatus.CONFIRMED)
    _set_outcome(event, PaymentEventOutcome.APPLIED)
    record_event("payment.capture.confirmed", "PaymentTransaction", payment.pk)


def _refund(intent, event):
    from hyzmat.billing.entitlements import revoke_paid_period

    payment = PaymentTransaction.objects.filter(
        provider=event.provider, external_transaction_id=event.external_transaction_id
    ).first()
    if payment is None:
        if PaymentTransaction.objects.filter(intent=intent).exists():
            _review(event, "PAYMENT_REFERENCE_CONFLICT")
        return
    if payment.intent_id != intent.pk or payment.confirmed_at > event.occurred_at:
        _review(event, "PAYMENT_REFERENCE_CONFLICT")
        return

    prior = PaymentRefund.objects.filter(
        provider=event.provider, external_refund_id=event.external_refund_id
    ).first()
    if prior is not None:
        if (
            prior.payment_id == payment.pk
            and prior.amount_minor == event.amount_minor
            and prior.confirmed_at == event.occurred_at
        ):
            _set_outcome(event, PaymentEventOutcome.APPLIED)
        else:
            _review(event, "PAYMENT_REFERENCE_CONFLICT")
        return

    refunded = payment.refunds.aggregate(total=Sum("amount_minor"))["total"] or 0
    total = refunded + event.amount_minor
    if total > payment.amount_minor:
        _review(event, "PAYMENT_DETAILS_MISMATCH")
        return
    try:
        with transaction.atomic():
            refund = PaymentRefund.objects.create(
                payment=payment,
                event=event,
                provider=event.provider,
                external_refund_id=event.external_refund_id,
                amount_minor=event.amount_minor,
                currency=event.currency,
                confirmed_at=event.occurred_at,
                is_test=payment.is_test,
            )
    except IntegrityError as exc:
        if _constraint(exc) != "payments_external_refund_unique":
            raise
        _review(event, "PAYMENT_REFERENCE_CONFLICT")
        return

    status = PaymentIntentStatus.PARTIALLY_REFUNDED
    if total == payment.amount_minor:
        revoke_paid_period(payment.pk)
        status = PaymentIntentStatus.REFUNDED
    _set_intent_status(intent, status)
    _set_outcome(event, PaymentEventOutcome.APPLIED)
    record_event("payment.refund.confirmed", "PaymentRefund", refund.pk)


def _apply(intent, event):
    if (
        event.currency != intent.currency
        or event.payee != intent.payee
        or event.amount_minor > intent.amount_minor
        or event.occurred_at < intent.created_at
        or event.occurred_at > event.received_at + MAX_CLOCK_SKEW
    ):
        _review(event, "PAYMENT_DETAILS_MISMATCH")
    elif event.kind == PaymentEventKind.CAPTURED:
        _capture(intent, event)
    else:
        _refund(intent, event)


def _apply_waiters(intent):
    events = PaymentWebhookEvent.objects.filter(
        intent=intent,
        outcome=PaymentEventOutcome.WAITING_CAPTURE,
        kind=PaymentEventKind.REFUNDED,
    ).order_by("occurred_at", "pk")[:WEBHOOK_BATCH_SIZE]
    for event in events:
        _apply(intent, event)


@transaction.atomic
def record_webhook(provider, data):
    event_data = dict(data)
    intent_id = event_data.pop("intent_id")
    digest = _digest(data)
    event_id = event_data.pop("external_event_id")
    intent = (
        PaymentIntent.objects.filter(pk=intent_id, provider=provider.code, is_test=provider.is_test)
        .values("user_id")
        .first()
    )
    if intent is None:
        raise NotFound()
    _lock_actor(intent["user_id"])
    locked_intent = PaymentIntent.objects.select_for_update().get(pk=intent_id)
    event, created = PaymentWebhookEvent.objects.get_or_create(
        provider=provider.code,
        external_event_id=event_id,
        defaults={
            **event_data,
            "intent": locked_intent,
            "fingerprint": digest,
            "outcome": PaymentEventOutcome.WAITING_CAPTURE,
        },
    )
    if not created:
        if event.fingerprint != digest:
            raise _conflict()
        return event
    _apply(locked_intent, event)
    if event.kind == PaymentEventKind.CAPTURED and event.outcome == PaymentEventOutcome.APPLIED:
        _apply_waiters(locked_intent)
    return event


@transaction.atomic
def _expire_intents(limit):
    rows = (
        PaymentIntent.objects.select_for_update(skip_locked=True)
        .filter(expires_at__lte=timezone.now(), status=PaymentIntentStatus.PENDING)
        .order_by("expires_at", "pk")
    )
    if settings.ENVIRONMENT == "production":
        rows = rows.filter(is_test=False)
    ids = list(rows.values_list("pk", flat=True)[:limit])
    return PaymentIntent.objects.filter(pk__in=ids).update(
        status=PaymentIntentStatus.EXPIRED, version=F("version") + 1
    )


@transaction.atomic
def _reconcile_event(event_id):
    event = PaymentWebhookEvent.objects.get(pk=event_id)
    intent = _event_lock(event)
    event.refresh_from_db(fields=("outcome", "result_code"))
    if event.outcome != PaymentEventOutcome.WAITING_CAPTURE:
        return False
    _apply(intent, event)
    return event.outcome != PaymentEventOutcome.WAITING_CAPTURE


def reconcile_pending(*, limit=100):
    if not 1 <= limit <= 1000:
        raise ValueError("Worker batch size must be between 1 and 1000.")
    changed = _expire_intents(limit)
    pending = PaymentWebhookEvent.objects.filter(
        intent__transaction__isnull=False,
        outcome=PaymentEventOutcome.WAITING_CAPTURE,
        kind=PaymentEventKind.REFUNDED,
    ).order_by("occurred_at", "pk")
    if settings.ENVIRONMENT == "production":
        pending = pending.filter(intent__is_test=False)
    event_ids = list(pending.values_list("pk", flat=True)[:limit])
    return changed + sum(_reconcile_event(event_id) for event_id in event_ids)
