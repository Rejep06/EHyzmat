from copy import copy
from datetime import UTC, datetime, timedelta

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.backends.postgresql.psycopg_any import DateTimeTZRange
from django.db.models import OuterRef, Q
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.access_control.authorization import is_restricted, restricted_user_exists
from hyzmat.billing.entitlements import require_standard
from hyzmat.catalog.models import AssignmentMode, PricingModel, Workflow
from hyzmat.communications.services import create_order_conversation
from hyzmat.core.errors import DomainError
from hyzmat.orders import commands, matching
from hyzmat.orders.events import record_event
from hyzmat.orders.models import (
    CapacityReservation,
    Order,
    OrderAssignment,
    OrderStatus,
    SearchRound,
)

from . import calendar, resources
from .booking_models import AppointmentBooking, BookingRevision, BookingStatus, ResourceReservation
from .models import AppointmentService

REMINDER_LEAD = timedelta(hours=24)
BOOKING_REASON_MAX_LENGTH = 500
APPOINTMENT_TRANSITIONS = {
    "check-in": (BookingStatus.CONFIRMED, BookingStatus.CHECKED_IN, OrderStatus.ARRIVED),
    "start": (BookingStatus.CHECKED_IN, BookingStatus.IN_SERVICE, OrderStatus.IN_PROGRESS),
    "complete": (BookingStatus.IN_SERVICE, BookingStatus.COMPLETED, OrderStatus.COMPLETED),
    "no-show": (BookingStatus.CONFIRMED, BookingStatus.NO_SHOW, OrderStatus.CANCELLED),
}
EXECUTING_STATES = (BookingStatus.CHECKED_IN, BookingStatus.IN_SERVICE)
CAPACITY_CONSTRAINTS = {
    "appointments_no_resource_overlap",
    "appointments_one_executing_resource",
    "orders_no_overlapping_capacity",
    "orders_one_executing_per_person",
}


def _participant_filter(actor):
    return (
        Q(order__client=actor)
        | Q(service__branch__provider__owner=actor)
        | Q(resource__executor=actor)
    )


def visible_bookings(actor):
    if not actor or not actor.is_authenticated or not actor.is_active:
        return AppointmentBooking.objects.none()
    return AppointmentBooking.objects.filter(
        _participant_filter(actor),
        ~restricted_user_exists(
            "appointments.read",
            user_id=actor.pk,
            region_id=OuterRef("order__city__region_id"),
            category_id=OuterRef("order__category_id"),
        ),
    )


def _can_access(actor, action, branch, category_id):
    return actor.is_active and not is_restricted(
        actor, action, region_id=branch.city.region_id, category_id=category_id
    )


def _require_access(actor, action, branch, category_id):
    if not _can_access(actor, action, branch, category_id):
        raise DomainError("FORBIDDEN_SCOPE", "Действие ограничено.", status_code=403)


def _validate_interval(starts_at, ends_at):
    if (
        not isinstance(starts_at, datetime)
        or not isinstance(ends_at, datetime)
        or timezone.is_naive(starts_at)
        or timezone.is_naive(ends_at)
    ):
        raise DomainError("BAD_REQUEST", "Укажите время начала и окончания с часовым поясом.")
    try:
        start, end = starts_at.astimezone(UTC), ends_at.astimezone(UTC)
    except (OverflowError, ValueError) as exc:
        raise DomainError("BAD_REQUEST", "Недопустимый интервал времени.") from exc
    if start >= end:
        raise DomainError("BAD_REQUEST", "Время окончания должно быть позже начала.")
    return start, end


def _reason(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= BOOKING_REASON_MAX_LENGTH:
        raise DomainError("BAD_REQUEST", "Укажите причину длиной до 500 символов.")
    return value.strip()


def _lock_people(executor_ids):
    people = set(executor_ids) - {None}
    if people:
        list(
            get_user_model()
            .objects.filter(pk__in=people)
            .order_by("pk")
            .select_for_update(no_key=True)
            .values_list("pk", flat=True)
        )
    return people


def _choose_resource(service, actor, starts_at, ends_at, staff_id, *, previous=None):
    eligible = resources.eligible_resources(
        service,
        now=timezone.now(),
        retained_resource_id=previous.resource_id if previous is not None else None,
    )
    if staff_id is not None:
        eligible = eligible.filter(pk=staff_id)
    user_ids = list(eligible.values_list("executor_id", flat=True))
    if previous is not None:
        user_ids.append(previous.resource.executor_id)
    else:
        user_ids.append(service.branch.provider.owner_id)
    locked_ids = _lock_people(user_ids)
    if previous is None:
        require_standard(service.branch.provider.owner, now=timezone.now())
    candidates = calendar.available_staff(
        service,
        starts_at=starts_at,
        ends_at=ends_at,
        staff_id=staff_id,
        now=timezone.now(),
        exclude_booking_id=previous.pk if previous is not None else None,
        actor=actor,
    )
    for candidate in candidates:
        if candidate.executor_id is None or candidate.executor_id in locked_ids:
            return candidate
    raise _slot_unavailable(service, starts_at, actor=actor, previous=previous)


def _slot_unavailable(service, starts_at, *, actor, previous=None):
    now = timezone.now()
    horizon = now + timedelta(days=service.branch.horizon_days)
    start = max(now, min(starts_at, horizon))
    end = min(start + timedelta(days=7), horizon)
    alternatives = []
    if start < end:
        slots = calendar.available_slots(
            service,
            start=start,
            end=end,
            now=now,
            exclude_booking_id=previous.pk if previous is not None else None,
            limit=5,
            actor=actor,
        )
        alternatives = [
            {
                "starts_at": slot.starts_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
                "ends_at": slot.ends_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
                "staff_ids": [str(staff_id) for staff_id in slot.staff_ids],
            }
            for slot in slots
        ]
    return DomainError(
        "SLOT_UNAVAILABLE",
        "Выбранный интервал недоступен.",
        status_code=409,
        fields={"alternatives": alternatives},
    )


def _is_capacity_error(exc):
    return (
        getattr(getattr(exc.__cause__, "diag", None), "constraint_name", None)
        in CAPACITY_CONSTRAINTS
    )


def _snapshot(service, resource):
    branch = service.branch
    provider = branch.provider
    return {
        "service_id": str(service.pk),
        "service_name": service.name,
        "service_version": service.version,
        "branch_id": str(branch.pk),
        "branch_name": branch.name,
        "branch_address": branch.address,
        "timezone": branch.timezone,
        "provider_id": str(provider.pk),
        "provider_name": provider.display_name,
        "resource_id": str(resource.pk),
        "resource_name": resource.display_name,
        "duration_minutes": service.duration_minutes,
        "buffer_minutes": service.buffer_minutes,
        "amount_minor": service.amount_minor,
        "currency": service.currency,
        "payment_mode": "DIRECT_AT_PROVIDER",
        "cancel_notice_minutes": branch.cancel_notice_minutes,
    }


def _period(booking):
    return DateTimeTZRange(booking.starts_at, booking.reserved_until, bounds="[)")


def _create_revision(booking, snapshot):
    return BookingRevision.objects.create(
        booking=booking,
        version=booking.revision,
        resource=booking.resource,
        starts_at=booking.starts_at,
        ends_at=booking.ends_at,
        reserved_until=booking.reserved_until,
        snapshot=snapshot,
    )


def _assignment(booking):
    return booking.order.assignments.filter(released_at__isnull=True).first()


def _reserve_person(booking, now, previous_assignment=None):
    order = booking.order
    executor_id = booking.resource.executor_id
    if previous_assignment is not None:
        if previous_assignment.executor_id == executor_id:
            CapacityReservation.objects.filter(assignment=previous_assignment).update(
                period=_period(booking)
            )
            return
        matching.release_capacity(previous_assignment, now, release_assignment=True)
    if executor_id is None:
        return
    order.search_round += 1
    round_ = SearchRound.objects.create(
        order=order,
        number=order.search_round,
        assignment_mode=AssignmentMode.DIRECT,
        agreement_version=booking.revision,
        started_at=now,
        expires_at=now,
        closed_at=now,
    )
    assignment = OrderAssignment.objects.create(
        order=order, search_round=round_, executor_id=executor_id, assigned_at=now
    )
    CapacityReservation.objects.create(
        assignment=assignment, executor_id=executor_id, period=_period(booking)
    )
    create_order_conversation(assignment)


def _event(booking, topic, *, actor=None, previous_executor=None):
    recipients = (
        booking.order.client_id,
        booking.service.branch.provider.owner_id,
        booking.resource.executor_id,
        previous_executor,
    )
    record_event(
        booking.order,
        topic,
        actor=actor,
        entity_id=booking.pk if topic.startswith("appointment.") else None,
        entity_version=booking.version,
        recipients=[recipient for recipient in recipients if recipient is not None],
    )


def _read_service(service_id):
    service = resources.public_services(require_entitlement=False).filter(pk=service_id).first()
    if service is None:
        raise NotFound()
    return service


def book(*, actor, idempotency_key, service_id, service_version, starts_at, ends_at, staff_id=None):
    starts_at, ends_at = _validate_interval(starts_at, ends_at)

    def operation():
        branch_id = (
            AppointmentService.objects.filter(pk=service_id)
            .values_list("branch_id", flat=True)
            .first()
        )
        if branch_id is None:
            raise NotFound()
        branch = resources.lock_branch(branch_id)
        service = _read_service(service_id)
        service.branch = branch
        _require_access(actor, "orders.create", branch, service.category_id)
        if branch.provider.owner_id == actor.pk:
            raise DomainError(
                "FORBIDDEN_SCOPE", "Запись к собственному поставщику недоступна.", status_code=403
            )
        if service.version != service_version:
            raise DomainError(
                "STALE_VERSION",
                "Условия услуги изменились.",
                status_code=412,
                fields={"service_version": service.version},
            )
        resource = _choose_resource(service, actor, starts_at, ends_at, staff_id)
        now = timezone.now()
        try:
            with transaction.atomic():
                order = Order.objects.create(
                    client=actor,
                    category=service.category,
                    category_config=service.category.current_config,
                    city=branch.city,
                    workflow=Workflow.APPOINTMENT,
                    assignment_mode=AssignmentMode.DIRECT,
                    pricing_model=PricingModel.FIXED,
                    status=OrderStatus.ASSIGNED,
                    scheduled_at=starts_at,
                    scheduled_until=ends_at,
                    active_agreement_version=1,
                )
                booking = AppointmentBooking.objects.create(
                    order=order,
                    service=service,
                    resource=resource,
                    starts_at=starts_at,
                    ends_at=ends_at,
                    reserved_until=ends_at + timedelta(minutes=service.buffer_minutes),
                )
                _create_revision(booking, _snapshot(service, resource))
                ResourceReservation.objects.create(
                    booking=booking, resource=resource, period=_period(booking)
                )
                _reserve_person(booking, now)
                if order.search_round:
                    order.save(update_fields=["search_round"])
        except IntegrityError as exc:
            if _is_capacity_error(exc):
                raise _slot_unavailable(service, starts_at, actor=actor) from exc
            raise
        _event(booking, "appointment.booked", actor=actor)
        return order

    return commands.execute_command(
        actor=actor,
        command="appointments.book",
        idempotency_key=idempotency_key,
        payload={
            "service_id": service_id,
            "service_version": service_version,
            "starts_at": starts_at,
            "ends_at": ends_at,
            "staff_id": staff_id,
        },
        operation=operation,
    )


def _lock_booking(booking_id, actor, *, visible=visible_bookings):
    scope = (
        visible(actor).filter(pk=booking_id).values_list("order_id", "service__branch_id").first()
    )
    if scope is None:
        raise NotFound()
    order_id, branch_id = scope
    order = commands.lock_order(order_id)
    branch = resources.lock_branch(branch_id)
    booking = (
        visible(actor)
        .filter(pk=booking_id)
        .select_related("resource", "service")
        .select_for_update(of=("self",))
        .first()
    )
    if booking is None:
        raise NotFound()
    booking.order = order
    booking.service.branch = branch
    return booking


def _booking_command(
    booking_id, actor, expected_version, idempotency_key, name, operation, **payload
):
    def locked_operation():
        booking = _lock_booking(booking_id, actor)
        commands.expect_version(booking.order, expected_version)
        return operation(booking)

    return commands.execute_command(
        actor=actor,
        command=f"appointments.{name}",
        idempotency_key=idempotency_key,
        payload={"booking_id": booking_id, "expected_version": expected_version, **payload},
        operation=locked_operation,
    )


def _roles(booking, actor):
    return (
        actor.pk == booking.order.client_id,
        actor.pk == booking.service.branch.provider.owner_id,
        actor.pk == booking.resource.executor_id,
    )


def _before_change_deadline(booking, now, *, customer, owner):
    if owner:
        return now < booking.starts_at
    if customer:
        notice = timedelta(minutes=booking.current_revision.snapshot["cancel_notice_minutes"])
        return now < booking.starts_at and now <= booking.starts_at - notice
    return False


def _require_change_role(booking, actor, action):
    customer, owner, _ = _roles(booking, actor)
    if not (customer or owner):
        raise DomainError(
            "FORBIDDEN_SCOPE", "Изменение доступно клиенту или поставщику.", status_code=403
        )
    _require_access(
        actor, f"appointments.{action}", booking.service.branch, booking.order.category_id
    )
    return customer, owner


def _advance_version(booking, *, booking_fields=(), order_fields=()):
    booking.version += 1
    booking.save(update_fields=[*booking_fields, "version", "updated_at"])
    commands.bump_order(booking.order, fields=order_fields)
    return booking.order


def _move_booking(booking, actor, starts_at, ends_at, staff_id, *, before_deadline):
    if booking.status != BookingStatus.CONFIRMED or not before_deadline(booking, timezone.now()):
        raise commands.invalid_transition()
    prior = booking.current_revision
    service = copy(_read_service(booking.service_id))
    service.branch = booking.service.branch
    service.duration_minutes = prior.snapshot["duration_minutes"]
    service.buffer_minutes = prior.snapshot["buffer_minutes"]
    resource = _choose_resource(
        service, booking.order.client, starts_at, ends_at, staff_id, previous=booking
    )
    now = timezone.now()
    if not before_deadline(booking, now):
        raise commands.invalid_transition()
    if (booking.starts_at, booking.ends_at, booking.resource_id) == (
        starts_at,
        ends_at,
        resource.pk,
    ):
        raise DomainError("BAD_REQUEST", "Укажите новое время или другого специалиста.")
    previous_assignment = _assignment(booking)
    previous_executor_id = booking.resource.executor_id
    try:
        with transaction.atomic():
            reservation = booking.reservation
            booking.starts_at = starts_at
            booking.ends_at = ends_at
            booking.reserved_until = ends_at + timedelta(minutes=service.buffer_minutes)
            booking.resource = resource
            booking.revision += 1
            booking.reminder_sent_at = None
            reservation.resource = resource
            reservation.period = _period(booking)
            reservation.save(update_fields=["resource", "period"])
            prior.superseded_at = now
            prior.save(update_fields=["superseded_at"])
            _create_revision(
                booking,
                {
                    **prior.snapshot,
                    "resource_id": str(resource.pk),
                    "resource_name": resource.display_name,
                },
            )
            _reserve_person(booking, now, previous_assignment)
            order = booking.order
            order.scheduled_at, order.scheduled_until = starts_at, ends_at
            order.active_agreement_version = booking.revision
            _advance_version(
                booking,
                booking_fields=(
                    "starts_at",
                    "ends_at",
                    "reserved_until",
                    "resource",
                    "revision",
                    "reminder_sent_at",
                ),
                order_fields=(
                    "scheduled_at",
                    "scheduled_until",
                    "search_round",
                    "active_agreement_version",
                ),
            )
    except IntegrityError as exc:
        if _is_capacity_error(exc):
            raise _slot_unavailable(
                service, starts_at, actor=booking.order.client, previous=booking
            ) from exc
        raise
    _event(booking, "appointment.rescheduled", actor=actor, previous_executor=previous_executor_id)
    return order


def reschedule(
    *, booking_id, actor, expected_version, idempotency_key, starts_at, ends_at, staff_id=None
):
    starts_at, ends_at = _validate_interval(starts_at, ends_at)

    def operation(booking):
        customer, owner = _require_change_role(booking, actor, "reschedule")

        def before_deadline(current, now):
            return _before_change_deadline(current, now, customer=customer, owner=owner)

        return _move_booking(
            booking, actor, starts_at, ends_at, staff_id, before_deadline=before_deadline
        )

    return _booking_command(
        booking_id,
        actor,
        expected_version,
        idempotency_key,
        "reschedule",
        operation,
        starts_at=starts_at,
        ends_at=ends_at,
        staff_id=staff_id,
    )


def _release(booking, now, *, keep_buffer):
    assignment = _assignment(booking)
    if not keep_buffer or booking.reserved_until <= now:
        ResourceReservation.objects.filter(booking=booking).update(released_at=now)
        if assignment is not None:
            matching.release_capacity(assignment, now, release_assignment=True)
    elif assignment is not None:
        matching.lock_executor(assignment.executor_id)
        # A finished visit releases actual work while retaining its planned buffer.
        assignment.is_executing = False
        assignment.released_at = now
        assignment.save(update_fields=["is_executing", "released_at"])


def _terminal(booking, actor, now, status, order_status, *, reason=""):
    _release(booking, now, keep_buffer=status == BookingStatus.COMPLETED)
    booking.status, booking.reason = status, reason
    booking.order.status = order_status
    order = _advance_version(booking, booking_fields=("status", "reason"), order_fields=("status",))
    _event(
        booking,
        "order.updated" if status == BookingStatus.COMPLETED else "appointment.cancelled",
        actor=actor,
    )
    return order


def cancel(*, booking_id, actor, expected_version, idempotency_key, reason):
    reason = _reason(reason)

    def operation(booking):
        customer, owner = _require_change_role(booking, actor, "cancel")
        now = timezone.now()
        can_cancel = booking.status == BookingStatus.CONFIRMED and _before_change_deadline(
            booking, now, customer=customer, owner=owner
        )
        if not can_cancel and not (owner and booking.status == BookingStatus.CHECKED_IN):
            raise commands.invalid_transition()
        return _terminal(
            booking, actor, now, BookingStatus.CANCELLED, OrderStatus.CANCELLED, reason=reason
        )

    return _booking_command(
        booking_id, actor, expected_version, idempotency_key, "cancel", operation, reason=reason
    )


def _check_in(booking, now):
    if not booking.starts_at <= now < booking.ends_at:
        raise commands.invalid_transition()
    if (
        AppointmentBooking.objects.filter(resource=booking.resource, status__in=EXECUTING_STATES)
        .exclude(pk=booking.pk)
        .exists()
    ):
        raise DomainError(
            "CALENDAR_CONFLICT", "Специалист ещё занят предыдущим визитом.", status_code=409
        )
    assignment = _assignment(booking)
    if assignment is not None:
        try:
            matching.activate_capacity(assignment, now)
        except DomainError as exc:
            if exc.error_code == "EXECUTOR_BUSY":
                raise DomainError(
                    "CALENDAR_CONFLICT",
                    "У специалиста есть другое активное назначение.",
                    status_code=409,
                ) from exc
            raise


def _transition(booking_id, actor, expected_version, idempotency_key, action, *, reason=""):
    initial, status, order_status = APPOINTMENT_TRANSITIONS[action]

    def operation(booking):
        _, owner, executor = _roles(booking, actor)
        if not (owner or executor):
            raise DomainError(
                "FORBIDDEN_SCOPE",
                "Действие доступно поставщику или назначенному мастеру.",
                status_code=403,
            )
        _require_access(
            actor, f"appointments.{action}", booking.service.branch, booking.order.category_id
        )
        if booking.status != initial:
            raise commands.invalid_transition()
        now = timezone.now()
        if action == "no-show" and now < booking.ends_at:
            raise commands.invalid_transition()
        if action in {"complete", "no-show"}:
            return _terminal(booking, actor, now, status, order_status, reason=reason)
        try:
            with transaction.atomic():
                if action == "check-in":
                    _check_in(booking, now)
                booking.status = status
                booking.order.status = order_status
                order = _advance_version(
                    booking, booking_fields=("status",), order_fields=("status",)
                )
        except IntegrityError as exc:
            if _is_capacity_error(exc):
                raise DomainError(
                    "CALENDAR_CONFLICT",
                    "У специалиста есть другое активное назначение.",
                    status_code=409,
                ) from exc
            raise
        _event(booking, "order.updated", actor=actor)
        return order

    return _booking_command(
        booking_id, actor, expected_version, idempotency_key, action, operation, reason=reason
    )


def check_in(*, booking_id, actor, expected_version, idempotency_key):
    return _transition(booking_id, actor, expected_version, idempotency_key, "check-in")


def start(*, booking_id, actor, expected_version, idempotency_key):
    return _transition(booking_id, actor, expected_version, idempotency_key, "start")


def complete(*, booking_id, actor, expected_version, idempotency_key):
    return _transition(booking_id, actor, expected_version, idempotency_key, "complete")


def no_show(*, booking_id, actor, expected_version, idempotency_key, reason):
    return _transition(
        booking_id, actor, expected_version, idempotency_key, "no-show", reason=_reason(reason)
    )


def available_actions(booking, actor, *, now=None):
    now = now or timezone.now()
    customer, owner, executor = _roles(booking, actor)
    actions = []
    if booking.status == BookingStatus.CONFIRMED:
        if _before_change_deadline(booking, now, customer=customer, owner=owner):
            actions.extend(("reschedule", "cancel"))
        if owner or executor:
            if booking.starts_at <= now < booking.ends_at:
                actions.append("check-in")
            elif now >= booking.ends_at:
                actions.append("no-show")
    elif booking.status == BookingStatus.CHECKED_IN:
        if owner:
            actions.append("cancel")
        if owner or executor:
            actions.append("start")
    elif booking.status == BookingStatus.IN_SERVICE and (owner or executor):
        actions.append("complete")
    return [
        action
        for action in actions
        if _can_access(
            actor, f"appointments.{action}", booking.service.branch, booking.order.category_id
        )
    ]


@transaction.atomic
def emit_due_reminders(*, limit=100):
    now = timezone.now()
    orders = list(
        Order.objects.filter(
            workflow=Workflow.APPOINTMENT,
            appointment__status=BookingStatus.CONFIRMED,
            appointment__reminder_sent_at__isnull=True,
            appointment__starts_at__gt=now,
            appointment__starts_at__lte=now + REMINDER_LEAD,
        )
        .order_by("appointment__starts_at", "pk")
        .select_for_update(of=("self",), skip_locked=True)[:limit]
    )
    sent = 0
    for order in orders:
        booking = (
            AppointmentBooking.objects.filter(
                order=order,
                status=BookingStatus.CONFIRMED,
                reminder_sent_at__isnull=True,
                starts_at__gt=now,
                starts_at__lte=now + REMINDER_LEAD,
            )
            .select_related("resource", "service__branch__provider")
            .first()
        )
        if booking is None:
            continue
        booking.reminder_sent_at = now
        booking.save(update_fields=["reminder_sent_at"])
        _event(booking, "appointment.reminder")
        sent += 1
    return sent
