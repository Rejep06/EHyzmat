import hashlib
import json
from datetime import UTC

from django.db.models import Max
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.access_control.authorization import is_restricted
from hyzmat.catalog.models import PricingModel, Workflow
from hyzmat.core.errors import DomainError

from .models import (
    MAX_AMOUNT_MINOR,
    AgreementAcceptance,
    AgreementKind,
    AgreementLineItem,
    AgreementSide,
    HomeServiceDetails,
    HomeServicePhase,
    LineItemKind,
    OrderAgreement,
    ServiceKind,
)

STARTER_SERVICE_KINDS = {
    "plumbing": ServiceKind.PLUMBING,
    "electrical": ServiceKind.ELECTRICAL,
    "cleaning": ServiceKind.CLEANING,
}
CHANGEABLE_STATUSES = frozenset({"ASSIGNED", "EN_ROUTE", "ARRIVED", "IN_PROGRESS"})


def _bad_request(message):
    return DomainError("BAD_REQUEST", message)


def _invalid_transition(message):
    return DomainError("INVALID_TRANSITION", message, status_code=409)


def _agreement_required():
    return DomainError(
        "AGREEMENT_NOT_ACCEPTED", "Сначала подтвердите действующие условия.", status_code=409
    )


def _text(value, *, maximum, required=False):
    if value is None and not required:
        return ""
    if not isinstance(value, str):
        raise _bad_request("Недопустимое текстовое значение.")
    result = value.strip()
    if len(result) > maximum or (required and not result):
        raise _bad_request("Недопустимая длина текста.")
    return result


def _optional_positive(value, maximum):
    if value is not None and (type(value) is not int or not 1 <= value <= maximum):
        raise _bad_request("Недопустимый параметр уборки.")
    return value


def _money(value):
    if type(value) is not int or not 0 <= value <= MAX_AMOUNT_MINOR:
        raise _bad_request("Укажите сумму в минимальных единицах TMT.")
    return value


def _line_items(raw_items, kind, amount):
    if not isinstance(raw_items, list) or len(raw_items) > 30:
        raise _bad_request("Слишком много позиций соглашения.")
    allowed = (
        {LineItemKind.DIAGNOSTIC}
        if kind == AgreementKind.DIAGNOSTIC_VISIT
        else {LineItemKind.WORK, LineItemKind.MATERIAL, LineItemKind.OTHER}
    )
    items = []
    for item in raw_items:
        if not isinstance(item, dict) or item.get("kind") not in allowed:
            raise _bad_request("Тип позиции недопустим для этого соглашения.")
        items.append(
            {
                "kind": item["kind"],
                "description": _text(item.get("description"), maximum=250, required=True),
                "amount_minor": _money(item.get("amount_minor")),
            }
        )
    if items and sum(item["amount_minor"] for item in items) != amount:
        raise _bad_request("Сумма позиций должна совпадать с итогом соглашения.")
    return items


def _utc(value):
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z") if value else None


def _detail(order, data):
    expected_kind = STARTER_SERVICE_KINDS.get(order.category.code)
    kind = data.get("service_kind") or expected_kind or ServiceKind.OTHER
    if kind not in ServiceKind.values or (expected_kind and kind != expected_kind):
        raise _bad_request("Вид работы не соответствует категории.")
    cleaning_type = _text(
        data.get("cleaning_type"), maximum=120, required=kind == ServiceKind.CLEANING
    )
    area = _optional_positive(data.get("approximate_area_sq_m"), 100_000)
    rooms = _optional_positive(data.get("rooms_count"), 1000)
    supplies = data.get("provide_supplies")
    if supplies is not None and type(supplies) is not bool:
        raise _bad_request("Укажите, предоставляются ли средства для уборки.")
    tasks = data.get("additional_tasks", [])
    if not isinstance(tasks, list) or len(tasks) > 20:
        raise _bad_request("Слишком много дополнительных задач.")
    tasks = [_text(task, maximum=250, required=True) for task in tasks]
    if kind != ServiceKind.CLEANING and (
        cleaning_type or tasks or any(value is not None for value in (area, rooms, supplies))
    ):
        raise _bad_request("Параметры уборки применимы только к клинингу.")
    return HomeServiceDetails.objects.create(
        order=order,
        service_kind=kind,
        description=_text(data.get("description"), maximum=4000, required=True),
        address=_text(data.get("address"), maximum=300, required=True),
        landmark=_text(data.get("landmark"), maximum=300),
        cleaning_type=cleaning_type,
        approximate_area_sq_m=area,
        rooms_count=rooms,
        additional_tasks=tasks,
        provide_supplies=supplies,
    )


def _snapshot(order, detail, *, kind, amount, fee, scope, items):
    return {
        "schema_version": 1,
        "pricing_model": order.pricing_model,
        "kind": kind,
        "currency": "TMT",
        "amount_minor": amount,
        "work_amount_minor": amount if kind == AgreementKind.WORK else None,
        "diagnostic_fee_minor": fee,
        "scope": scope,
        "service_kind": detail.service_kind,
        "description": detail.description,
        "address": detail.address,
        "landmark": detail.landmark,
        "category_id": str(order.category_id),
        "category_config_id": str(order.category_config_id) if order.category_config_id else None,
        "custom_fields": order.custom_fields,
        "city_id": str(order.city_id),
        "service_area_id": str(order.service_area_id) if order.service_area_id else None,
        "scheduled_at": _utc(order.scheduled_at),
        "scheduled_until": _utc(order.scheduled_until),
        "cleaning_type": detail.cleaning_type,
        "approximate_area_sq_m": detail.approximate_area_sq_m,
        "rooms_count": detail.rooms_count,
        "additional_tasks": detail.additional_tasks,
        "provide_supplies": detail.provide_supplies,
        "line_items": items,
    }


def _record(order, topic, agreement, actor):
    from hyzmat.orders.events import record_event

    record_event(
        order,
        topic,
        actor=actor,
        entity_id=agreement.pk,
        entity_version=1 if topic == "agreement.proposed" else 2,
        payload={"order_id": str(order.pk)},
    )


def _set_pointers(order, *, active, pending):
    order.active_agreement_version = active
    order.pending_agreement_version = pending
    order.save(update_fields=["active_agreement_version", "pending_agreement_version"])


def _new_agreement(order, *, snapshot, author, side):
    latest = order.agreements.aggregate(version=Max("version"))["version"] or 0
    digest = hashlib.sha256(
        json.dumps(snapshot, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()
    agreement = OrderAgreement.objects.create(
        order=order,
        version=latest + 1,
        kind=snapshot["kind"],
        amount_minor=snapshot["amount_minor"],
        scope=snapshot["scope"],
        snapshot=snapshot,
        snapshot_hash=digest,
        proposed_by=author,
    )
    AgreementLineItem.objects.bulk_create(
        AgreementLineItem(agreement=agreement, position=position, **item)
        for position, item in enumerate(snapshot["line_items"], start=1)
    )
    AgreementAcceptance.objects.create(agreement=agreement, side=side, actor=author)
    _set_pointers(order, active=order.active_agreement_version, pending=agreement.version)
    return agreement


def _require_revision(order, version):
    agreement = order.agreements.filter(version=version, rejected_at__isnull=True).first()
    if agreement is None:
        raise _agreement_required()
    return agreement


def _active_agreement(order):
    return _require_revision(order, order.active_agreement_version)


def _set_phase(detail, phase, *fields):
    detail.phase = phase
    detail.save(update_fields=["phase", *fields])


def initialize(order, detail, terms):
    """Create typed detail and a client-approved revision while Order is locked."""
    if order.workflow != Workflow.HOME_SERVICE:
        raise _bad_request("Категория бытовой услуги обязательна.")
    if order.pricing_model not in PricingModel.values:
        raise _bad_request("Модель цены бытовой услуги неизвестна.")
    if terms.get("currency", "TMT") != "TMT":
        raise _bad_request("Валюта соглашения должна быть TMT.")
    home = _detail(order, detail)
    if order.pricing_model == PricingModel.DIAGNOSTIC_THEN_QUOTE:
        if home.service_kind == ServiceKind.CLEANING or terms.get("amount_minor") is not None:
            raise _bad_request("Для диагностики укажите только стоимость выезда.")
        fee = amount = _money(terms.get("diagnostic_fee_minor"))
        kind = AgreementKind.DIAGNOSTIC_VISIT
    else:
        if terms.get("diagnostic_fee_minor") is not None:
            raise _bad_request("Стоимость выезда задаётся отдельно только для диагностики.")
        fee = None
        amount = _money(terms.get("amount_minor"))
        kind = AgreementKind.WORK
    scope = _text(terms.get("scope", home.description), maximum=4000, required=True)
    snapshot = _snapshot(
        order,
        home,
        kind=kind,
        amount=amount,
        fee=fee,
        scope=scope,
        items=_line_items(terms.get("line_items", []), kind, amount),
    )
    agreement = _new_agreement(
        order, snapshot=snapshot, author=order.client, side=AgreementSide.CLIENT
    )
    _record(order, "agreement.proposed", agreement, order.client)


def validate_publish(order):
    agreement = _require_revision(order, order.pending_agreement_version)
    if not agreement.acceptances.filter(
        side=AgreementSide.CLIENT, actor_id=order.client_id
    ).exists():
        raise _agreement_required()


def accept_assignment_terms(order, executor, agreement_version):
    if agreement_version != order.pending_agreement_version or executor.pk == order.client_id:
        raise _agreement_required()
    validate_publish(order)
    agreement = _require_revision(order, agreement_version)
    AgreementAcceptance.objects.create(
        agreement=agreement, side=AgreementSide.EXECUTOR, actor=executor
    )
    _set_pointers(order, active=agreement.version, pending=None)
    _set_phase(order.home_service, HomeServicePhase.VISIT_AGREED)
    _record(order, "agreement.accepted", agreement, executor)


def reopen_terms(order):
    version = order.active_agreement_version or order.pending_agreement_version
    previous = _require_revision(order, version)
    order.active_agreement_version = None
    agreement = _new_agreement(
        order, snapshot=previous.snapshot, author=order.client, side=AgreementSide.CLIENT
    )
    _set_phase(order.home_service, HomeServicePhase.REQUESTED)
    _record(order, "agreement.proposed", agreement, order.client)


def start_work(order, actor):
    detail = order.home_service
    if order.pending_agreement_version is not None:
        raise _agreement_required()
    agreement = _active_agreement(order)
    if detail.phase == HomeServicePhase.VISIT_AGREED:
        phase = (
            HomeServicePhase.DIAGNOSTICS_IN_PROGRESS
            if agreement.kind == AgreementKind.DIAGNOSTIC_VISIT
            else HomeServicePhase.WORK_IN_PROGRESS
        )
    elif detail.phase == HomeServicePhase.WORK_APPROVED and agreement.kind == AgreementKind.WORK:
        phase = HomeServicePhase.WORK_IN_PROGRESS
    else:
        raise _invalid_transition("Работу нельзя начать в текущем состоянии.")
    _set_phase(detail, phase)


def complete_work(order, actor, report):
    detail = order.home_service
    if order.pending_agreement_version is not None:
        raise _agreement_required()
    agreement = _active_agreement(order)
    report = _text(report, maximum=4000)
    if detail.phase in {
        HomeServicePhase.DIAGNOSTICS_IN_PROGRESS,
        HomeServicePhase.DIAGNOSTICS_COMPLETE,
    }:
        if agreement.kind != AgreementKind.DIAGNOSTIC_VISIT:
            raise _invalid_transition("Текущая версия условий не относится к диагностике.")
        detail.diagnostics_only_completed = True
        if not detail.diagnostic_report:
            detail.diagnostic_report = _text(report, maximum=4000, required=True)
    elif detail.phase != HomeServicePhase.WORK_IN_PROGRESS or agreement.kind != AgreementKind.WORK:
        raise _invalid_transition("Работу нельзя завершить в текущем состоянии.")
    detail.completion_report = report
    _set_phase(
        detail,
        HomeServicePhase.REPORTED,
        "completion_report",
        "diagnostic_report",
        "diagnostics_only_completed",
    )


def confirm_completion(order, actor, has_problem, note):
    detail = order.home_service
    if detail.phase != HomeServicePhase.REPORTED:
        raise _invalid_transition("Отчёт ещё не готов к подтверждению.")
    detail.completion_note = _text(note, maximum=2000)
    phase = HomeServicePhase.PROBLEM_REPORTED if has_problem else HomeServicePhase.CONFIRMED
    _set_phase(detail, phase, "completion_note")


def auto_close_work(order):
    detail = order.home_service
    if detail.phase != HomeServicePhase.REPORTED:
        raise _invalid_transition("Отчёт ещё не готов к закрытию.")
    _set_phase(detail, HomeServicePhase.AUTO_CLOSED)


def cancel_work(order):
    _set_phase(order.home_service, HomeServicePhase.CANCELLED)


def _agreement_side(order, actor):
    if actor.pk == order.client_id:
        return AgreementSide.CLIENT
    if order.assignments.filter(executor_id=actor.pk, released_at__isnull=True).exists():
        return AgreementSide.EXECUTOR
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


def _proposal(order, actor, terms):
    side = _require_changeable(order, actor, "orders.agreements.propose")
    detail = order.home_service
    if order.pending_agreement_version is not None:
        raise _invalid_transition("Сначала закройте предыдущее предложение.")
    active = _active_agreement(order)
    if active.kind == AgreementKind.DIAGNOSTIC_VISIT:
        if side != AgreementSide.EXECUTOR or detail.phase not in {
            HomeServicePhase.DIAGNOSTICS_IN_PROGRESS,
            HomeServicePhase.DIAGNOSTICS_COMPLETE,
        }:
            raise _invalid_transition("Смету предлагает исполнитель после диагностики.")
        diagnostic_report = terms.get("diagnostic_report") or detail.diagnostic_report
        detail.diagnostic_report = _text(diagnostic_report, maximum=4000, required=True)
        _set_phase(detail, HomeServicePhase.REPAIR_PROPOSED, "diagnostic_report")
    elif terms.get("diagnostic_report"):
        raise _bad_request("Отчёт диагностики относится к первому предложению сметы.")
    amount = _money(terms.get("amount_minor"))
    scope = _text(terms.get("scope"), maximum=4000, required=True)
    snapshot = _snapshot(
        order,
        detail,
        kind=AgreementKind.WORK,
        amount=amount,
        fee=active.snapshot["diagnostic_fee_minor"],
        scope=scope,
        items=_line_items(terms.get("line_items", []), AgreementKind.WORK, amount),
    )
    if detail.diagnostic_report:
        snapshot["diagnostic_report"] = detail.diagnostic_report
    return _new_agreement(order, snapshot=snapshot, author=actor, side=side)


def propose_agreement(*, order_id, actor, expected_version, idempotency_key, terms):
    from hyzmat.orders.commands import bump_order, execute_command, expect_version, lock_order

    def operation():
        order = lock_order(order_id)
        _agreement_side(order, actor)
        expect_version(order, expected_version)
        agreement = _proposal(order, actor, terms)
        bump_order(order)
        _record(order, "agreement.proposed", agreement, actor)
        return order

    return execute_command(
        actor=actor,
        command="agreement.propose",
        idempotency_key=idempotency_key,
        payload={"order_id": str(order_id), "expected_version": expected_version, "terms": terms},
        operation=operation,
    )


def _resolve(order, agreement, actor, *, accept):
    side = _require_changeable(order, actor, "orders.agreements.respond")
    if order.pending_agreement_version != agreement.version or agreement.rejected_at:
        raise _invalid_transition("Версия больше не ожидает ответа.")
    detail = order.home_service
    if accept:
        if agreement.acceptances.filter(side=side).exists():
            raise _invalid_transition("Эта сторона уже подтвердила условия.")
        AgreementAcceptance.objects.create(agreement=agreement, side=side, actor=actor)
        _set_pointers(order, active=agreement.version, pending=None)
        if detail.phase == HomeServicePhase.REPAIR_PROPOSED:
            _set_phase(detail, HomeServicePhase.WORK_APPROVED)
    else:
        agreement.rejected_at = timezone.now()
        agreement.rejected_by = actor
        agreement.save(update_fields=["rejected_at", "rejected_by"])
        _set_pointers(order, active=order.active_agreement_version, pending=None)
        if detail.phase == HomeServicePhase.REPAIR_PROPOSED:
            _set_phase(detail, HomeServicePhase.DIAGNOSTICS_COMPLETE)


def resolve_agreement(*, agreement_id, actor, expected_version, idempotency_key, accept):
    from hyzmat.orders.commands import bump_order, execute_command, expect_version, lock_order
    from hyzmat.orders.events import record_event

    def operation():
        agreement = OrderAgreement.objects.filter(pk=agreement_id).first()
        if agreement is None:
            raise NotFound()
        order = lock_order(agreement.order_id)
        _agreement_side(order, actor)
        expect_version(order, expected_version)
        _resolve(order, agreement, actor, accept=accept)
        bump_order(order)
        if accept:
            _record(order, "agreement.accepted", agreement, actor)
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
