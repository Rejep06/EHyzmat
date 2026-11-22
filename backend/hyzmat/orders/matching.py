from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.backends.postgresql.psycopg_any import DateTimeTZRange
from django.db.models import Exists, OuterRef, Q

from hyzmat.access_control.authorization import is_restricted
from hyzmat.billing.entitlements import require_standard, standard_access_filter
from hyzmat.catalog.models import AssignmentMode, Workflow
from hyzmat.core.errors import DomainError
from hyzmat.executors.models import AvailabilitySession, ExecutorService
from hyzmat.executors.services import _eligible_services, has_verified_identity

from .models import CapacityReservation, Invitation, InvitationStatus, OrderAssignment, OrderStatus


def lock_executor(executor_id):
    return get_user_model().objects.select_for_update(no_key=True).get(pk=executor_id)


def reservation_period(order, now):
    if order.scheduled_at is None:
        minutes = (
            settings.HYZMAT_TAXI_RESERVATION_MINUTES
            if order.workflow == Workflow.TAXI
            else getattr(settings, "HYZMAT_ORDER_IMMEDIATE_MINUTES", 120)
        )
        end = now + timedelta(minutes=minutes)
        return DateTimeTZRange(now, end, bounds="[)")
    return DateTimeTZRange(order.scheduled_at, order.scheduled_until, bounds="[)")


def _candidate_services(order, now, *, require_entitlement=True):
    scopes = Q(service_area__isnull=True)
    if order.service_area_id:
        scopes |= Q(service_area_id=order.service_area_id)
    services = ExecutorService.objects.filter(
        scopes,
        category_id=order.category_id,
        city_id=order.city_id,
        is_active=True,
    ).exclude(profile__user_id=order.client_id)
    services = _eligible_services(services, now=now)
    if require_entitlement:
        services = services.filter(standard_access_filter("profile__user_id", now=now))
    if order.workflow == Workflow.TAXI:
        from hyzmat.taxi_tracking.services import fresh_taxi_services

        return fresh_taxi_services(services, order, now)
    services = services.filter(pricing_model=order.pricing_model)
    if order.assignment_mode == AssignmentMode.FIRST_AVAILABLE:
        services = services.filter(
            Exists(
                AvailabilitySession.objects.filter(
                    service_id=OuterRef("pk"), stopped_at__isnull=True, expires_at__gt=now
                )
            )
        )
    return services


def _available_capacity(services, order, now):
    period = reservation_period(order, now)
    overlapping = CapacityReservation.objects.filter(
        executor_id=OuterRef("profile__user_id"), released_at__isnull=True, period__overlap=period
    )
    services = services.filter(~Exists(overlapping))
    if order.scheduled_at is None or order.scheduled_at <= now:
        services = services.filter(
            ~Exists(
                OrderAssignment.objects.filter(
                    executor_id=OuterRef("profile__user_id"), is_executing=True
                )
            )
        )
    return services


def invite_wave(order, round_, now, *, executor_profile_id=None):
    from hyzmat.core.telemetry import matching_wave

    services = _candidate_services(order, now)
    if order.assignment_mode == AssignmentMode.DIRECT:
        services = services.filter(profile_id=executor_profile_id)
        candidate = (
            services.order_by("service_area_id", "pk").values_list("profile__user_id", "pk").first()
        )
        if candidate is None:
            matching_wave(
                workflow=order.workflow,
                assignment_mode=order.assignment_mode,
                invitations=0,
                rejection="target_unavailable",
            )
            raise DomainError(
                "CATEGORY_NOT_APPROVED", "Исполнитель недоступен для этой услуги.", status_code=403
            )
        if not _available_capacity(services, order, now).exists():
            matching_wave(
                workflow=order.workflow,
                assignment_mode=order.assignment_mode,
                invitations=0,
                rejection="target_busy",
            )
            raise busy_error()
        candidates = [candidate]
        invitation_expiry = round_.expires_at
    else:
        previously_invited = round_.invitations.values("executor_id")
        services = _available_capacity(services, order, now).exclude(
            profile__user_id__in=previously_invited
        )
        limit = getattr(settings, "HYZMAT_ORDER_WAVE_SIZE", 8)
        if order.workflow == Workflow.TAXI:
            from hyzmat.taxi_tracking.services import rank_taxi_services

            ranked = rank_taxi_services(services, order, now, limit=limit)
            owners = dict(services.filter(pk__in=ranked).values_list("pk", "profile__user_id"))
            candidates = [
                (owners[service_id], service_id) for service_id in ranked if service_id in owners
            ]
        else:
            candidates = [
                (user_id, None)
                for user_id in services.order_by("profile__user_id")
                .values_list("profile__user_id", flat=True)
                .distinct()[:limit]
            ]
        invitation_seconds = getattr(settings, "HYZMAT_ORDER_INVITATION_SECONDS", 180)
        if order.workflow == Workflow.TAXI:
            invitation_seconds = order.taxi.pricing_snapshot.get("rules", {}).get("invitation_seconds", invitation_seconds)
        invitation_expiry = min(
            now + timedelta(seconds=invitation_seconds),
            round_.expires_at,
        )
        round_.waves_sent += 1
        max_waves = getattr(settings, "HYZMAT_ORDER_MAX_WAVES", 3)
        if order.workflow == Workflow.TAXI and order.taxi.pricing_snapshot:
            # New drivers can become available throughout the paid-price search window.
            # Each driver is invited at most once per round; maximum window is 900 seconds.
            round_.next_wave_at = invitation_expiry if invitation_expiry < round_.expires_at else None
        else:
            round_.next_wave_at = invitation_expiry if round_.waves_sent < max_waves else None
        round_.save(update_fields=["waves_sent", "next_wave_at"])

    Invitation.objects.bulk_create(
        [
            Invitation(
                order=order,
                search_round=round_,
                executor_id=executor_id,
                executor_service_id=service_id if order.workflow == Workflow.TAXI else None,
                agreement_version=round_.agreement_version,
                created_at=now,
                expires_at=invitation_expiry,
            )
            for executor_id, service_id in candidates
        ]
    )
    matching_wave(
        workflow=order.workflow, assignment_mode=order.assignment_mode, invitations=len(candidates)
    )
    return [executor_id for executor_id, _ in candidates]


def busy_error():
    return DomainError(
        "EXECUTOR_BUSY", "У исполнителя есть несовместимое назначение.", status_code=409
    )


def already_assigned_error():
    return DomainError("ORDER_ALREADY_ASSIGNED", "Исполнитель уже назначен.", status_code=409)


def expired_invitation_error():
    return DomainError("OFFER_EXPIRED", "Приглашение больше не действует.", status_code=409)


def verify_candidate(order, executor, now, *, executor_service_id=None):
    scope = {"region_id": order.city.region_id, "category_id": order.category_id}
    if (
        not executor.is_active
        or not order.client.is_active
        or is_restricted(executor, "executor.orders.accept", **scope)
        or is_restricted(order.client, "orders.create", **scope)
    ):
        raise DomainError("FORBIDDEN_SCOPE", "Действие ограничено.", status_code=403)
    if not has_verified_identity(executor):
        raise DomainError(
            "VERIFICATION_REQUIRED", "Требуется проверка исполнителя.", status_code=403
        )
    candidates = _candidate_services(order, now, require_entitlement=False).filter(
        profile__user_id=executor.pk
    )
    if executor_service_id is not None:
        candidates = candidates.filter(pk=executor_service_id)
    if order.workflow == Workflow.TAXI:
        candidate = candidates.select_related("vehicle").order_by("service_area_id", "pk").first()
        if candidate is not None:
            require_standard(executor, now=now)
            return candidate
    elif candidates.exists():
        require_standard(executor, now=now)
        return None
    raise DomainError(
        "CATEGORY_NOT_APPROVED",
        "Допуск или доступность услуги не подтверждены.",
        status_code=403,
    )


def assign(order, round_, invitation, executor, now):
    if order.scheduled_until is not None and order.scheduled_until <= now:
        raise expired_invitation_error()
    executing = order.scheduled_at is None or order.scheduled_at <= now
    period = reservation_period(order, now)
    if CapacityReservation.objects.filter(
        executor=executor, period__overlap=period, released_at__isnull=True
    ).exists() or (
        executing and OrderAssignment.objects.filter(executor=executor, is_executing=True).exists()
    ):
        raise busy_error()
    try:
        with transaction.atomic():
            assignment = OrderAssignment.objects.create(
                order=order,
                search_round=round_,
                executor=executor,
                assigned_at=now,
                is_executing=executing,
            )
            CapacityReservation.objects.create(
                assignment=assignment, executor=executor, period=period
            )
    except IntegrityError as exc:
        name = getattr(getattr(exc.__cause__, "diag", None), "constraint_name", None)
        if name in {"orders_no_overlapping_capacity", "orders_one_executing_per_person"}:
            raise busy_error() from exc
        if name == "orders_one_active_assignment":
            raise already_assigned_error() from exc
        raise
    invitation.status = InvitationStatus.ACCEPTED
    invitation.responded_at = now
    invitation.save(update_fields=["status", "responded_at"])
    from hyzmat.core.telemetry import matching_result

    matching_result(
        workflow=order.workflow,
        assignment_mode=order.assignment_mode,
        outcome="assigned",
        started_at=round_.started_at,
        finished_at=now,
    )
    return assignment


def activate_capacity(assignment, now):
    order = assignment.order
    if (
        order.scheduled_until is not None
        and now >= order.scheduled_until
        and (not assignment.is_executing or order.status == OrderStatus.ASSIGNED)
    ):
        raise DomainError(
            "INVALID_TRANSITION",
            "Интервал запланированного выезда истёк.",
            status_code=409,
        )
    if assignment.is_executing:
        return
    lock_executor(assignment.executor_id)
    if order.scheduled_at is not None:
        lead = timedelta(minutes=getattr(settings, "HYZMAT_ORDER_EARLY_MINUTES", 15))
        if now < order.scheduled_at - lead:
            raise DomainError(
                "INVALID_TRANSITION",
                "Время начала запланированного выезда ещё не наступило.",
                status_code=409,
            )
    if OrderAssignment.objects.filter(
        executor_id=assignment.executor_id, is_executing=True
    ).exists():
        raise busy_error()
    reservation = assignment.reservation
    if now < reservation.period.lower:
        period = DateTimeTZRange(now, reservation.period.upper, bounds="[)")
        try:
            with transaction.atomic():
                reservation.period = period
                reservation.save(update_fields=["period"])
        except IntegrityError as exc:
            name = getattr(getattr(exc.__cause__, "diag", None), "constraint_name", None)
            if name == "orders_no_overlapping_capacity":
                raise busy_error() from exc
            raise
    assignment.is_executing = True
    assignment.save(update_fields=["is_executing"])


def release_capacity(assignment, now, *, release_assignment):
    lock_executor(assignment.executor_id)
    CapacityReservation.objects.filter(assignment=assignment, released_at__isnull=True).update(
        released_at=now
    )
    assignment.is_executing = False
    fields = ["is_executing"]
    if release_assignment:
        assignment.released_at = now
        fields.append("released_at")
    assignment.save(update_fields=fields)
