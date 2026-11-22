import hashlib
import json
from datetime import UTC
from decimal import Decimal
from math import isfinite

from django.db.models import Max
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.access_control.authorization import is_restricted
from hyzmat.catalog.models import PricingModel, Workflow
from hyzmat.core.errors import DomainError
from hyzmat.orders.models import OrderStatus

from .models import (
    MAX_AMOUNT_MINOR,
    TaxiAgreement,
    TaxiAgreementAcceptance,
    TaxiAgreementSide,
    TaxiDetails,
    TaxiOutcome,
)

TAXI_PRICING_MODELS = frozenset({PricingModel.FIXED, PricingModel.NEGOTIATED})
CHANGEABLE_STATUSES = frozenset(
    {OrderStatus.ASSIGNED, OrderStatus.EN_ROUTE, OrderStatus.ARRIVED, OrderStatus.IN_PROGRESS}
)


def _bad_request(message):
    return DomainError("BAD_REQUEST", message)


def _invalid_transition(message):
    return DomainError("INVALID_TRANSITION", message, status_code=409)


def _agreement_required():
    return DomainError(
        "AGREEMENT_NOT_ACCEPTED",
        "Сначала согласуйте условия поездки.",
        status_code=409,
    )


def _validate_keys(data, keys):
    if not isinstance(data, dict) or set(data) - keys:
        raise _bad_request("Переданы неизвестные или недопустимые поля поездки.")


def _text(value, *, maximum, required=False):
    if value is None and not required:
        return ""
    if not isinstance(value, str):
        raise _bad_request("Недопустимое текстовое значение.")
    result = value.strip()
    if len(result) > maximum or (required and not result):
        raise _bad_request("Недопустимая длина текста.")
    return result


def _bounded_integer(value, *, lower, upper, message):
    if type(value) is not int or not lower <= value <= upper:
        raise _bad_request(message)
    return value


def fare(value):
    return _bounded_integer(
        value,
        lower=0,
        upper=MAX_AMOUNT_MINOR,
        message="Укажите цену в минимальных единицах TMT.",
    )


def _coordinate(value, bound):
    if not isinstance(value, (int, float, Decimal)) or isinstance(value, bool):
        raise _bad_request("Недопустимые координаты поездки.")
    try:
        value = float(value)
    except (ValueError, OverflowError):
        raise _bad_request("Недопустимые координаты поездки.") from None
    if not isfinite(value) or not -bound <= value <= bound:
        raise _bad_request("Недопустимые координаты поездки.")
    return value


def _point(value):
    _validate_keys(value, {"address", "landmark", "latitude", "longitude"})
    address = _text(value.get("address"), maximum=300)
    landmark = _text(value.get("landmark"), maximum=300)
    latitude = value.get("latitude")
    longitude = value.get("longitude")
    if latitude is None and longitude is None:
        if not (address or landmark):
            raise _bad_request("Укажите адрес, ориентир или координаты.")
    else:
        latitude = _coordinate(latitude, 90)
        longitude = _coordinate(longitude, 180)
    return {
        "address": address,
        "landmark": landmark,
        "latitude": latitude,
        "longitude": longitude,
    }


def _utc(value):
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z") if value else None


def _snapshot(order, detail, *, amount_minor, pickup=None, dropoff=None, note=""):
    return {
        "schema_version": 1,
        "pricing_model": order.pricing_model,
        "currency": "TMT",
        "amount_minor": amount_minor,
        "pickup": detail.pickup if pickup is None else pickup,
        "dropoff": detail.dropoff if dropoff is None else dropoff,
        "passenger_count": detail.passenger_count,
        "luggage_count": detail.luggage_count,
        "comment": detail.comment,
        "note": note,
        "category_id": str(order.category_id),
        "category_config_id": str(order.category_config_id) if order.category_config_id else None,
        "custom_fields": order.custom_fields,
        "city_id": str(order.city_id),
        "service_area_id": str(order.service_area_id) if order.service_area_id else None,
        "scheduled_at": _utc(order.scheduled_at),
        "scheduled_until": _utc(order.scheduled_until),
    }


def _new_agreement(order, *, snapshot, actor, side):
    latest = order.taxi_agreements.aggregate(version=Max("version"))["version"] or 0
    digest = hashlib.sha256(
        json.dumps(
            snapshot, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()
    agreement = TaxiAgreement.objects.create(
        order=order,
        version=latest + 1,
        amount_minor=snapshot["amount_minor"],
        snapshot=snapshot,
        snapshot_hash=digest,
        proposed_by=actor,
    )
    TaxiAgreementAcceptance.objects.create(agreement=agreement, side=side, actor=actor)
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


def initialize(order, detail, terms):
    if order.workflow != Workflow.TAXI or order.pricing_model not in TAXI_PRICING_MODELS:
        raise _bad_request("Недопустимая категория или модель цены поездки.")
    _validate_keys(detail, {"pickup", "dropoff", "passenger_count", "luggage_count", "comment"})
    _validate_keys(terms, {"amount_minor", "currency"})
    if terms.get("currency", "TMT") != "TMT":
        raise _bad_request("Валюта поездки должна быть TMT.")
    amount = fare(terms.get("amount_minor"))
    ride = TaxiDetails.objects.create(
        order=order,
        pickup=_point(detail.get("pickup")),
        dropoff=_point(detail.get("dropoff")),
        passenger_count=_bounded_integer(
            detail.get("passenger_count", 1),
            lower=1,
            upper=8,
            message="Укажите от одного до восьми пассажиров.",
        ),
        luggage_count=_bounded_integer(
            detail.get("luggage_count", 0),
            lower=0,
            upper=20,
            message="Укажите не более двадцати мест багажа.",
        ),
        comment=_text(detail.get("comment"), maximum=800),
    )
    agreement = _new_agreement(
        order,
        snapshot=_snapshot(order, ride, amount_minor=amount),
        actor=order.client,
        side=TaxiAgreementSide.CLIENT,
    )
    _pointers(order, active=None, pending=agreement.version)
    _record_agreement(order, "agreement.proposed", agreement, order.client)


def require_revision(order, version):
    agreement = order.taxi_agreements.filter(version=version, rejected_at__isnull=True).first()
    if agreement is None:
        raise _agreement_required()
    return agreement


def validate_publish(order):
    agreement = require_revision(order, order.pending_agreement_version)
    if not agreement.acceptances.filter(
        side=TaxiAgreementSide.CLIENT, actor_id=order.client_id
    ).exists():
        raise _agreement_required()
    return agreement


def _activate(order, agreement):
    detail = order.taxi
    detail.pickup = agreement.snapshot["pickup"]
    detail.dropoff = agreement.snapshot["dropoff"]
    detail.save(update_fields=["pickup", "dropoff"])
    _pointers(order, active=agreement.version, pending=None)


def accept_assignment_terms(order, executor, agreement_version):
    agreement = validate_publish(order)
    if agreement_version != agreement.version or executor.pk == order.client_id:
        raise _agreement_required()
    TaxiAgreementAcceptance.objects.create(
        agreement=agreement, side=TaxiAgreementSide.EXECUTOR, actor=executor
    )
    _activate(order, agreement)
    _record_agreement(order, "agreement.accepted", agreement, executor)


def bid_agreement(order, executor, amount_minor):
    from .pricing import validate_price

    validate_price(amount_minor, order.taxi.pricing_snapshot)
    base = validate_publish(order)
    if executor.pk == order.client_id:
        raise NotFound()
    snapshot = {**base.snapshot, "amount_minor": fare(amount_minor)}
    return _new_agreement(order, snapshot=snapshot, actor=executor, side=TaxiAgreementSide.EXECUTOR)


def accept_bid_terms(order, agreement, *, executor, passenger):
    if (
        order.client_id != passenger.pk
        or agreement.order_id != order.pk
        or agreement.rejected_at is not None
        or not agreement.acceptances.filter(
            side=TaxiAgreementSide.EXECUTOR, actor=executor
        ).exists()
    ):
        raise _agreement_required()
    TaxiAgreementAcceptance.objects.create(
        agreement=agreement, side=TaxiAgreementSide.CLIENT, actor=passenger
    )
    _activate(order, agreement)
    _record_agreement(order, "agreement.accepted", agreement, passenger)


def set_vehicle_snapshot(order, executor, vehicle):
    if vehicle is None or vehicle.profile.user_id != executor.pk:
        raise DomainError("CATEGORY_NOT_APPROVED", "Автомобиль не допущен.", status_code=403)
    detail = order.taxi
    detail.driver_snapshot = {
        "profile_id": str(vehicle.profile_id),
        "display_name": vehicle.profile.display_name,
    }
    detail.vehicle_snapshot = {
        "id": str(vehicle.pk),
        "make": vehicle.make,
        "model": vehicle.model,
        "color": vehicle.color,
        "passenger_capacity": vehicle.passenger_capacity,
        "luggage_capacity": vehicle.luggage_capacity,
    }
    detail.save(update_fields=["driver_snapshot", "vehicle_snapshot"])


def reopen_terms(order, *, amount_minor=None):
    if order.active_agreement_version is None:
        previous = validate_publish(order)
    else:
        previous = require_revision(order, order.active_agreement_version)
    amount = previous.amount_minor if amount_minor is None else fare(amount_minor)
    detail = order.taxi
    agreement = _new_agreement(
        order,
        snapshot=_snapshot(order, detail, amount_minor=amount),
        actor=order.client,
        side=TaxiAgreementSide.CLIENT,
    )
    _pointers(order, active=None, pending=agreement.version)
    detail.driver_snapshot = {}
    detail.vehicle_snapshot = {}
    detail.en_route_at = None
    detail.arrived_at = None
    detail.cancelled_at = None
    detail.cancel_reason = ""
    detail.save(
        update_fields=[
            "driver_snapshot",
            "vehicle_snapshot",
            "en_route_at",
            "arrived_at",
            "cancelled_at",
            "cancel_reason",
        ]
    )
    _record_agreement(order, "agreement.proposed", agreement, order.client)


def mark_en_route(order, now):
    detail = order.taxi
    detail.en_route_at = now
    detail.save(update_fields=["en_route_at"])


def mark_arrived(order, now):
    detail = order.taxi
    detail.arrived_at = now
    detail.save(update_fields=["arrived_at"])


def start_work(order, actor):
    detail = order.taxi
    if detail.arrived_at is None or detail.started_at is not None:
        raise _invalid_transition("Поездку можно начать после прибытия водителя.")
    if order.pending_agreement_version is not None:
        raise _agreement_required()
    require_revision(order, order.active_agreement_version)
    detail.started_at = timezone.now()
    detail.save(update_fields=["started_at"])


def cancel_work(order, *, reason="", now=None):
    detail = order.taxi
    detail.cancelled_at = now or timezone.now()
    detail.cancel_reason = _text(reason, maximum=800, required=True)
    detail.save(update_fields=["cancelled_at", "cancel_reason"])


def complete_trip(
    order, actor, *, now, report="", early_end_reason=None, reported_amount_minor=None
):
    detail = order.taxi
    if detail.started_at is None or detail.ended_at is not None:
        raise _invalid_transition("Поездка ещё не началась или уже завершена.")
    active = require_revision(order, order.active_agreement_version)
    early = early_end_reason is not None
    if not early and order.pending_agreement_version is not None:
        raise _agreement_required()
    if not early and reported_amount_minor is not None:
        raise _bad_request("Для обычного завершения применяется согласованная цена.")
    reported = None if reported_amount_minor is None else fare(reported_amount_minor)
    agreed = active.amount_minor
    if early and (reported != agreed or order.pending_agreement_version is not None):
        agreed = None
    detail.ended_at = now
    detail.early_end_reason = _text(early_end_reason, maximum=800, required=early)
    detail.completion_report = _text(report, maximum=4000)
    detail.trip_outcome = TaxiOutcome.EARLY_END if early else TaxiOutcome.TRIP_COMPLETED
    detail.reported_amount_minor = reported
    detail.settled_amount_minor = agreed
    detail.save(
        update_fields=[
            "ended_at",
            "early_end_reason",
            "completion_report",
            "trip_outcome",
            "reported_amount_minor",
            "settled_amount_minor",
        ]
    )
    if order.pending_agreement_version is not None:
        _pointers(order, active=active.version, pending=None)


def _agreement_side(order, actor):
    if actor.pk == order.client_id:
        return TaxiAgreementSide.CLIENT
    if order.assignments.filter(executor_id=actor.pk, released_at__isnull=True).exists():
        return TaxiAgreementSide.EXECUTOR
    raise NotFound()


def _require_changeable(order, actor, action):
    side = _agreement_side(order, actor)
    if not actor.is_active or is_restricted(
        actor, action, region_id=order.city.region_id, category_id=order.category_id
    ):
        raise DomainError("FORBIDDEN_SCOPE", "Действие ограничено.", status_code=403)
    if order.status not in CHANGEABLE_STATUSES:
        raise _invalid_transition("Условия нельзя изменить в текущем состоянии.")
    return side


def propose_agreement(*, order_id, actor, expected_version, idempotency_key, terms):
    from hyzmat.orders.commands import bump_order, execute_command, expect_version, lock_order

    def operation():
        order = lock_order(order_id)
        side = _require_changeable(order, actor, "orders.agreements.propose")
        expect_version(order, expected_version)
        if order.pending_agreement_version is not None:
            raise _invalid_transition("Сначала завершите обсуждение предыдущих условий.")
        _validate_keys(terms, {"amount_minor", "currency", "pickup", "dropoff", "note"})
        if terms.get("currency", "TMT") != "TMT":
            raise _bad_request("Валюта поездки должна быть TMT.")
        active = require_revision(order, order.active_agreement_version)
        pickup = active.snapshot["pickup"] if "pickup" not in terms else _point(terms["pickup"])
        dropoff = active.snapshot["dropoff"] if "dropoff" not in terms else _point(terms["dropoff"])
        amount = active.amount_minor if "amount_minor" not in terms else fare(terms["amount_minor"])
        if order.taxi.started_at is not None and pickup != active.snapshot["pickup"]:
            raise _invalid_transition("Место посадки после начала поездки не меняется.")
        if (pickup, dropoff, amount) == (
            active.snapshot["pickup"],
            active.snapshot["dropoff"],
            active.amount_minor,
        ):
            raise _bad_request("Укажите изменение маршрута или цены.")
        snapshot = _snapshot(
            order,
            order.taxi,
            amount_minor=amount,
            pickup=pickup,
            dropoff=dropoff,
            note=_text(terms.get("note"), maximum=800),
        )
        agreement = _new_agreement(order, snapshot=snapshot, actor=actor, side=side)
        _pointers(order, active=active.version, pending=agreement.version)
        bump_order(order)
        _record_agreement(order, "agreement.proposed", agreement, actor)
        return order

    return execute_command(
        actor=actor,
        command="agreement.propose",
        idempotency_key=idempotency_key,
        payload={"order_id": str(order_id), "expected_version": expected_version, "terms": terms},
        operation=operation,
    )


def resolve_agreement(*, agreement_id, actor, expected_version, idempotency_key, accept):
    from hyzmat.orders.commands import bump_order, execute_command, expect_version, lock_order
    from hyzmat.orders.events import record_event

    def operation():
        order_id = (
            TaxiAgreement.objects.filter(pk=agreement_id).values_list("order_id", flat=True).first()
        )
        if order_id is None:
            raise NotFound()
        order = lock_order(order_id)
        side = _require_changeable(order, actor, "orders.agreements.respond")
        expect_version(order, expected_version)
        agreement = TaxiAgreement.objects.get(pk=agreement_id)
        if (
            order.pending_agreement_version != agreement.version
            or agreement.rejected_at
            or agreement.acceptances.filter(side=side).exists()
        ):
            raise _invalid_transition("Версия больше не ожидает ответа этой стороны.")
        if accept:
            TaxiAgreementAcceptance.objects.create(agreement=agreement, side=side, actor=actor)
            _activate(order, agreement)
        else:
            agreement.rejected_at = timezone.now()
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
