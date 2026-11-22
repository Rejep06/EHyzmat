import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from referencing import Registry
from referencing.exceptions import Unresolvable
from rest_framework.exceptions import NotFound

from hyzmat.access_control.authorization import is_restricted
from hyzmat.catalog.models import AssignmentMode, Category, PricingModel, Workflow
from hyzmat.catalog.services import category_available
from hyzmat.core.errors import DomainError
from hyzmat.executors.models import ExecutorProfile
from hyzmat.geo.models import City, ServiceArea
from hyzmat.geo.services import launched_cities

from . import matching
from .events import order_correlation, record_event
from .models import (
    CompletionOutcome,
    IdempotencyRecord,
    InvitationStatus,
    Order,
    OrderStatus,
    SearchRound,
)

PRE_WORK = (OrderStatus.ASSIGNED, OrderStatus.EN_ROUTE, OrderStatus.ARRIVED)
SEARCHING = (OrderStatus.SEARCHING, OrderStatus.NEGOTIATING)
REOPENABLE = (*PRE_WORK, *SEARCHING, OrderStatus.CANCELLED, OrderStatus.EXPIRED)
KEY_PATTERN = re.compile(r"^[!-~]{1,128}$")
SEARCH_COMMANDS = ("orders.publish", "orders.reopen-search")
CREATE_COMMANDS = ("orders.create", "appointments.book")
SEARCH_FIELDS = (
    "search_round",
    "status",
    "assignment_mode",
    "scheduled_at",
    "scheduled_until",
    "dispatch_at",
    "dispatch_executor_profile",
)


@dataclass(frozen=True)
class CommandResult:
    order_id: UUID
    status_version: int
    replayed: bool = False


class CommandEncoder(DjangoJSONEncoder):
    def default(self, value):
        if isinstance(value, datetime):
            return value.isoformat()
        return super().default(value)


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, cls=CommandEncoder, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _command_lock(*dimensions):
    key = int.from_bytes(bytes.fromhex(_digest(dimensions)[:16]), signed=True)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [key])


def _check_order_creation_rate(actor, command):
    if command in SEARCH_COMMANDS:
        group, commands, maximum = "search", SEARCH_COMMANDS, 10
    elif command in CREATE_COMMANDS:
        group, commands, maximum = "create", CREATE_COMMANDS, 20
    else:
        return
    _command_lock("orders.rate", actor.pk, group)
    recent = IdempotencyRecord.objects.filter(
        actor=actor, command__in=commands, created_at__gt=timezone.now() - timedelta(minutes=1)
    )
    if recent.count() >= maximum:
        raise DomainError(
            "RATE_LIMITED", "Слишком много запросов.", status_code=429, retryable=True
        )


@transaction.atomic
def execute_command(*, actor, command, idempotency_key, payload, operation: Callable[[], Order]):
    if not actor.is_authenticated or not actor.is_active:
        raise DomainError("AUTH_REQUIRED", "Требуется вход в аккаунт.", status_code=401)
    if not isinstance(idempotency_key, str) or not KEY_PATTERN.fullmatch(idempotency_key):
        raise DomainError("BAD_REQUEST", "Укажите корректный Idempotency-Key.")
    key_digest = _digest(idempotency_key)
    payload_digest = _digest(payload)
    _command_lock("orders.command", actor.pk, command, key_digest)
    previous = IdempotencyRecord.objects.filter(
        actor=actor, command=command, key_digest=key_digest
    ).first()
    if previous is not None:
        if previous.payload_digest != payload_digest:
            raise DomainError(
                "IDEMPOTENCY_CONFLICT",
                "Ключ уже использован с другими параметрами.",
                status_code=409,
            )
        return CommandResult(previous.order_id, previous.status_version, replayed=True)

    _check_order_creation_rate(actor, command)
    with order_correlation():
        order = operation()
    IdempotencyRecord.objects.create(
        actor=actor,
        command=command,
        key_digest=key_digest,
        payload_digest=payload_digest,
        order=order,
        status_version=order.status_version,
    )
    return CommandResult(order.pk, order.status_version)


def lock_order(order_id):
    order = (
        Order.objects.select_for_update(of=("self",))
        .select_related("city", "category", "category__current_config")
        .filter(pk=order_id)
        .first()
    )
    if order is None:
        raise NotFound()
    return order


def expect_version(order, expected_version):
    if order.status_version != expected_version:
        raise DomainError(
            "STALE_VERSION",
            "Версия заказа изменилась.",
            status_code=412,
            fields={"status_version": order.status_version},
        )


def bump_order(order, *, fields=()):
    order.status_version += 1
    order.save(update_fields=[*fields, "status_version", "updated_at"])


def invalid_transition():
    return DomainError(
        "INVALID_TRANSITION", "Команда недоступна в текущем состоянии.", status_code=409
    )


def _order_command(order_id, *, actor, expected_version, idempotency_key, name, action, **data):
    def operation():
        order = lock_order(order_id)
        if order.workflow == Workflow.APPOINTMENT and name.startswith("orders."):
            from .queries import visible_orders

            if not visible_orders(actor).filter(pk=order.pk).exists():
                raise NotFound()
            raise invalid_transition()
        return action(order, actor, expected_version, **data)

    return execute_command(
        actor=actor,
        command=name,
        idempotency_key=idempotency_key,
        payload={"order_id": order_id, "expected_version": expected_version, **data},
        operation=operation,
    )


def _ensure_client(order, actor):
    if order.client_id != actor.pk:
        raise NotFound()


def _ensure_create_access(actor, city, category):
    if not actor.is_active or is_restricted(
        actor, "orders.create", region_id=city.region_id, category_id=category.pk
    ):
        raise DomainError("FORBIDDEN_SCOPE", "Действие ограничено.", status_code=403)
    _ensure_catalog_available(city, category)


def _ensure_catalog_available(city, category):
    if category.workflow not in {Workflow.HOME_SERVICE, Workflow.TAXI, Workflow.DELIVERY}:
        raise DomainError("WORKFLOW_UNAVAILABLE", "Этот сценарий пока недоступен.", status_code=409)
    if not launched_cities().filter(pk=city.pk).exists():
        raise DomainError("REGION_NOT_LAUNCHED", "Территория ещё не запущена.", status_code=409)
    if not category_available(category.pk, city_id=city.pk):
        raise DomainError("CATEGORY_NOT_APPROVED", "Категория недоступна.", status_code=403)


def _ensure_area(order):
    if (
        order.service_area_id
        and not ServiceArea.objects.filter(
            pk=order.service_area_id, city=order.city, is_active=True
        ).exists()
    ):
        raise DomainError("REGION_NOT_LAUNCHED", "Зона обслуживания недоступна.", status_code=409)


def _ensure_mode(category, assignment_mode, pricing_model):
    allowed_modes = {AssignmentMode.DIRECT, AssignmentMode.FIRST_AVAILABLE}
    if category.workflow == Workflow.TAXI:
        allowed_modes.add(AssignmentMode.BIDDING)
        if pricing_model not in {PricingModel.FIXED, PricingModel.NEGOTIATED}:
            raise DomainError("BAD_REQUEST", "Такси требует согласуемую цену поездки.")
    elif category.workflow == Workflow.DELIVERY and pricing_model not in {
        PricingModel.FIXED,
        PricingModel.NEGOTIATED,
    }:
        raise DomainError("BAD_REQUEST", "Доставка требует согласуемую цену отправления.")
    if assignment_mode not in allowed_modes:
        raise DomainError(
            "WORKFLOW_UNAVAILABLE", "Этот способ поиска пока недоступен.", status_code=409
        )
    config = category.current_config
    if config is None or (
        assignment_mode not in config.assignment_modes or pricing_model not in config.pricing_models
    ):
        raise DomainError("BAD_REQUEST", "Категория не поддерживает выбранные условия поиска.")


def _validate_schedule(scheduled_at, scheduled_until):
    if scheduled_at is None and scheduled_until is None:
        return
    if (
        not isinstance(scheduled_at, datetime)
        or not isinstance(scheduled_until, datetime)
        or timezone.is_naive(scheduled_at)
        or timezone.is_naive(scheduled_until)
        or scheduled_at < timezone.now()
        or not timedelta(0) < scheduled_until - scheduled_at <= timedelta(hours=24)
    ):
        raise DomainError("BAD_REQUEST", "Укажите будущий интервал продолжительностью до 24 часов.")


def _taxi_schedule(scheduled_at, scheduled_until):
    if isinstance(scheduled_at, datetime) and scheduled_until is None:
        scheduled_until = scheduled_at + timedelta(minutes=settings.HYZMAT_TAXI_RESERVATION_MINUTES)
    return scheduled_at, scheduled_until


def _workflow_services(order):
    if order.workflow == Workflow.TAXI:
        from hyzmat.taxi import services
    elif order.workflow == Workflow.DELIVERY:
        from hyzmat.delivery import services
    else:
        from hyzmat.home_services import services
    return services


def _validate_custom_fields(config, values):
    if not isinstance(values, dict):
        raise DomainError("BAD_REQUEST", "Дополнительные поля должны быть объектом.")
    try:
        if len(json.dumps(values, allow_nan=False, ensure_ascii=False).encode()) > 16_000:
            raise DomainError("BAD_REQUEST", "Дополнительные поля превышают лимит размера.")
        schema = config.order_form_schema
        if schema:
            Draft202012Validator.check_schema(schema)
            valid = Draft202012Validator(schema, registry=Registry()).is_valid(values)
        else:
            valid = not values
    except (SchemaError, Unresolvable, RecursionError, TypeError, ValueError):
        raise DomainError("BAD_REQUEST", "Некорректные дополнительные поля заказа.") from None
    if not valid:
        raise DomainError("BAD_REQUEST", "Дополнительные поля не соответствуют форме категории.")


def create(
    *,
    actor,
    idempotency_key,
    category_id,
    city_id,
    assignment_mode=None,
    pricing_model,
    detail,
    terms,
    scheduled_at=None,
    scheduled_until=None,
    service_area_id=None,
    attachment_ids=(),
    custom_fields=None,
    workflow=None,
    quote_id=None,
    ride_mode=None,
):
    from hyzmat.communications.attachments import attach_order_photos

    data = {
        "category_id": category_id,
        "city_id": city_id,
        "assignment_mode": assignment_mode,
        "pricing_model": pricing_model,
        "scheduled_at": scheduled_at,
        "scheduled_until": scheduled_until,
        "service_area_id": service_area_id,
        "custom_fields": {} if custom_fields is None else custom_fields,
    }

    def operation():
        category = Category.objects.select_related("current_config").filter(pk=category_id).first()
        city = City.objects.filter(pk=city_id).first()
        if category is None or city is None:
            raise NotFound()
        _ensure_create_access(actor, city, category)
        if category.workflow != (workflow or Workflow.HOME_SERVICE):
            raise DomainError("BAD_REQUEST", "Тип заказа не соответствует категории.")
        order_data = data.copy()
        if category.workflow in {Workflow.TAXI, Workflow.DELIVERY}:
            order_data["assignment_mode"] = assignment_mode or AssignmentMode.FIRST_AVAILABLE
            if attachment_ids:
                raise DomainError("BAD_REQUEST", "Фотографии заявки доступны для бытовых заказов.")
        if category.workflow == Workflow.TAXI:
            if ride_mode is not None:
                from hyzmat.taxi.pricing_math import assignment_for_mode

                try:
                    selected_mode = assignment_for_mode(ride_mode)
                except ValueError as error:
                    raise DomainError("BAD_REQUEST", str(error)) from None
                if assignment_mode is not None and assignment_mode != selected_mode:
                    raise DomainError("BAD_REQUEST", "Способ поиска противоречит режиму заказа.")
                order_data["assignment_mode"] = selected_mode
            order_data["scheduled_at"], order_data["scheduled_until"] = _taxi_schedule(
                scheduled_at, scheduled_until
            )
        elif (
            category.workflow == Workflow.DELIVERY
            and isinstance(scheduled_at, datetime)
            and scheduled_until is None
        ):
            order_data["scheduled_until"] = scheduled_at + timedelta(
                minutes=settings.HYZMAT_ORDER_IMMEDIATE_MINUTES
            )
        _ensure_mode(category, order_data["assignment_mode"], pricing_model)
        _validate_schedule(order_data["scheduled_at"], order_data["scheduled_until"])
        _validate_custom_fields(category.current_config, data["custom_fields"])
        if category.workflow == Workflow.TAXI and quote_id is not None:
            _command_lock("taxi.active-client", actor.pk)
            existing = Order.objects.filter(client=actor, workflow=Workflow.TAXI,
                status__in=(OrderStatus.DRAFT, *SEARCHING, *PRE_WORK, OrderStatus.IN_PROGRESS)).first()
            if existing is not None:
                raise DomainError("TAXI_ACTIVE_ORDER", "У вас уже есть активная поездка. Откройте её вместо повторного заказа.",
                                  status_code=409, fields={"order_id": str(existing.pk)})
        order = Order(
            workflow=category.workflow,
            client=actor,
            city=city,
            category=category,
            category_config=category.current_config,
            **{
                key: value
                for key, value in order_data.items()
                if key not in {"category_id", "city_id"}
            },
        )
        _ensure_area(order)
        order.save(force_insert=True)
        initial_terms = terms
        pricing_snapshot = {}
        if category.workflow == Workflow.TAXI:
            from hyzmat.taxi.pricing import consume_quote

            initial_terms, pricing_snapshot = consume_quote(
                order, quote_id=quote_id, detail=detail, terms=terms
            )
        elif quote_id is not None or ride_mode is not None:
            raise DomainError("BAD_REQUEST", "Расчёт такси неприменим к другому типу заказа.")
        _workflow_services(order).initialize(order, detail, initial_terms)
        if pricing_snapshot:
            order.taxi.pricing_snapshot = pricing_snapshot
            order.taxi.save(update_fields=["pricing_snapshot"])
        attach_order_photos(order, actor, attachment_ids)
        return order

    payload = {**data, "detail": detail, "terms": terms, "attachment_ids": attachment_ids}
    if quote_id is not None:
        payload["quote_id"] = str(quote_id)
    if ride_mode is not None:
        payload["ride_mode"] = ride_mode
    if workflow is not None and workflow != Workflow.HOME_SERVICE:
        payload["workflow"] = workflow
    return execute_command(
        actor=actor,
        command="orders.create",
        idempotency_key=idempotency_key,
        payload=payload,
        operation=operation,
    )


def _ensure_target(order, executor_profile_id):
    if (order.assignment_mode == AssignmentMode.DIRECT) != (executor_profile_id is not None):
        raise DomainError("BAD_REQUEST", "Выберите исполнителя только для прямого приглашения.")


def _search_status(order):
    return (
        OrderStatus.NEGOTIATING
        if order.assignment_mode == AssignmentMode.BIDDING
        else OrderStatus.SEARCHING
    )


def _clear_dispatch(order):
    order.dispatch_at = None
    order.dispatch_executor_profile_id = None


def _open_round(order, now, executor_profile_id):
    _ensure_target(order, executor_profile_id)
    if order.scheduled_until is not None and order.scheduled_until <= now:
        raise invalid_transition()
    order.search_round += 1
    order.status = _search_status(order)
    _clear_dispatch(order)
    seconds = getattr(settings, "HYZMAT_ORDER_SEARCH_SECONDS", 900)
    if order.workflow == Workflow.TAXI:
        from hyzmat.taxi.pricing import search_seconds

        seconds = search_seconds(order)
    expires_at = now + timedelta(seconds=seconds)
    if order.workflow in {Workflow.TAXI, Workflow.DELIVERY} and order.scheduled_until is not None:
        expires_at = min(expires_at, order.scheduled_until)
    round_ = SearchRound.objects.create(
        order=order,
        number=order.search_round,
        assignment_mode=order.assignment_mode,
        agreement_version=order.pending_agreement_version,
        started_at=now,
        expires_at=expires_at,
    )
    recipients = matching.invite_wave(order, round_, now, executor_profile_id=executor_profile_id)
    bump_order(order, fields=SEARCH_FIELDS)
    return recipients


def _dispatch_search(order, now, executor_profile_id):
    if order.workflow == Workflow.TAXI and order.scheduled_at is not None:
        lead = timedelta(seconds=settings.HYZMAT_TAXI_DISPATCH_LEAD_SECONDS)
        dispatch_at = order.scheduled_at - lead
        if dispatch_at > now:
            _ensure_target(order, executor_profile_id)
            if (
                executor_profile_id is not None
                and not ExecutorProfile.objects.filter(pk=executor_profile_id).exists()
            ):
                raise DomainError(
                    "CATEGORY_NOT_APPROVED",
                    "Исполнитель недоступен для этой услуги.",
                    status_code=403,
                )
            order.status = _search_status(order)
            order.dispatch_at = dispatch_at
            order.dispatch_executor_profile_id = executor_profile_id
            bump_order(order, fields=SEARCH_FIELDS)
            return []
    return _open_round(order, now, executor_profile_id)


def _publish(order, actor, expected_version, executor_profile_id):
    _ensure_client(order, actor)
    expect_version(order, expected_version)
    if order.status != OrderStatus.DRAFT:
        raise invalid_transition()
    _ensure_create_access(actor, order.city, order.category)
    _ensure_mode(order.category, order.assignment_mode, order.pricing_model)
    _ensure_area(order)
    _workflow_services(order).validate_publish(order)
    if order.workflow == Workflow.TAXI:
        from hyzmat.taxi.pricing import validate_initial_publish

        validate_initial_publish(order)
    recipients = _dispatch_search(order, timezone.now(), executor_profile_id)
    record_event(order, "order.published", actor=actor, recipients=[order.client_id, *recipients])
    return order


def publish(order_id, *, actor, expected_version, idempotency_key, executor_profile_id=None):
    return _order_command(
        order_id,
        actor=actor,
        expected_version=expected_version,
        idempotency_key=idempotency_key,
        name="orders.publish",
        action=_publish,
        executor_profile_id=executor_profile_id,
    )


def _close_round(order, now, *, expired=False):
    round_ = order.search_rounds.filter(number=order.search_round, closed_at__isnull=True).first()
    if round_ is None:
        return
    round_.invitations.filter(status=InvitationStatus.PENDING).update(
        status=InvitationStatus.EXPIRED if expired else InvitationStatus.CLOSED, responded_at=now
    )
    round_.closed_at = now
    round_.next_wave_at = None
    round_.save(update_fields=["closed_at", "next_wave_at"])
    if order.workflow == Workflow.TAXI:
        from hyzmat.taxi.offers import close_offers

        close_offers(round_, now)
    return round_


def _active_assignment(order):
    return order.assignments.filter(released_at__isnull=True).first()


def _assignee(order, actor):
    assignment = _active_assignment(order)
    if assignment is None or assignment.executor_id != actor.pk:
        raise NotFound()
    return assignment


def assign_candidate(order, invitation, executor, now, *, accept_terms, actor=None):
    """Reserve an eligible executor under the calling command's order lock."""
    from hyzmat.communications.services import create_order_conversation

    if _active_assignment(order) is not None:
        raise matching.already_assigned_error()
    executor = matching.lock_executor(executor.pk)
    now = max(now, timezone.now())
    if (
        invitation.order_id != order.pk
        or invitation.executor_id != executor.pk
        or invitation.search_round.number != order.search_round
        or order.status != _search_status(order)
        or invitation.status != InvitationStatus.PENDING
        or invitation.expires_at <= now
        or invitation.search_round.closed_at is not None
        or invitation.search_round.expires_at <= now
        or (order.workflow == Workflow.TAXI and invitation.executor_service_id is None)
    ):
        raise matching.expired_invitation_error()
    _ensure_catalog_available(order.city, order.category)
    _ensure_mode(order.category, order.assignment_mode, order.pricing_model)
    _ensure_area(order)
    service = matching.verify_candidate(
        order, executor, now, executor_service_id=invitation.executor_service_id
    )
    assignment = matching.assign(order, invitation.search_round, invitation, executor, now)
    order.status = OrderStatus.ASSIGNED
    bump_order(order, fields=("status",))
    if order.workflow == Workflow.TAXI:
        _workflow_services(order).set_vehicle_snapshot(order, executor, service.vehicle)
    accept_terms(order, executor)
    _close_round(order, now)
    create_order_conversation(assignment)
    record_event(order, "order.assigned", actor=actor or executor)
    return order


def _accept_order(order, actor, expected_version, search_round, agreement_version):
    invitation = (
        order.invitations.filter(executor=actor, search_round__number=search_round)
        .select_related("search_round")
        .first()
    )
    if invitation is None:
        raise NotFound()
    if search_round != order.search_round:
        raise matching.expired_invitation_error()
    if _active_assignment(order) is not None:
        raise matching.already_assigned_error()
    now = timezone.now()
    if (
        order.status != OrderStatus.SEARCHING
        or invitation.status != InvitationStatus.PENDING
        or invitation.expires_at <= now
        or invitation.search_round.closed_at is not None
    ):
        raise matching.expired_invitation_error()
    expect_version(order, expected_version)
    if (
        agreement_version != invitation.agreement_version
        or agreement_version != order.pending_agreement_version
    ):
        raise DomainError("STALE_VERSION", "Версия условий изменилась.", status_code=412)
    services = _workflow_services(order)
    return assign_candidate(
        order,
        invitation,
        actor,
        now,
        accept_terms=lambda current, executor: services.accept_assignment_terms(
            current, executor, agreement_version
        ),
    )


def accept_order(
    order_id, *, actor, expected_version, idempotency_key, search_round, agreement_version
):
    return _order_command(
        order_id,
        actor=actor,
        expected_version=expected_version,
        idempotency_key=idempotency_key,
        name="orders.accept",
        action=_accept_order,
        search_round=search_round,
        agreement_version=agreement_version,
    )


def _expire_order(order, now, actor=None):
    from hyzmat.core.telemetry import matching_result

    round_ = _close_round(order, now, expired=True)
    _clear_dispatch(order)
    order.status = OrderStatus.EXPIRED
    bump_order(order, fields=("status", "dispatch_at", "dispatch_executor_profile"))
    record_event(order, "order.updated", actor=actor)
    matching_result(
        workflow=order.workflow,
        assignment_mode=order.assignment_mode,
        outcome="expired",
        started_at=round_.started_at if round_ is not None else None,
        finished_at=now,
    )


def _decline_invitation(order, actor, expected_version, search_round):
    invitation = (
        order.invitations.filter(executor=actor, search_round__number=search_round)
        .select_related("search_round")
        .first()
    )
    if invitation is None:
        raise NotFound()
    now = timezone.now()
    if (
        search_round != order.search_round
        or order.status not in SEARCHING
        or invitation.status != InvitationStatus.PENDING
        or invitation.expires_at <= now
    ):
        raise matching.expired_invitation_error()
    expect_version(order, expected_version)
    invitation.status = InvitationStatus.DECLINED
    invitation.responded_at = now
    invitation.save(update_fields=["status", "responded_at"])
    if order.workflow == Workflow.TAXI and order.assignment_mode == AssignmentMode.BIDDING:
        from hyzmat.taxi.offers import close_offers

        close_offers(invitation.search_round, now, executor_id=actor.pk)
    if order.assignment_mode == AssignmentMode.DIRECT:
        _expire_order(order, now, actor)
    elif not invitation.search_round.invitations.filter(
        status=InvitationStatus.PENDING, expires_at__gt=now
    ).exists():
        round_ = invitation.search_round
        if round_.next_wave_at is None:
            _expire_order(order, now)
        else:
            round_.next_wave_at = now
            round_.save(update_fields=["next_wave_at"])
    return order


def decline_invitation(order_id, *, actor, expected_version, idempotency_key, search_round):
    return _order_command(
        order_id,
        actor=actor,
        expected_version=expected_version,
        idempotency_key=idempotency_key,
        name="orders.decline",
        action=_decline_invitation,
        search_round=search_round,
    )


def _reopen_search(
    order,
    actor,
    expected_version,
    assignment_mode,
    executor_profile_id,
    amount_minor=None,
    schedule=None,
):
    _ensure_client(order, actor)
    expect_version(order, expected_version)
    if order.status not in REOPENABLE:
        raise invalid_transition()
    if order.workflow == Workflow.TAXI and order.taxi.pricing_snapshot:
        raise DomainError(
            "TAXI_REQUOTE_REQUIRED",
            "Отмените текущий поиск, получите новый расчёт и подтвердите новую поездку.",
            status_code=409,
        )
    if not (order.search_round or order.dispatch_at) and not (
        order.workflow == Workflow.TAXI and order.events.filter(type="order.published").exists()
    ):
        raise invalid_transition()
    _ensure_create_access(actor, order.city, order.category)
    _ensure_mode(order.category, assignment_mode, order.pricing_model)
    _ensure_area(order)
    if (amount_minor is not None or schedule is not None) and order.workflow != Workflow.TAXI:
        raise DomainError("BAD_REQUEST", "Изменение условий поиска доступно только для такси.")
    if schedule is not None:
        if (
            not isinstance(schedule, dict)
            or "scheduled_at" not in schedule
            or schedule.keys() - {"scheduled_at", "scheduled_until"}
        ):
            raise DomainError("BAD_REQUEST", "Некорректное время подачи.")
        order.scheduled_at, order.scheduled_until = _taxi_schedule(
            schedule["scheduled_at"], schedule.get("scheduled_until")
        )
        _validate_schedule(order.scheduled_at, order.scheduled_until)
    now = timezone.now()
    _close_round(order, now)
    previous = _active_assignment(order)
    if previous is not None:
        matching.release_capacity(previous, now, release_assignment=True)
    order.assignment_mode = assignment_mode
    services = _workflow_services(order)
    if order.workflow == Workflow.TAXI:
        services.reopen_terms(order, amount_minor=amount_minor)
    else:
        services.reopen_terms(order)
    recipients = _dispatch_search(order, now, executor_profile_id)
    if previous is not None:
        recipients.append(previous.executor_id)
    record_event(order, "order.published", actor=actor, recipients=[order.client_id, *recipients])
    return order


def reopen_search(
    order_id,
    *,
    actor,
    expected_version,
    idempotency_key,
    assignment_mode,
    executor_profile_id=None,
    amount_minor=None,
    schedule=None,
):
    overrides = {}
    if amount_minor is not None:
        overrides["amount_minor"] = amount_minor
    if schedule is not None:
        overrides["schedule"] = schedule
    return _order_command(
        order_id,
        actor=actor,
        expected_version=expected_version,
        idempotency_key=idempotency_key,
        name="orders.reopen-search",
        action=_reopen_search,
        assignment_mode=assignment_mode,
        executor_profile_id=executor_profile_id,
        **overrides,
    )


def _cancel(order, actor, expected_version, reason):
    is_client = order.client_id == actor.pk
    assignment = _active_assignment(order) if is_client else _assignee(order, actor)
    expect_version(order, expected_version)
    allowed = (
        (*PRE_WORK, OrderStatus.DRAFT, *SEARCHING, OrderStatus.EXPIRED) if is_client else PRE_WORK
    )
    if order.status not in allowed:
        raise invalid_transition()
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 800:
        raise DomainError("BAD_REQUEST", "Укажите причину отмены.")
    now = timezone.now()
    _close_round(order, now)
    recipients = [order.client_id]
    if assignment is not None:
        matching.release_capacity(assignment, now, release_assignment=True)
        recipients.append(assignment.executor_id)
    services = _workflow_services(order)
    if order.workflow in {Workflow.TAXI, Workflow.DELIVERY}:
        services.cancel_work(order, reason=reason.strip(), now=now)
    else:
        services.cancel_work(order)
    _clear_dispatch(order)
    order.status = OrderStatus.CANCELLED
    bump_order(order, fields=("status", "dispatch_at", "dispatch_executor_profile"))
    record_event(
        order, "order.cancelled", actor=actor, recipients=recipients, private_note=reason.strip()
    )
    return order


def cancel(order_id, *, actor, expected_version, idempotency_key, reason):
    return _order_command(
        order_id,
        actor=actor,
        expected_version=expected_version,
        idempotency_key=idempotency_key,
        name="orders.cancel",
        action=_cancel,
        reason=reason,
    )


def _progress(order, actor, expected_version, target):
    assignment = _assignee(order, actor)
    expect_version(order, expected_version)
    allowed = {
        OrderStatus.EN_ROUTE: (OrderStatus.ASSIGNED,),
        OrderStatus.ARRIVED: (OrderStatus.ASSIGNED, OrderStatus.EN_ROUTE),
        OrderStatus.IN_PROGRESS: (OrderStatus.ARRIVED, OrderStatus.IN_PROGRESS),
    }
    if order.workflow == Workflow.TAXI:
        allowed[OrderStatus.ARRIVED] = (OrderStatus.EN_ROUTE,)
        allowed[OrderStatus.IN_PROGRESS] = (OrderStatus.ARRIVED,)
    elif order.workflow == Workflow.DELIVERY:
        allowed[OrderStatus.ARRIVED] = (OrderStatus.EN_ROUTE,)
        if target == OrderStatus.IN_PROGRESS:
            raise invalid_transition()
    if order.status not in allowed[target]:
        raise invalid_transition()
    now = timezone.now()
    matching.activate_capacity(assignment, now)
    services = _workflow_services(order)
    if target == OrderStatus.IN_PROGRESS:
        services.start_work(order, actor)
    elif order.workflow in {Workflow.TAXI, Workflow.DELIVERY}:
        if target == OrderStatus.EN_ROUTE:
            services.mark_en_route(order, now)
        elif target == OrderStatus.ARRIVED:
            services.mark_arrived(order, now)
    order.status = target
    bump_order(order, fields=("status",))
    record_event(order, "order.updated", actor=actor)
    return order


def en_route(order_id, *, actor, expected_version, idempotency_key):
    return _order_command(
        order_id,
        actor=actor,
        expected_version=expected_version,
        idempotency_key=idempotency_key,
        name="orders.en-route",
        action=_progress,
        target=OrderStatus.EN_ROUTE,
    )


def arrive(order_id, *, actor, expected_version, idempotency_key):
    return _order_command(
        order_id,
        actor=actor,
        expected_version=expected_version,
        idempotency_key=idempotency_key,
        name="orders.arrive",
        action=_progress,
        target=OrderStatus.ARRIVED,
    )


def start(order_id, *, actor, expected_version, idempotency_key):
    return _order_command(
        order_id,
        actor=actor,
        expected_version=expected_version,
        idempotency_key=idempotency_key,
        name="orders.start",
        action=_progress,
        target=OrderStatus.IN_PROGRESS,
    )


def _complete(
    order, actor, expected_version, report, early_end_reason=None, reported_amount_minor=None
):
    assignment = _assignee(order, actor)
    expect_version(order, expected_version)
    if order.status != OrderStatus.IN_PROGRESS or order.workflow == Workflow.DELIVERY:
        raise invalid_transition()
    now = timezone.now()
    services = _workflow_services(order)
    if order.workflow == Workflow.TAXI:
        services.complete_trip(
            order,
            actor,
            now=now,
            report=report,
            early_end_reason=early_end_reason,
            reported_amount_minor=reported_amount_minor,
        )
        return _finish(order, None, now, actor=actor)
    if early_end_reason is not None or reported_amount_minor is not None:
        raise DomainError("BAD_REQUEST", "Досрочное завершение доступно для поездки на такси.")
    services.complete_work(order, actor, report)
    matching.release_capacity(assignment, now, release_assignment=False)
    hours = getattr(settings, "HYZMAT_ORDER_CONFIRM_HOURS", 24)
    order.completion_due_at = now + timedelta(hours=hours) if hours is not None else None
    order.status = OrderStatus.AWAITING_CONFIRMATION
    bump_order(order, fields=("status", "completion_due_at"))
    record_event(order, "order.updated", actor=actor)
    return order


def complete(
    order_id,
    *,
    actor,
    expected_version,
    idempotency_key,
    report="",
    early_end_reason=None,
    reported_amount_minor=None,
):
    overrides = {}
    if early_end_reason is not None:
        overrides["early_end_reason"] = early_end_reason
    if reported_amount_minor is not None:
        overrides["reported_amount_minor"] = reported_amount_minor
    return _order_command(
        order_id,
        actor=actor,
        expected_version=expected_version,
        idempotency_key=idempotency_key,
        name="orders.complete",
        action=_complete,
        report=report,
        **overrides,
    )


def _finish(order, outcome, now, *, actor=None, event_type="order.updated"):
    assignment = _active_assignment(order)
    recipients = [order.client_id]
    if assignment is not None:
        matching.release_capacity(assignment, now, release_assignment=True)
        recipients.append(assignment.executor_id)
    order.status = OrderStatus.COMPLETED
    order.completion_outcome = outcome
    order.completion_due_at = None
    bump_order(order, fields=("status", "completion_outcome", "completion_due_at"))
    record_event(order, event_type, actor=actor, recipients=recipients)
    return order


def _confirm_completion(order, actor, expected_version, has_problem, note):
    from hyzmat.home_services import services as home

    _ensure_client(order, actor)
    expect_version(order, expected_version)
    if order.workflow != Workflow.HOME_SERVICE or order.status != OrderStatus.AWAITING_CONFIRMATION:
        raise invalid_transition()
    if has_problem and not note.strip():
        raise DomainError("BAD_REQUEST", "Опишите проблему.")
    home.confirm_completion(order, actor, has_problem, note)
    outcome = (
        CompletionOutcome.CLIENT_REPORTED_PROBLEM
        if has_problem
        else CompletionOutcome.CLIENT_CONFIRMED
    )
    return _finish(order, outcome, timezone.now(), actor=actor)


def confirm_completion(
    order_id, *, actor, expected_version, idempotency_key, has_problem=False, note=""
):
    return _order_command(
        order_id,
        actor=actor,
        expected_version=expected_version,
        idempotency_key=idempotency_key,
        name="orders.confirm-completion",
        action=_confirm_completion,
        has_problem=has_problem,
        note=note,
    )


def _run_due(queryset, action, limit):
    if not 1 <= limit <= 1000:
        raise ValueError("Worker batch size must be between 1 and 1000.")
    processed = 0
    for order_id in list(queryset.values_list("pk", flat=True)[:limit]):
        with transaction.atomic(), order_correlation():
            order = (
                Order.objects.select_for_update(skip_locked=True, of=("self",))
                .select_related("city")
                .filter(pk=order_id)
                .first()
            )
            if order is not None and action(order, timezone.now()):
                processed += 1
    return processed


def auto_close_due(*, limit=100):
    from hyzmat.home_services import services as home

    def action(order, now):
        if (
            order.status != OrderStatus.AWAITING_CONFIRMATION
            or order.completion_due_at is None
            or order.completion_due_at > now
        ):
            return False
        home.auto_close_work(order)
        _finish(order, CompletionOutcome.AUTO_CLOSED_NO_RESPONSE, now)
        return True

    return _run_due(
        Order.objects.filter(
            workflow=Workflow.HOME_SERVICE,
            status=OrderStatus.AWAITING_CONFIRMATION,
            completion_due_at__lte=timezone.now(),
        ).order_by("completion_due_at", "pk"),
        action,
        limit,
    )


def advance_searches(*, limit=100):
    def action(order, now):
        if order.status not in SEARCHING:
            return False
        if order.dispatch_at is not None:
            if order.dispatch_at > now:
                return False
            try:
                # A selected driver may have lost eligibility while the request waited.
                # Savepoint keeps the failed round from consuming a search number.
                with transaction.atomic():
                    _ensure_create_access(order.client, order.city, order.category)
                    _ensure_mode(order.category, order.assignment_mode, order.pricing_model)
                    _ensure_area(order)
                    _workflow_services(order).validate_publish(order)
                    recipients = _open_round(order, now, order.dispatch_executor_profile_id)
            except DomainError:
                order.refresh_from_db()
                _expire_order(order, now)
            else:
                record_event(order, "order.published", recipients=[order.client_id, *recipients])
            return True
        round_ = order.search_rounds.filter(
            number=order.search_round, closed_at__isnull=True
        ).first()
        if round_ is None:
            return False
        if round_.expires_at <= now or (
            order.scheduled_until is not None and order.scheduled_until <= now
        ):
            _expire_order(order, now)
            return True
        if round_.next_wave_at is None or round_.next_wave_at > now:
            return False
        try:
            _ensure_create_access(order.client, order.city, order.category)
            _ensure_mode(order.category, order.assignment_mode, order.pricing_model)
            _ensure_area(order)
        except DomainError:
            _expire_order(order, now)
            return True
        round_.invitations.filter(status=InvitationStatus.PENDING, expires_at__lte=now).update(
            status=InvitationStatus.EXPIRED, responded_at=now
        )
        recipients = matching.invite_wave(order, round_, now)
        bump_order(order)
        record_event(order, "order.published", recipients=[order.client_id, *recipients])
        return True

    now = timezone.now()
    rounds = SearchRound.objects.filter(closed_at__isnull=True).filter(
        Q(expires_at__lte=now) | Q(next_wave_at__lte=now) | Q(order__scheduled_until__lte=now)
    )
    return _run_due(
        Order.objects.filter(status__in=SEARCHING)
        .filter(Q(dispatch_at__lte=now) | Q(pk__in=rounds.values("order_id")))
        .order_by("pk"),
        action,
        limit,
    )
