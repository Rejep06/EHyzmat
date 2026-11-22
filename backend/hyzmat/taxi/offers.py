from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.catalog.models import AssignmentMode, Workflow
from hyzmat.core.errors import DomainError
from hyzmat.orders.models import InvitationStatus, OrderStatus

from . import services
from .models import MAX_ETA_SECONDS, Offer, OfferStatus


def _offers(order):
    return Offer.objects.filter(invitation__order=order).select_related(
        "invitation__search_round", "invitation__executor", "agreement", "executor_profile"
    )


def offers_for(order, actor):
    queryset = _offers(order).filter(invitation__search_round__number=order.search_round)
    if actor.pk != order.client_id:
        queryset = queryset.filter(invitation__executor=actor)
    return queryset


def close_offers(round_, now, *, executor_id=None):
    queryset = Offer.objects.filter(invitation__search_round=round_, status=OfferStatus.OPEN)
    if executor_id is not None:
        queryset = queryset.filter(invitation__executor_id=executor_id)
    queryset.update(status=OfferStatus.CLOSED, resolved_at=now)


def _assert_invitation_active(order, invitation, now):
    from hyzmat.orders.matching import expired_invitation_error

    round_ = invitation.search_round
    if (
        order.workflow != Workflow.TAXI
        or order.assignment_mode != AssignmentMode.BIDDING
        or order.status != OrderStatus.NEGOTIATING
        or order.search_round != round_.number
        or round_.closed_at is not None
        or round_.expires_at <= now
        or invitation.status != InvitationStatus.PENDING
        or invitation.expires_at <= now
    ):
        raise expired_invitation_error()


def _assert_base_version(order, invitation, version):
    if version != invitation.agreement_version or version != order.pending_agreement_version:
        raise DomainError("STALE_VERSION", "Версия условий изменилась.", status_code=412)


def make_offer(
    *,
    order_id,
    actor,
    expected_version,
    idempotency_key,
    search_round,
    agreement_version,
    amount_minor,
    eta_seconds,
):
    from hyzmat.orders import matching
    from hyzmat.orders.commands import bump_order, execute_command, expect_version, lock_order
    from hyzmat.orders.events import record_event

    def operation():
        order = lock_order(order_id)
        invitation = (
            order.invitations.filter(executor=actor, search_round__number=search_round)
            .select_related("search_round")
            .first()
        )
        if invitation is None:
            raise NotFound()
        now = timezone.now()
        _assert_invitation_active(order, invitation, now)
        expect_version(order, expected_version)
        _assert_base_version(order, invitation, agreement_version)
        if Offer.objects.filter(invitation=invitation).exists():
            raise DomainError(
                "INVALID_TRANSITION", "Предложение этого водителя уже отправлено.", status_code=409
            )
        if type(eta_seconds) is not int or not 0 <= eta_seconds <= MAX_ETA_SECONDS:
            raise DomainError("BAD_REQUEST", "Укажите ожидаемое время подачи в секундах.")
        service = matching.verify_candidate(
            order, actor, now, executor_service_id=invitation.executor_service_id
        )
        now = timezone.now()
        _assert_invitation_active(order, invitation, now)
        agreement = services.bid_agreement(order, actor, amount_minor)
        rules = order.taxi.pricing_snapshot.get("rules", {})
        offer_seconds = rules.get("offer_seconds", getattr(settings, "HYZMAT_TAXI_OFFER_SECONDS", 120))
        # A prompt driver response opens a full client-confirmation window, capped by search.
        # Legacy orders retain their original invitation deadline.
        expires_at = min(
            invitation.search_round.expires_at,
            now + timedelta(seconds=offer_seconds),
        )
        if rules:
            invitation.expires_at = expires_at
            invitation.save(update_fields=["expires_at"])
        else:
            expires_at = min(expires_at, invitation.expires_at)
        offer = Offer.objects.create(
            invitation=invitation,
            agreement=agreement,
            executor_profile=service.profile,
            eta_seconds=eta_seconds,
            created_at=now,
            expires_at=expires_at,
        )
        bump_order(order)
        record_event(
            order,
            "offer.created",
            actor=actor,
            entity_id=offer.pk,
            entity_version=1,
            payload={"order_id": str(order.pk)},
            recipients=(order.client_id, actor.pk),
        )
        return order

    return execute_command(
        actor=actor,
        command="orders.make-offer",
        idempotency_key=idempotency_key,
        payload={
            "order_id": str(order_id),
            "expected_version": expected_version,
            "search_round": search_round,
            "agreement_version": agreement_version,
            "amount_minor": amount_minor,
            "eta_seconds": eta_seconds,
        },
        operation=operation,
    )


def select_offer(
    *, order_id, actor, expected_version, idempotency_key, offer_id, search_round, agreement_version
):
    from hyzmat.orders import matching
    from hyzmat.orders.commands import assign_candidate, execute_command, expect_version, lock_order

    def operation():
        order = lock_order(order_id)
        if order.client_id != actor.pk:
            raise NotFound()
        offer = _offers(order).filter(pk=offer_id).first()
        if offer is None:
            raise NotFound()
        if search_round != order.search_round or search_round != offer.search_round:
            raise matching.expired_invitation_error()
        if order.assignments.filter(released_at__isnull=True).exists():
            raise matching.already_assigned_error()
        now = timezone.now()
        _assert_invitation_active(order, offer.invitation, now)
        if offer.status != OfferStatus.OPEN or offer.expires_at <= now:
            raise matching.expired_invitation_error()
        expect_version(order, expected_version)
        _assert_base_version(order, offer.invitation, offer.invitation.agreement_version)
        if agreement_version != offer.agreement_version:
            raise DomainError("STALE_VERSION", "Версия предложения изменилась.", status_code=412)

        def accept_terms(locked_order, executor):
            resolved_at = timezone.now()
            if offer.expires_at <= resolved_at:
                raise matching.expired_invitation_error()
            services.accept_bid_terms(
                locked_order, offer.agreement, executor=executor, passenger=actor
            )
            offer.status = OfferStatus.SELECTED
            offer.resolved_at = resolved_at
            offer.save(update_fields=["status", "resolved_at"])

        return assign_candidate(
            order,
            offer.invitation,
            offer.invitation.executor,
            now,
            accept_terms=accept_terms,
            actor=actor,
        )

    return execute_command(
        actor=actor,
        command="orders.select-offer",
        idempotency_key=idempotency_key,
        payload={
            "order_id": str(order_id),
            "expected_version": expected_version,
            "offer_id": str(offer_id),
            "search_round": search_round,
            "agreement_version": agreement_version,
        },
        operation=operation,
    )


def expire_offers(*, limit=1000):
    """Lock each order before changing its offers, matching assignment lock order."""
    from django.db import transaction
    from hyzmat.orders.models import Order

    now = timezone.now()
    ids = list(Offer.objects.filter(status=OfferStatus.OPEN, expires_at__lte=now)
               .order_by("expires_at").values_list("invitation__order_id", flat=True)[:limit])
    closed = 0
    for order_id in dict.fromkeys(ids):
        with transaction.atomic():
            order = Order.objects.select_for_update(skip_locked=True).filter(pk=order_id).first()
            if order is None:
                continue
            closed += Offer.objects.filter(invitation__order_id=order_id,
                status=OfferStatus.OPEN, expires_at__lte=timezone.now()).update(
                    status=OfferStatus.CLOSED, resolved_at=timezone.now())
    return closed
