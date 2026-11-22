import hashlib
import json
from datetime import UTC
from decimal import Decimal
from math import isfinite

from django.db.models import Max
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.access_control.authorization import is_restricted
from hyzmat.accounts.phones import normalize_phone
from hyzmat.catalog.models import PricingModel, Workflow
from hyzmat.core.errors import DomainError
from hyzmat.orders.models import OrderStatus

from .models import (
    MAX_AMOUNT_MINOR,
    DeliveryAgreement,
    DeliveryAgreementAcceptance,
    DeliveryAgreementKind,
    DeliveryAgreementSide,
    DeliveryContactAttempt,
    DeliveryContactChannel,
    DeliveryContactResult,
    DeliveryDetails,
    DeliveryIncident,
    DeliveryIncidentKind,
    DeliveryOutcome,
    DeliveryPayer,
    DeliveryPhase,
)
from .policy import require_delivery_policy, validate_parcel
from .proof_models import ProofStage

CHANGEABLE_STATUSES = frozenset(
    {OrderStatus.ASSIGNED, OrderStatus.EN_ROUTE, OrderStatus.ARRIVED, OrderStatus.IN_PROGRESS}
)
FAILED_CONTACTS = (
    DeliveryContactResult.NO_ANSWER,
    DeliveryContactResult.UNREACHABLE,
    DeliveryContactResult.REFUSED,
)
PROOF_PHASES = {
    ProofStage.PICKUP: (OrderStatus.ARRIVED, (DeliveryPhase.WAITING_PICKUP,)),
    ProofStage.HANDOVER: (
        OrderStatus.IN_PROGRESS,
        (DeliveryPhase.IN_TRANSIT, DeliveryPhase.RECIPIENT_UNAVAILABLE),
    ),
    ProofStage.RETURN: (OrderStatus.IN_PROGRESS, (DeliveryPhase.RETURNING,)),
}


def _bad_request(message):
    return DomainError("BAD_REQUEST", message)


def _invalid_transition(message):
    return DomainError("INVALID_TRANSITION", message, status_code=409)


def _agreement_required():
    return DomainError(
        "AGREEMENT_NOT_ACCEPTED", "Сначала согласуйте условия доставки.", status_code=409
    )


def _keys(data, allowed):
    if not isinstance(data, dict) or data.keys() - allowed:
        raise _bad_request("Переданы неизвестные или недопустимые поля доставки.")


def _text(value, *, maximum, required=False):
    if value is None and not required:
        return ""
    if not isinstance(value, str):
        raise _bad_request("Укажите текстовое значение.")
    value = value.strip()
    if len(value) > maximum or (required and not value):
        raise _bad_request("Недопустимая длина текста.")
    return value


def _amount(value):
    if type(value) is not int or not 0 <= value <= MAX_AMOUNT_MINOR:
        raise _bad_request("Укажите сумму в минимальных единицах TMT.")
    return value


def _choice(value, choices, message):
    if value not in choices.values:
        raise _bad_request(message)
    return value


def _coordinate(value, bound):
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise _bad_request("Недопустимые координаты доставки.")
    try:
        value = float(value)
    except (ValueError, OverflowError):
        raise _bad_request("Недопустимые координаты доставки.") from None
    if not isfinite(value) or not -bound <= value <= bound:
        raise _bad_request("Недопустимые координаты доставки.")
    return value


def _point(data):
    _keys(data, {"address", "landmark", "latitude", "longitude"})
    address = _text(data.get("address"), maximum=300)
    landmark = _text(data.get("landmark"), maximum=300)
    latitude, longitude = data.get("latitude"), data.get("longitude")
    if latitude is None and longitude is None:
        if not (address or landmark):
            raise _bad_request("Укажите адрес, ориентир или координаты.")
    else:
        latitude = _coordinate(latitude, 90)
        longitude = _coordinate(longitude, 180)
    return {"address": address, "landmark": landmark, "latitude": latitude, "longitude": longitude}


def _party(data):
    _keys(data, {"name", "phone"})
    phone = data.get("phone")
    if not isinstance(phone, str) or not 1 <= len(phone) <= 40:
        raise _bad_request("Укажите контактный номер.")
    try:
        phone = normalize_phone(phone)
    except ValueError:
        raise _bad_request("Укажите действительный контактный номер.") from None
    return {"name": _text(data.get("name"), maximum=100), "phone": phone}


def _parcel(data):
    _keys(
        data,
        {
            "description",
            "content_code",
            "weight_grams",
            "length_cm",
            "width_cm",
            "height_cm",
            "fragile",
            "declared_value_minor",
        },
    )
    fragile = data.get("fragile", False)
    if type(fragile) is not bool:
        raise _bad_request("Укажите признак хрупкости.")
    declared = data.get("declared_value_minor")
    return {
        **data,
        "description": _text(data.get("description"), maximum=500, required=True),
        "fragile": fragile,
        "declared_value_minor": _amount(declared) if declared is not None else None,
    }


def _utc(value):
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z") if value else None


def _initial_snapshot(order, detail, amount, payer):
    return {
        "schema_version": 1,
        "kind": DeliveryAgreementKind.DELIVERY,
        "amount_minor": amount,
        "currency": "TMT",
        "payer": payer,
        "return_amount_minor": None,
        "return_payer": None,
        "return_reason": "",
        "return_target": None,
        "pickup": detail.pickup,
        "dropoff": detail.dropoff,
        "sender": detail.sender,
        "recipient": detail.recipient,
        "parcel": detail.parcel,
        "comment": detail.comment,
        "note": "",
        "policy_version": detail.policy.version,
        "policy_id": str(detail.policy_id),
        "category_id": str(order.category_id),
        "category_config_id": str(order.category_config_id),
        "city_id": str(order.city_id),
        "service_area_id": str(order.service_area_id) if order.service_area_id else None,
        "scheduled_at": _utc(order.scheduled_at),
        "scheduled_until": _utc(order.scheduled_until),
        "custom_fields": order.custom_fields,
    }


def _new_agreement(order, *, snapshot, actor, side):
    latest = order.delivery_agreements.aggregate(version=Max("version"))["version"] or 0
    encoded = json.dumps(
        snapshot, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()
    agreement = DeliveryAgreement.objects.create(
        order=order,
        version=latest + 1,
        kind=snapshot["kind"],
        amount_minor=snapshot["amount_minor"],
        payer=snapshot["payer"],
        return_amount_minor=snapshot["return_amount_minor"],
        snapshot=snapshot,
        snapshot_hash=hashlib.sha256(encoded).hexdigest(),
        proposed_by=actor,
    )
    DeliveryAgreementAcceptance.objects.create(agreement=agreement, side=side, actor=actor)
    return agreement


def _record_agreement(order, topic, agreement, actor):
    from hyzmat.orders.events import record_event

    record_event(
        order,
        topic,
        actor=actor,
        entity_id=agreement.pk,
        entity_version=1 if topic == "agreement.proposed" else 2,
        payload={"order_id": str(order.pk)},
    )


def _pointers(order, *, active, pending):
    order.active_agreement_version = active
    order.pending_agreement_version = pending
    order.save(update_fields=["active_agreement_version", "pending_agreement_version"])


def _current_policy(order, parcel):
    policy = require_delivery_policy(order.category_id, lock=True)
    return validate_parcel(order.category, parcel, policy=policy)


def initialize(order, detail, terms):
    if order.workflow != Workflow.DELIVERY or order.pricing_model not in {
        PricingModel.FIXED,
        PricingModel.NEGOTIATED,
    }:
        raise _bad_request("Недопустимая категория или модель цены доставки.")
    _keys(
        detail,
        {
            "pickup",
            "dropoff",
            "sender",
            "recipient",
            "recipient_contact_acknowledged",
            "parcel",
            "comment",
        },
    )
    _keys(terms, {"amount_minor", "currency", "payer"})
    if terms.get("currency", "TMT") != "TMT":
        raise _bad_request("Валюта доставки должна быть TMT.")
    if detail.get("recipient_contact_acknowledged") is not True:
        raise _bad_request("Подтвердите ограниченное использование контакта получателя.")
    parcel = _parcel(detail.get("parcel"))
    policy = _current_policy(order, parcel)
    amount = _amount(terms.get("amount_minor"))
    payer = _choice(terms.get("payer"), DeliveryPayer, "Укажите сторону, оплачивающую доставку.")
    shipment = DeliveryDetails.objects.create(
        order=order,
        policy=policy,
        pickup=_point(detail.get("pickup")),
        dropoff=_point(detail.get("dropoff")),
        sender=_party(detail.get("sender")),
        recipient=_party(detail.get("recipient")),
        parcel=parcel,
        comment=_text(detail.get("comment"), maximum=800),
    )
    agreement = _new_agreement(
        order,
        snapshot=_initial_snapshot(order, shipment, amount, payer),
        actor=order.client,
        side=DeliveryAgreementSide.CLIENT,
    )
    _pointers(order, active=None, pending=agreement.version)
    _record_agreement(order, "agreement.proposed", agreement, order.client)


def require_revision(order, version):
    agreement = order.delivery_agreements.filter(version=version, rejected_at__isnull=True).first()
    if agreement is None:
        raise _agreement_required()
    return agreement


def validate_publish(order):
    agreement = require_revision(order, order.pending_agreement_version)
    if (
        agreement.kind != DeliveryAgreementKind.DELIVERY
        or not agreement.acceptances.filter(
            side=DeliveryAgreementSide.CLIENT, actor_id=order.client_id
        ).exists()
    ):
        raise _agreement_required()
    _current_policy(order, agreement.snapshot["parcel"])
    return agreement


def accept_assignment_terms(order, executor, agreement_version):
    agreement = validate_publish(order)
    if agreement_version != agreement.version or executor.pk == order.client_id:
        raise _agreement_required()
    DeliveryAgreementAcceptance.objects.create(
        agreement=agreement, side=DeliveryAgreementSide.EXECUTOR, actor=executor
    )
    _pointers(order, active=agreement.version, pending=None)
    _record_agreement(order, "agreement.accepted", agreement, executor)


def _invalidate_proofs(order, now):
    from .proofs import invalidate_proofs

    invalidate_proofs(order, now=now)


def reopen_terms(order):
    detail = order.delivery
    if detail.phase != DeliveryPhase.WAITING_PICKUP:
        raise _invalid_transition("Поиск можно начать заново до получения отправления.")
    previous = require_revision(
        order, order.active_agreement_version or order.pending_agreement_version
    )
    detail.policy = _current_policy(order, detail.parcel)
    detail.en_route_at = None
    detail.arrived_at = None
    detail.cancelled_at = None
    detail.cancel_reason = ""
    detail.save(
        update_fields=["policy", "en_route_at", "arrived_at", "cancelled_at", "cancel_reason"]
    )
    agreement = _new_agreement(
        order,
        snapshot=_initial_snapshot(order, detail, previous.amount_minor, previous.payer),
        actor=order.client,
        side=DeliveryAgreementSide.CLIENT,
    )
    _pointers(order, active=None, pending=agreement.version)
    _invalidate_proofs(order, timezone.now())
    _record_agreement(order, "agreement.proposed", agreement, order.client)


def mark_en_route(order, now):
    detail = order.delivery
    detail.en_route_at = now
    detail.save(update_fields=["en_route_at"])


def mark_arrived(order, now):
    detail = order.delivery
    detail.arrived_at = now
    detail.save(update_fields=["arrived_at"])


def cancel_work(order, *, reason, now):
    detail = order.delivery
    if detail.phase != DeliveryPhase.WAITING_PICKUP:
        raise _invalid_transition("После получения отправления требуется вручение или возврат.")
    detail.cancelled_at = now
    detail.cancel_reason = _text(reason, maximum=800, required=True)
    detail.save(update_fields=["cancelled_at", "cancel_reason"])
    _invalidate_proofs(order, now)


def _require_workflow(order):
    if order.workflow != Workflow.DELIVERY:
        raise NotFound()


def _active_assignment(order):
    return order.assignments.filter(released_at__isnull=True).first()


def _participant_side(order, actor):
    _require_workflow(order)
    if actor.pk == order.client_id:
        return DeliveryAgreementSide.CLIENT
    if order.assignments.filter(executor=actor, released_at__isnull=True).exists():
        return DeliveryAgreementSide.EXECUTOR
    raise NotFound()


def _check_scope(order, actor, action):
    if is_restricted(actor, action, region_id=order.city.region_id, category_id=order.category_id):
        raise DomainError("FORBIDDEN_SCOPE", "Действие ограничено.", status_code=403)


def _check_phase(order, status, phases):
    if order.status != status or order.delivery.phase not in phases:
        raise _invalid_transition("Команда недоступна на текущем этапе доставки.")


def require_proof_context(order, *, stage):
    _require_workflow(order)
    if stage not in PROOF_PHASES:
        raise _bad_request("Укажите этап подтверждения.")
    _check_phase(order, *PROOF_PHASES[stage])
    assignment = _active_assignment(order)
    if assignment is None:
        raise _invalid_transition("Нет действующего назначения курьера.")
    agreement = require_revision(order, order.active_agreement_version)
    accepted = dict(agreement.acceptances.values_list("side", "actor_id"))
    if accepted != {
        DeliveryAgreementSide.CLIENT: order.client_id,
        DeliveryAgreementSide.EXECUTOR: assignment.executor_id,
    }:
        raise _agreement_required()
    return agreement, assignment


def apply_proof(order, actor, *, stage, now):
    from hyzmat.orders import matching
    from hyzmat.orders.commands import _finish, bump_order
    from hyzmat.orders.events import record_event

    _, assignment = require_proof_context(order, stage=stage)
    detail = order.delivery
    if stage == ProofStage.PICKUP:
        matching.activate_capacity(assignment, now)
        detail.phase = DeliveryPhase.PICKED_UP
        detail.picked_up_at = now
        detail.save(update_fields=["phase", "picked_up_at"])
        order.status = OrderStatus.IN_PROGRESS
        bump_order(order, fields=("status",))
        record_event(order, "order.updated", actor=actor)
        return order
    delivered = stage == ProofStage.HANDOVER
    detail.phase = DeliveryPhase.DELIVERED if delivered else DeliveryPhase.RETURNED
    detail.outcome = DeliveryOutcome.DELIVERED if delivered else DeliveryOutcome.RETURNED
    detail.ended_at = now
    detail.save(update_fields=["phase", "outcome", "ended_at"])
    _pointers(order, active=order.active_agreement_version, pending=None)
    event_type = "delivery.delivered" if delivered else "delivery.returned"
    return _finish(order, None, now, actor=actor, event_type=event_type)


def _changeable_side(order, actor, action):
    side = _participant_side(order, actor)
    _check_scope(order, actor, action)
    if order.status not in CHANGEABLE_STATUSES or order.delivery.phase == DeliveryPhase.RETURNING:
        raise _invalid_transition("Условия нельзя изменить на текущем этапе доставки.")
    return side


def _start_proposal(order, actor, side, active, snapshot):
    from hyzmat.orders.commands import bump_order

    agreement = _new_agreement(order, snapshot=snapshot, actor=actor, side=side)
    _pointers(order, active=active.version, pending=agreement.version)
    bump_order(order)
    _record_agreement(order, "agreement.proposed", agreement, actor)
    return order


def _ready_for_proposal(order):
    if order.pending_agreement_version is not None:
        raise _invalid_transition("Сначала завершите обсуждение предыдущих условий.")
    return require_revision(order, order.active_agreement_version)


def propose_agreement(*, order_id, actor, expected_version, idempotency_key, terms):
    from hyzmat.orders.commands import _order_command, expect_version

    def operation(order, actor, expected_version, terms):
        side = _changeable_side(order, actor, "orders.agreements.propose")
        expect_version(order, expected_version)
        active = _ready_for_proposal(order)
        _keys(
            terms,
            {
                "dropoff",
                "recipient",
                "recipient_contact_acknowledged",
                "amount_minor",
                "currency",
                "payer",
                "note",
            },
        )
        if terms.get("currency", "TMT") != "TMT":
            raise _bad_request("Валюта доставки должна быть TMT.")
        updated = {}
        if "dropoff" in terms:
            updated["dropoff"] = _point(terms["dropoff"])
        if "recipient" in terms:
            if terms.get("recipient_contact_acknowledged") is not True:
                raise _bad_request("Подтвердите ограниченное использование контакта получателя.")
            updated["recipient"] = _party(terms["recipient"])
        if "amount_minor" in terms:
            updated["amount_minor"] = _amount(terms["amount_minor"])
        if "payer" in terms:
            updated["payer"] = _choice(terms["payer"], DeliveryPayer, "Укажите сторону оплаты.")
        if not any(active.snapshot[key] != value for key, value in updated.items()):
            raise _bad_request("Укажите изменение адреса, получателя или цены.")
        snapshot = {
            **active.snapshot,
            **updated,
            "kind": DeliveryAgreementKind.AMENDMENT,
            "note": _text(terms.get("note"), maximum=800),
        }
        return _start_proposal(order, actor, side, active, snapshot)

    return _order_command(
        order_id,
        actor=actor,
        expected_version=expected_version,
        idempotency_key=idempotency_key,
        name="agreement.propose",
        action=operation,
        terms=terms,
    )


def propose_return(
    *, order_id, actor, expected_version, idempotency_key, reason, return_amount_minor=0
):
    from hyzmat.orders.commands import _order_command, expect_version

    def operation(order, actor, expected_version, reason, return_amount_minor):
        side = _changeable_side(order, actor, "orders.agreements.propose")
        expect_version(order, expected_version)
        _check_phase(order, OrderStatus.IN_PROGRESS, (DeliveryPhase.RECIPIENT_UNAVAILABLE,))
        active = _ready_for_proposal(order)
        snapshot = {
            **active.snapshot,
            "kind": DeliveryAgreementKind.RETURN,
            "return_amount_minor": _amount(return_amount_minor),
            "return_payer": DeliveryPayer.SENDER,
            "return_reason": _text(reason, maximum=800, required=True),
            "return_target": active.snapshot["pickup"],
            "note": "",
        }
        return _start_proposal(order, actor, side, active, snapshot)

    return _order_command(
        order_id,
        actor=actor,
        expected_version=expected_version,
        idempotency_key=idempotency_key,
        name="delivery.return.propose",
        action=operation,
        reason=reason,
        return_amount_minor=return_amount_minor,
    )


def _activate_change(order, agreement, now):
    detail = order.delivery
    if agreement.kind == DeliveryAgreementKind.RETURN:
        _check_phase(order, OrderStatus.IN_PROGRESS, (DeliveryPhase.RECIPIENT_UNAVAILABLE,))
        detail.phase = DeliveryPhase.RETURNING
        detail.returning_at = now
        detail.save(update_fields=["phase", "returning_at"])
    else:
        dropoff, recipient = agreement.snapshot["dropoff"], agreement.snapshot["recipient"]
        if (dropoff, recipient) != (detail.dropoff, detail.recipient):
            detail.dropoff = dropoff
            detail.recipient = recipient
            fields = ["dropoff", "recipient"]
            if detail.phase == DeliveryPhase.RECIPIENT_UNAVAILABLE:
                detail.phase = DeliveryPhase.IN_TRANSIT
                detail.in_transit_at = now
                detail.waiting_since = None
                detail.recipient_unavailable_at = None
                detail.recipient_unavailable_reason = ""
                fields += [
                    "phase",
                    "in_transit_at",
                    "waiting_since",
                    "recipient_unavailable_at",
                    "recipient_unavailable_reason",
                ]
            detail.save(update_fields=fields)
    _pointers(order, active=agreement.version, pending=None)
    _invalidate_proofs(order, now)


def resolve_agreement(*, agreement_id, actor, expected_version, idempotency_key, accept):
    from hyzmat.orders.commands import bump_order, execute_command, expect_version, lock_order
    from hyzmat.orders.events import record_event

    def operation():
        order_id = (
            DeliveryAgreement.objects.filter(pk=agreement_id)
            .values_list("order_id", flat=True)
            .first()
        )
        if order_id is None:
            raise NotFound()
        order = lock_order(order_id)
        side = _changeable_side(order, actor, "orders.agreements.respond")
        expect_version(order, expected_version)
        agreement = DeliveryAgreement.objects.get(pk=agreement_id)
        if (
            agreement.kind == DeliveryAgreementKind.DELIVERY
            or order.pending_agreement_version != agreement.version
            or agreement.rejected_at is not None
            or agreement.acceptances.filter(side=side).exists()
        ):
            raise _invalid_transition("Версия больше не ожидает ответа этой стороны.")
        now = timezone.now()
        if accept:
            DeliveryAgreementAcceptance.objects.create(agreement=agreement, side=side, actor=actor)
            _activate_change(order, agreement, now)
        else:
            agreement.rejected_at = now
            agreement.rejected_by = actor
            agreement.save(update_fields=["rejected_at", "rejected_by"])
            _pointers(order, active=order.active_agreement_version, pending=None)
        bump_order(order)
        if accept:
            _record_agreement(order, "agreement.accepted", agreement, actor)
        else:
            record_event(order, "order.updated", actor=actor)
        return order

    return execute_command(
        actor=actor,
        command="agreement.accept" if accept else "agreement.reject",
        idempotency_key=idempotency_key,
        payload={"agreement_id": str(agreement_id), "expected_version": expected_version},
        operation=operation,
    )


def _courier(order, actor, action):
    if _participant_side(order, actor) != DeliveryAgreementSide.EXECUTOR:
        raise NotFound()
    _check_scope(order, actor, action)


def _record_update(order, actor, *, recipients=None, private_note=""):
    from hyzmat.orders.commands import bump_order
    from hyzmat.orders.events import record_event

    bump_order(order)
    record_event(
        order, "order.updated", actor=actor, recipients=recipients, private_note=private_note
    )
    return order


def mark_in_transit(*, order_id, actor, expected_version, idempotency_key):
    from hyzmat.orders.commands import _order_command, expect_version

    def operation(order, actor, expected_version):
        _courier(order, actor, "delivery.transit")
        expect_version(order, expected_version)
        _check_phase(
            order,
            OrderStatus.IN_PROGRESS,
            (DeliveryPhase.PICKED_UP, DeliveryPhase.RECIPIENT_UNAVAILABLE),
        )
        detail = order.delivery
        if detail.phase == DeliveryPhase.RECIPIENT_UNAVAILABLE and order.pending_agreement_version:
            pending = require_revision(order, order.pending_agreement_version)
            if pending.kind == DeliveryAgreementKind.RETURN:
                raise _invalid_transition("Сначала примите решение по предложенному возврату.")
        detail.phase = DeliveryPhase.IN_TRANSIT
        detail.in_transit_at = timezone.now()
        detail.waiting_since = None
        detail.recipient_unavailable_at = None
        detail.recipient_unavailable_reason = ""
        detail.save(
            update_fields=[
                "phase",
                "in_transit_at",
                "waiting_since",
                "recipient_unavailable_at",
                "recipient_unavailable_reason",
            ]
        )
        return _record_update(order, actor)

    return _order_command(
        order_id,
        actor=actor,
        expected_version=expected_version,
        idempotency_key=idempotency_key,
        name="delivery.transit",
        action=operation,
    )


def record_contact_attempt(
    *, order_id, actor, expected_version, idempotency_key, channel, result, note=""
):
    from hyzmat.orders.commands import _order_command, expect_version

    def operation(order, actor, expected_version, channel, result, note):
        _courier(order, actor, "delivery.contact")
        expect_version(order, expected_version)
        _check_phase(
            order,
            OrderStatus.IN_PROGRESS,
            (DeliveryPhase.IN_TRANSIT, DeliveryPhase.RECIPIENT_UNAVAILABLE),
        )
        DeliveryContactAttempt.objects.create(
            order=order,
            agreement=require_revision(order, order.active_agreement_version),
            actor=actor,
            channel=_choice(channel, DeliveryContactChannel, "Укажите способ связи."),
            result=_choice(result, DeliveryContactResult, "Укажите результат попытки связи."),
            note=_text(note, maximum=800),
            occurred_at=timezone.now(),
        )
        return _record_update(order, actor)

    return _order_command(
        order_id,
        actor=actor,
        expected_version=expected_version,
        idempotency_key=idempotency_key,
        name="delivery.contact",
        action=operation,
        channel=channel,
        result=result,
        note=note,
    )


def first_failed_contact(order, actor):
    if order.delivery.in_transit_at is None:
        return None
    attempts = order.delivery_contact_attempts.filter(
        agreement__version=order.active_agreement_version,
        actor=actor,
        occurred_at__gte=order.delivery.in_transit_at,
    )
    last_contact = (
        attempts.filter(result=DeliveryContactResult.CONTACTED)
        .order_by("-occurred_at", "-pk")
        .first()
    )
    attempts = attempts.filter(result__in=FAILED_CONTACTS)
    if last_contact is not None:
        attempts = attempts.filter(occurred_at__gt=last_contact.occurred_at)
    return attempts.order_by("occurred_at", "pk").first()


def mark_recipient_unavailable(*, order_id, actor, expected_version, idempotency_key, reason):
    from hyzmat.orders.commands import _order_command, expect_version

    def operation(order, actor, expected_version, reason):
        _courier(order, actor, "delivery.contact")
        expect_version(order, expected_version)
        _check_phase(order, OrderStatus.IN_PROGRESS, (DeliveryPhase.IN_TRANSIT,))
        detail = order.delivery
        first_failure = first_failed_contact(order, actor)
        if first_failure is None:
            raise _invalid_transition(
                "Сначала зафиксируйте безуспешную попытку связи с получателем."
            )
        detail.phase = DeliveryPhase.RECIPIENT_UNAVAILABLE
        detail.waiting_since = first_failure.occurred_at
        detail.recipient_unavailable_at = timezone.now()
        detail.recipient_unavailable_reason = _text(reason, maximum=800, required=True)
        detail.save(
            update_fields=[
                "phase",
                "waiting_since",
                "recipient_unavailable_at",
                "recipient_unavailable_reason",
            ]
        )
        return _record_update(order, actor, private_note=detail.recipient_unavailable_reason)

    return _order_command(
        order_id,
        actor=actor,
        expected_version=expected_version,
        idempotency_key=idempotency_key,
        name="delivery.recipient-unavailable",
        action=operation,
        reason=reason,
    )


def report_incident(*, order_id, actor, expected_version, idempotency_key, kind, description):
    from hyzmat.orders.commands import _order_command, expect_version

    def operation(order, actor, expected_version, kind, description):
        _require_workflow(order)
        assignments = order.assignments.filter(search_round__number=order.search_round)
        if order.client_id != actor.pk:
            assignments = assignments.filter(executor=actor)
        assignment = assignments.first()
        if assignment is None:
            raise NotFound()
        _check_scope(order, actor, "delivery.incident")
        expect_version(order, expected_version)
        if order.status not in (OrderStatus.IN_PROGRESS, OrderStatus.COMPLETED):
            raise _invalid_transition("Инцидент можно зафиксировать после получения отправления.")
        DeliveryIncident.objects.create(
            order=order,
            agreement=require_revision(order, order.active_agreement_version),
            assignment=assignment,
            actor=actor,
            kind=_choice(kind, DeliveryIncidentKind, "Укажите утрату или повреждение."),
            phase=order.delivery.phase,
            description=_text(description, maximum=1000, required=True),
            occurred_at=timezone.now(),
        )
        return _record_update(order, actor, recipients=(order.client_id, assignment.executor_id))

    return _order_command(
        order_id,
        actor=actor,
        expected_version=expected_version,
        idempotency_key=idempotency_key,
        name="delivery.incident",
        action=operation,
        kind=kind,
        description=description,
    )
