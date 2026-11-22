from django.utils import timezone

from hyzmat.access_control.authorization import restricted_actions
from hyzmat.core.errors import DomainError
from hyzmat.orders.models import OrderStatus

from .models import DeliveryAgreementKind, DeliveryPhase
from .proof_models import ProofStage
from .services import CHANGEABLE_STATUSES, PROOF_PHASES, first_failed_contact

ACTIVE_ASSIGNMENT_STATUSES = (
    OrderStatus.ASSIGNED,
    OrderStatus.EN_ROUTE,
    OrderStatus.ARRIVED,
    OrderStatus.IN_PROGRESS,
)
HANDOVER_PHASES = (DeliveryPhase.IN_TRANSIT, DeliveryPhase.RECIPIENT_UNAVAILABLE)
PROOF_ACTIONS = {
    ProofStage.PICKUP: "pickup-proof",
    ProofStage.HANDOVER: "handover-proof",
    ProofStage.RETURN: "return-proof",
}


def active_courier(order, actor):
    return (
        order.status in ACTIVE_ASSIGNMENT_STATUSES
        and order.assignments.filter(
            executor=actor, search_round__number=order.search_round, released_at__isnull=True
        ).exists()
    )


def _parcel(parcel, *, private):
    if private:
        return parcel
    return {**parcel, "description": None, "declared_value_minor": None}


def _proof_stage(order):
    for stage, (status, phases) in PROOF_PHASES.items():
        if order.status == status and order.delivery.phase in phases:
            return stage
    return None


def detail_projection(order, *, private, owner):
    from hyzmat.orders.queries import route_area

    detail = order.delivery
    can_see_recipient = private and (owner or detail.phase != DeliveryPhase.RETURNING)
    return {
        "phase": detail.phase,
        "outcome": detail.outcome,
        "pickup": detail.pickup if private else None,
        "dropoff": detail.dropoff if can_see_recipient else None,
        "pickup_area": route_area(detail.pickup),
        "dropoff_area": route_area(detail.dropoff),
        "sender": detail.sender if private else None,
        "recipient": detail.recipient if can_see_recipient else None,
        "parcel": _parcel(detail.parcel, private=private),
        "comment": detail.comment if private else None,
        "proof_stage": _proof_stage(order) if private else None,
        **{
            field: getattr(detail, field)
            for field in (
                "en_route_at",
                "arrived_at",
                "picked_up_at",
                "in_transit_at",
                "waiting_since",
                "recipient_unavailable_at",
                "returning_at",
                "ended_at",
                "cancelled_at",
            )
        },
        "cancel_reason": detail.cancel_reason if private else None,
        "recipient_unavailable_reason": detail.recipient_unavailable_reason if private else None,
    }


def agreement_projection(agreement, actor):
    order = agreement.order
    owner = order.client_id == actor.pk
    private = owner or (
        agreement.version in (order.active_agreement_version, order.pending_agreement_version)
        and active_courier(order, actor)
    )
    snapshot = dict(agreement.snapshot)
    if not private:
        for field in (
            "pickup",
            "dropoff",
            "sender",
            "recipient",
            "comment",
            "note",
            "return_reason",
            "return_target",
            "custom_fields",
        ):
            snapshot[field] = None
        snapshot["parcel"] = _parcel(snapshot["parcel"], private=False)
    elif not owner and order.delivery.phase == DeliveryPhase.RETURNING:
        snapshot["dropoff"] = None
        snapshot["recipient"] = None
    return {
        "id": agreement.id,
        "version": agreement.version,
        "kind": agreement.kind,
        "amount_minor": agreement.amount_minor,
        "currency": agreement.currency,
        "snapshot_hash": agreement.snapshot_hash if snapshot == agreement.snapshot else None,
        "snapshot": snapshot,
        "acceptances": agreement.acceptances.all(),
        "created_at": agreement.created_at,
        "rejected_at": agreement.rejected_at,
    }


def actions_for(order, actor, *, owner, courier, participant, pending, invitation, client_actions):
    from hyzmat.orders.matching import verify_candidate

    if not participant:
        if invitation is None:
            return []
        try:
            verify_candidate(order, actor, timezone.now())
        except DomainError:
            return ["decline"]
        return ["accept", "decline"]

    status, phase = order.status, order.delivery.phase
    actions = client_actions if owner else []
    if courier and phase == DeliveryPhase.WAITING_PICKUP:
        actions.append("cancel")
        if status == OrderStatus.ASSIGNED:
            actions.append("en-route")
        if status == OrderStatus.EN_ROUTE:
            actions.append("arrive")
    if owner or courier:
        if status in CHANGEABLE_STATUSES and phase != DeliveryPhase.RETURNING:
            if pending is None:
                actions.append("amend-agreement")
                if phase == DeliveryPhase.RECIPIENT_UNAVAILABLE:
                    actions.append("return-request")
            else:
                side = "CLIENT" if owner else "EXECUTOR"
                if not pending.acceptances.filter(side=side).exists():
                    actions.append("accept-agreement")
                actions.append("reject-agreement")
        stage = _proof_stage(order)
        if stage:
            actions.extend(("proof-codes" if owner else PROOF_ACTIONS[stage], "alternative-proofs"))
    if courier and status == OrderStatus.IN_PROGRESS:
        pending_return = pending and pending.kind == DeliveryAgreementKind.RETURN
        if phase == DeliveryPhase.PICKED_UP or (
            phase == DeliveryPhase.RECIPIENT_UNAVAILABLE and not pending_return
        ):
            actions.append("in-transit")
        if phase in HANDOVER_PHASES:
            actions.append("contact-attempts")
        if phase == DeliveryPhase.IN_TRANSIT and first_failed_contact(order, actor) is not None:
            actions.append("recipient-unavailable")
    if status in (OrderStatus.IN_PROGRESS, OrderStatus.COMPLETED):
        actions.append("incidents")

    scopes = {
        "publish": "orders.create",
        "reopen-search": "orders.create",
        "amend-agreement": "orders.agreements.propose",
        "return-request": "orders.agreements.propose",
        "accept-agreement": "orders.agreements.respond",
        "reject-agreement": "orders.agreements.respond",
        "proof-codes": "delivery.proofs.issue",
        **dict.fromkeys(PROOF_ACTIONS.values(), "delivery.proofs.submit"),
        "alternative-proofs": (
            "delivery.proofs.review-alternative" if owner else "delivery.proofs.request-alternative"
        ),
        "in-transit": "delivery.transit",
        "contact-attempts": "delivery.contact",
        "recipient-unavailable": "delivery.contact",
        "incidents": "delivery.incident",
    }
    blocked = restricted_actions(
        actor,
        {scopes[action] for action in actions if action in scopes},
        region_id=order.city.region_id,
        category_id=order.category_id,
    )
    return [action for action in actions if scopes.get(action) not in blocked]
