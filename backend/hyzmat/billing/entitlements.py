from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.db.models import Exists, Max, OuterRef, Q
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.access_control.authorization import is_restricted
from hyzmat.core.errors import DomainError
from hyzmat.notifications.models import EventTopic, OutboxEvent

from .models import (
    EntitlementGrant,
    ManualAccessGrant,
    MigrationGraceGrant,
    Plan,
    PlanCode,
    PlanVersionStatus,
    SubscriptionPeriod,
    TrialGrant,
)

EXECUTOR_PLANS = (PlanCode.EXECUTOR_STANDARD, PlanCode.EXECUTOR_PRO)


def _identity_pk(user):
    return getattr(user, "pk", user)


def paid_periods():
    rows = SubscriptionPeriod.objects.all()
    if settings.ENVIRONMENT == "production":
        rows = rows.filter(is_test=False)
    return rows


def _in_interval(now):
    return Q(starts_at__lte=now, ends_at__gt=now)


def _valid_grants(now, plan_codes):
    return EntitlementGrant.objects.filter(
        _in_interval(now), plan_id__in=plan_codes, revoked_at__isnull=True
    )


def _valid_paid(now, plan_codes):
    return paid_periods().filter(
        _in_interval(now), plan_version__plan_id__in=plan_codes, revoked_at__isnull=True
    )


def standard_access_filter(user_field, now=None, policy=None):
    from .policy import enforcement_enabled

    if not enforcement_enabled(policy):
        return Q()

    now = now or timezone.now()
    user = {"user_id": OuterRef(user_field)}
    return (
        Q(Exists(TrialGrant.objects.filter(_in_interval(now), **user)))
        | Q(Exists(MigrationGraceGrant.objects.filter(_in_interval(now), **user)))
        | Q(Exists(_valid_grants(now, EXECUTOR_PLANS).filter(**user)))
        | Q(Exists(_valid_paid(now, EXECUTOR_PLANS).filter(**user)))
    )


def standard_allowed(user, now=None, policy=None):
    condition = standard_access_filter("pk", now=now, policy=policy)
    if not condition:
        return True
    return get_user_model().objects.filter(condition, pk=_identity_pk(user)).exists()


def require_standard(user, now=None):
    if not standard_allowed(user, now=now):
        raise DomainError(
            "ENTITLEMENT_REQUIRED",
            "Для нового назначения нужен действующий доступ Standard.",
            status_code=403,
        )


def has_pro_access(user, plan_code, now=None):
    if (
        plan_code not in (PlanCode.CLIENT_PRO, PlanCode.EXECUTOR_PRO)
        or not user.is_authenticated
        or not user.is_active
        or is_restricted(user, "subscriptions.pro.use")
    ):
        return False
    now = now or timezone.now()
    return (
        _valid_paid(now, (plan_code,)).filter(user=user).exists()
        or _valid_grants(now, (plan_code,)).filter(user=user).exists()
    )


def entitlement_events(user_ids, *, actor_id=None, correlation_id=None):
    if not user_ids:
        return
    if not connection.in_atomic_block:
        raise RuntimeError("Entitlement events require a business transaction.")
    # UPSERT serializes concurrent changes to a user's event sequence.
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO billing_entitlementrevision (user_id, version)
            SELECT user_id, 1 FROM unnest(%s::uuid[]) AS user_id ORDER BY user_id
            ON CONFLICT (user_id) DO UPDATE
            SET version = billing_entitlementrevision.version + 1
            RETURNING user_id, version
            """,
            [sorted(set(user_ids))],
        )
        revisions = cursor.fetchall()
    OutboxEvent.objects.bulk_create(
        [
            OutboxEvent(
                topic=EventTopic.ENTITLEMENTS_CHANGED,
                entity_id=user_id,
                entity_version=version,
                recipient_ids=[user_id],
                actor_id=actor_id,
                correlation_id=correlation_id,
            )
            for user_id, version in revisions
        ]
    )


def entitlement_event(user_id, *, actor_id=None, correlation_id=None):
    entitlement_events((user_id,), actor_id=actor_id, correlation_id=correlation_id)


@transaction.atomic
def start_trial(user_id, starts_at):
    from .policy import configuration

    existing = TrialGrant.objects.filter(user_id=user_id).first()
    if existing is not None:
        return existing
    cfg = configuration(lock=True)
    grant, created = TrialGrant.objects.get_or_create(
        user_id=user_id,
        defaults={"starts_at": starts_at, "ends_at": starts_at + timedelta(days=cfg.trial_days)},
    )
    if created:
        entitlement_event(user_id)
    return grant


def _lock_user(user_id):
    try:
        return get_user_model().objects.select_for_update(no_key=True).get(pk=user_id)
    except get_user_model().DoesNotExist as exc:
        raise NotFound() from exc


def _max_end(rows, now):
    return rows.filter(ends_at__gt=now, revoked_at__isnull=True).aggregate(end=Max("ends_at"))[
        "end"
    ]


@transaction.atomic
def grant_paid_period(user_id, plan_version, *, payment_reference, now=None, is_test=False):
    now = now or timezone.now()
    user = _lock_user(user_id)
    prior = SubscriptionPeriod.objects.filter(payment_reference=payment_reference).first()
    if prior is not None:
        if (
            prior.user_id != user.pk
            or prior.plan_version_id != plan_version.pk
            or prior.is_test != is_test
        ):
            raise DomainError(
                "IDEMPOTENCY_CONFLICT", "Платёж уже связан с другим периодом.", status_code=409
            )
        return prior
    if plan_version.status != PlanVersionStatus.APPROVED or plan_version.effective_at > now:
        raise DomainError("INVALID_TRANSITION", "Версия тарифа ещё не действует.", status_code=409)
    if is_test and settings.ENVIRONMENT == "production":
        raise DomainError("PROVIDER_UNAVAILABLE", "Тестовый платёж недоступен.", status_code=503)
    family = EXECUTOR_PLANS if plan_version.plan_id in EXECUTOR_PLANS else (plan_version.plan_id,)
    previous = _max_end(
        SubscriptionPeriod.objects.filter(
            user=user, plan_version__plan_id__in=family, is_test=is_test
        ),
        now,
    )
    starts_at = previous or now
    period = SubscriptionPeriod.objects.create(
        user=user,
        plan_version=plan_version,
        starts_at=starts_at,
        ends_at=starts_at + timedelta(days=plan_version.duration_days),
        payment_reference=payment_reference,
        is_test=is_test,
    )
    entitlement_event(user.pk)
    return period


@transaction.atomic
def revoke_paid_period(payment_reference, *, now=None):
    period = SubscriptionPeriod.objects.filter(payment_reference=payment_reference).first()
    if period is None:
        return None
    _lock_user(period.user_id)
    period.refresh_from_db(fields=("revoked_at",))
    if period.revoked_at is None:
        period.revoked_at = now or timezone.now()
        period.save(update_fields=["revoked_at"])
        entitlement_event(period.user_id)
    return period


def issue_manual_grant(actor, *, user_id, plan_code, duration_days, reason, correlation_id=None):
    user = _lock_user(user_id)
    if plan_code == PlanCode.CLIENT_FREE or plan_code not in PlanCode.values:
        raise DomainError("BAD_REQUEST", "Для этого тарифа не нужен ручной доступ.")
    now = timezone.now()
    plan, _ = Plan.objects.get_or_create(code=plan_code)
    paid_end = _max_end(
        paid_periods().filter(user=user, plan_version__plan=plan, is_test=False), now
    )
    manual_end = _max_end(EntitlementGrant.objects.filter(user=user, plan=plan), now)
    start = max(filter(None, (now, paid_end, manual_end)))
    entitlement = EntitlementGrant.objects.create(
        user=user, plan=plan, starts_at=start, ends_at=start + timedelta(days=duration_days)
    )
    grant = ManualAccessGrant.objects.create(
        entitlement=entitlement, granted_by=actor, reason=reason
    )
    entitlement_event(user.pk, actor_id=actor.pk, correlation_id=correlation_id)
    return grant


def revoke_manual_grant(actor, *, grant, expected_version, correlation_id=None):
    from .commands import expect_version

    _lock_user(grant.entitlement.user_id)
    entitlement = grant.entitlement
    entitlement.refresh_from_db()
    expect_version(entitlement.version, expected_version)
    if entitlement.revoked_at is not None:
        raise DomainError("INVALID_TRANSITION", "Ручной доступ уже отозван.", status_code=409)
    entitlement.revoked_at = timezone.now()
    entitlement.version += 1
    entitlement.save(update_fields=["revoked_at", "version"])
    entitlement_event(entitlement.user_id, actor_id=actor.pk, correlation_id=correlation_id)
    return grant
