import json
from datetime import timedelta
from hashlib import sha256

from django.core import signing
from django.db import transaction
from django.db.models import Exists, F, OuterRef
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from hyzmat.access_control.admin_scope import (
    ADMIN_PAGE_PARAMETERS,
    access_revision,
    paginate_admin,
    require_scoped_action,
)
from hyzmat.access_control.authentication import require_recent_mfa
from hyzmat.access_control.authorization import has_permission, scoped_queryset
from hyzmat.access_control.models import Action
from hyzmat.access_control.views import CSRF, ERROR, AdminView
from hyzmat.audit.models import AuditEvent
from hyzmat.audit.services import record_admin_action
from hyzmat.core.errors import DomainError
from hyzmat.geo.http import versioned_response
from hyzmat.orders import commands
from hyzmat.orders.api_http import (
    ETAG,
    ORDER_MUTATION_HEADERS,
    command_args,
    run_command,
    validated,
)
from hyzmat.orders.models import OrderStatus

from . import admin_serializers as dto
from . import booking, calendar, resources
from .booking_models import AppointmentBooking, BookingStatus
from .models import (
    AppointmentBranch,
    AppointmentProvider,
    AppointmentService,
    AppointmentStaffResource,
    StaffServicePermission,
)
from .serializers import AppointmentCommandReceiptSerializer

TAG = ["admin-appointments"]
READ_ERRORS = {400: ERROR, 401: ERROR, 403: ERROR, 404: ERROR}
WRITE_ERRORS = {**READ_ERRORS, 409: ERROR, 412: ERROR, 428: ERROR}
ACTIONS = (
    ("CANCEL", Action.APPOINTMENTS_ADMIN_CANCEL),
    ("RESCHEDULE", Action.APPOINTMENTS_ADMIN_RESCHEDULE),
)
SLOT_CURSOR_SALT = "hyzmat.admin.appointment-slots.v1"


def scoped_bookings(user, action=Action.APPOINTMENTS_ADMIN_READ):
    return scoped_queryset(
        AppointmentBooking.objects.all(),
        user,
        action,
        region_field="order__city__region_id",
        category_field="order__category_id",
    )


def _scoped_services(user, filters):
    names = {
        "region_id": "branch__city__region_id",
        "category_id": "category_id",
        "provider_id": "branch__provider_id",
        "branch_id": "branch_id",
        "service_id": "pk",
    }
    return scoped_queryset(
        AppointmentService.objects.filter(
            **{names[key]: val for key, val in filters.items() if key in names}
        ),
        user,
        Action.APPOINTMENTS_ADMIN_READ,
        region_field="branch__city__region_id",
        category_field="category_id",
    )


def _scoped_branches(services):
    return AppointmentBranch.objects.filter(Exists(services.filter(branch_id=OuterRef("pk"))))


def _scoped_resources(services):
    permitted = StaffServicePermission.objects.filter(
        resource_id=OuterRef("pk"),
        service__in=services,
        resource__branch_id=F("service__branch_id"),
    )
    return AppointmentStaffResource.objects.filter(Exists(permitted))


def _scoped_providers(services):
    return AppointmentProvider.objects.filter(
        Exists(services.filter(branch__provider_id=OuterRef("pk")))
    )


def _read(request):
    require_scoped_action(request.user, Action.APPOINTMENTS_ADMIN_READ)


def _filters(request, serializer):
    data = serializer(data=request.query_params)
    data.is_valid(raise_exception=True)
    return data.validated_data


def _page(request, queryset, serializer, **kwargs):
    rows, cursor = paginate_admin(request, queryset, **kwargs)
    return Response(serializer({"results": rows, "next_cursor": cursor}).data)


class AdminAppointmentProviderListView(AdminView):
    @extend_schema(
        operation_id="adminListAppointmentProviders",
        tags=TAG,
        parameters=[dto.AdminAppointmentBaseFilterSerializer],
        responses={200: dto.AdminAppointmentProviderPageSerializer, **READ_ERRORS},
        description="Providers with at least one service in the operator's exact scope.",
    )
    def get(self, request):
        _read(request)
        services = _scoped_services(
            request.user, _filters(request, dto.AdminAppointmentBaseFilterSerializer)
        )
        return _page(
            request, _scoped_providers(services), dto.AdminAppointmentProviderPageSerializer
        )


class AdminAppointmentProviderDetailView(AdminView):
    @extend_schema(
        operation_id="adminGetAppointmentProvider",
        tags=TAG,
        parameters=[ETAG],
        responses={200: dto.AdminAppointmentProviderSerializer, **READ_ERRORS},
    )
    def get(self, request, provider_id):
        _read(request)
        provider = get_object_or_404(
            _scoped_providers(_scoped_services(request.user, {})), pk=provider_id
        )
        return versioned_response(
            dto.AdminAppointmentProviderSerializer(provider).data, provider.version
        )


class AdminAppointmentBranchListView(AdminView):
    @extend_schema(
        operation_id="adminListAppointmentBranches",
        tags=TAG,
        parameters=[dto.AdminAppointmentBranchFilterSerializer],
        responses={200: dto.AdminAppointmentBranchPageSerializer, **READ_ERRORS},
    )
    def get(self, request):
        _read(request)
        services = _scoped_services(
            request.user, _filters(request, dto.AdminAppointmentBranchFilterSerializer)
        )
        return _page(
            request,
            _scoped_branches(services).select_related("city"),
            dto.AdminAppointmentBranchPageSerializer,
        )


class AdminAppointmentServiceListView(AdminView):
    @extend_schema(
        operation_id="adminListAppointmentServices",
        tags=TAG,
        parameters=[dto.AdminAppointmentInventoryFilterSerializer],
        responses={200: dto.AdminAppointmentServicePageSerializer, **READ_ERRORS},
    )
    def get(self, request):
        _read(request)
        services = _scoped_services(
            request.user, _filters(request, dto.AdminAppointmentInventoryFilterSerializer)
        )
        return _page(
            request,
            services.select_related("branch__city"),
            dto.AdminAppointmentServicePageSerializer,
        )


class AdminAppointmentResourceListView(AdminView):
    @extend_schema(
        operation_id="adminListAppointmentResources",
        tags=TAG,
        parameters=[dto.AdminAppointmentInventoryFilterSerializer],
        responses={200: dto.AdminAppointmentResourcePageSerializer, **READ_ERRORS},
    )
    def get(self, request):
        _read(request)
        services = _scoped_services(
            request.user, _filters(request, dto.AdminAppointmentInventoryFilterSerializer)
        )
        return _page(
            request,
            _scoped_resources(services).select_related("branch__city"),
            dto.AdminAppointmentResourcePageSerializer,
        )


def _booking_rows(queryset):
    return queryset.select_related(
        "order__city", "service", "resource", "service__branch__provider"
    )


def _appointment_filtered(user, filters):
    names = {
        "region_id": "order__city__region_id",
        "category_id": "order__category_id",
        "branch_id": "service__branch_id",
        "service_id": "service_id",
        "resource_id": "resource_id",
        "status": "status",
        "starts_at": "ends_at__gt",
        "ends_at": "starts_at__lt",
    }
    return _booking_rows(scoped_bookings(user)).filter(
        **{names[key]: val for key, val in filters.items() if key in names}
    )


def _recent_admin_actions(booked):
    return AuditEvent.objects.filter(
        target_type="AppointmentBooking",
        target_id=booked.pk,
        action__in=[action for _, action in ACTIONS],
    ).order_by("-created_at", "-pk")[:20]


def _before_start(booked, now):
    return now < booked.starts_at


def _available_actions(user, booked):
    if (
        any(booking._roles(booked, user))
        or booked.status != BookingStatus.CONFIRMED
        or not _before_start(booked, timezone.now())
    ):
        return []
    return [
        code
        for code, action in ACTIONS
        if has_permission(
            user,
            action,
            region_id=booked.order.city.region_id,
            category_id=booked.order.category_id,
        )
    ]


class AdminAppointmentListView(AdminView):
    @extend_schema(
        operation_id="adminListAppointments",
        tags=TAG,
        parameters=[dto.AdminAppointmentBookingFilterSerializer],
        responses={200: dto.AdminAppointmentBookingPageSerializer, **READ_ERRORS},
    )
    def get(self, request):
        _read(request)
        rows = _appointment_filtered(
            request.user, _filters(request, dto.AdminAppointmentBookingFilterSerializer)
        )
        return _page(
            request, rows, dto.AdminAppointmentBookingPageSerializer, ordering=("starts_at", "id")
        )


class AdminAppointmentDetailView(AdminView):
    @extend_schema(
        operation_id="adminGetAppointment",
        tags=TAG,
        parameters=[ETAG],
        responses={200: dto.AdminAppointmentDetailSerializer, **READ_ERRORS},
    )
    def get(self, request, booking_id):
        _read(request)
        booked = get_object_or_404(_booking_rows(scoped_bookings(request.user)), pk=booking_id)
        booked.available_actions = _available_actions(request.user, booked)
        booked.admin_history = _recent_admin_actions(booked)
        booked.recent_revisions = booked.revisions.order_by("-version", "-id")[:20]
        return versioned_response(
            dto.AdminAppointmentDetailSerializer(booked).data, booked.order.status_version
        )


class AdminAppointmentRevisionListView(AdminView):
    @extend_schema(
        operation_id="adminListAppointmentRevisions",
        tags=TAG,
        parameters=ADMIN_PAGE_PARAMETERS,
        responses={200: dto.AdminAppointmentRevisionPageSerializer, **READ_ERRORS},
    )
    def get(self, request, booking_id):
        _read(request)
        booked = get_object_or_404(scoped_bookings(request.user), pk=booking_id)
        return _page(
            request,
            booked.revisions.all(),
            dto.AdminAppointmentRevisionPageSerializer,
            ordering=("-version", "-id"),
        )


def _slot_context(request):
    filters = {key: value for key, value in request.query_params.lists() if key != "cursor"}
    claims = [str(request.user.pk), request.path, access_revision(request.user), filters]
    return sha256(json.dumps(claims, sort_keys=True).encode()).hexdigest()


def _slot_after(filters, context):
    cursor = filters.get("cursor")
    if not cursor:
        return filters["starts_at"]
    try:
        payload = signing.loads(cursor, salt=SLOT_CURSOR_SALT, max_age=3600)
        position = parse_datetime(payload["starts_at"])
        if payload["context"] != context or position is None or timezone.is_naive(position):
            raise ValueError
    except (signing.BadSignature, TypeError, ValueError, KeyError):
        raise DomainError("BAD_REQUEST", "Недействительный курсор списка.") from None
    return position + timedelta(microseconds=1)


def _calendar_available(request, filters, service):
    scope = _slot_context(request)
    start = _slot_after(filters, scope)
    limit = filters.get("limit", 40)
    slots = []
    if start < filters["ends_at"]:
        slots = calendar.available_slots(
            service,
            start=start,
            end=filters["ends_at"],
            staff_id=filters["resource_id"],
            limit=limit + 1,
        )
    cursor = None
    if len(slots) > limit:
        slots = slots[:limit]
        cursor = signing.dumps(
            {"context": scope, "starts_at": slots[-1].starts_at.isoformat()},
            salt=SLOT_CURSOR_SALT,
            compress=True,
        )
    rows = [
        {
            "starts_at": slot.starts_at,
            "ends_at": slot.ends_at,
            "state": "AVAILABLE",
            "resource_id": filters["resource_id"],
            "booking_id": None,
            "booking_status": None,
            "region_id": service.branch.city.region_id,
            "category_id": service.category_id,
        }
        for slot in slots
    ]
    return rows, cursor


def _calendar_bookings(request, filters):
    bookings = _appointment_filtered(request.user, filters)
    page, cursor = paginate_admin(request, bookings, ordering=("starts_at", "id"))
    return (
        [
            {
                "starts_at": booked.starts_at,
                "ends_at": booked.ends_at,
                "state": "BOOKING",
                "resource_id": booked.resource_id,
                "booking_id": booked.pk,
                "booking_status": booked.status,
                "region_id": booked.order.city.region_id,
                "category_id": booked.order.category_id,
            }
            for booked in page
        ],
        cursor,
    )


class AdminAppointmentCalendarView(AdminView):
    @extend_schema(
        operation_id="adminGetAppointmentCalendar",
        tags=TAG,
        parameters=[dto.AdminAppointmentCalendarFilterSerializer],
        responses={200: dto.AdminAppointmentCalendarPageSerializer, **READ_ERRORS},
        description=(
            "BOOKING returns actual bookings intersecting the window. "
            "AVAILABLE computes reservable slots for one service and resource. "
            "Separate cursors bind to state, filters and access."
        ),
    )
    def get(self, request):
        _read(request)
        filters = _filters(request, dto.AdminAppointmentCalendarFilterSerializer)
        services = _scoped_services(request.user, filters)
        get_object_or_404(_scoped_branches(services), pk=filters["branch_id"])
        if "resource_id" in filters:
            get_object_or_404(_scoped_resources(services), pk=filters["resource_id"])
        if filters["state"] == "AVAILABLE":
            service = get_object_or_404(
                resources.public_services().filter(pk__in=services.values("pk")),
                pk=filters["service_id"],
            )
            rows, cursor = _calendar_available(request, filters, service)
        else:
            rows, cursor = _calendar_bookings(request, filters)
        return Response(
            dto.AdminAppointmentCalendarPageSerializer(
                {"results": rows, "next_cursor": cursor}
            ).data
        )


def _mutation_scope(user, booking_id, action):
    require_scoped_action(user, action)
    if not scoped_bookings(user, action).filter(pk=booking_id).exists():
        raise NotFound()


@transaction.atomic
def _mutate(
    request, booking_id, action, reason, *, actor, expected_version, idempotency_key, **data
):
    _read(request)
    _mutation_scope(actor, booking_id, Action.APPOINTMENTS_ADMIN_READ)
    _mutation_scope(actor, booking_id, action)
    require_recent_mfa(request)
    if action == Action.APPOINTMENTS_ADMIN_RESCHEDULE:
        data["starts_at"], data["ends_at"] = booking._validate_interval(
            data["starts_at"], data["ends_at"]
        )

    def operation():
        booked = booking._lock_booking(booking_id, actor, visible=scoped_bookings)
        _mutation_scope(actor, booking_id, action)
        require_recent_mfa(request)
        if any(booking._roles(booked, actor)):
            raise DomainError(
                "FORBIDDEN_SCOPE",
                "Участник записи использует собственные команды.",
                status_code=403,
            )
        commands.expect_version(booked.order, expected_version)
        if booked.status != BookingStatus.CONFIRMED or not _before_start(booked, timezone.now()):
            raise commands.invalid_transition()
        if action == Action.APPOINTMENTS_ADMIN_RESCHEDULE:
            order = booking._move_booking(
                booked,
                actor,
                data["starts_at"],
                data["ends_at"],
                data.get("resource_id"),
                before_deadline=_before_start,
            )
            if any(booking._roles(booked, actor)):
                raise DomainError(
                    "FORBIDDEN_SCOPE", "Оператор не может назначить визит себе.", status_code=403
                )
        else:
            order = booking._terminal(
                booked,
                actor,
                timezone.now(),
                BookingStatus.CANCELLED,
                OrderStatus.CANCELLED,
                reason="Отмена административной службой.",
            )
        _mutation_scope(actor, booking_id, Action.APPOINTMENTS_ADMIN_READ)
        _mutation_scope(actor, booking_id, action)
        require_recent_mfa(request)
        record_admin_action(request, action, "AppointmentBooking", booked.pk, reason)
        return order

    result = commands.execute_command(
        actor=actor,
        command=action,
        idempotency_key=idempotency_key,
        payload={"booking_id": booking_id, "version": expected_version, "reason": reason, **data},
        operation=operation,
    )
    if result.replayed:
        _mutation_scope(actor, booking_id, Action.APPOINTMENTS_ADMIN_READ)
        _mutation_scope(actor, booking_id, action)
        require_recent_mfa(request)
    return result


class AdminAppointmentCommandView(AdminView):
    action = None
    input_serializer = None

    def post(self, request, booking_id):
        result = run_command(
            request,
            _mutate,
            request,
            booking_id,
            self.action,
            **validated(self.input_serializer, request),
            **command_args(request),
        )
        data = {
            "booking_id": booking_id,
            "order_id": result.order_id,
            "version": result.status_version,
            "replayed": result.replayed,
        }
        return versioned_response(
            AppointmentCommandReceiptSerializer(data).data, result.status_version
        )


class AdminAppointmentCancelView(AdminAppointmentCommandView):
    action = Action.APPOINTMENTS_ADMIN_CANCEL
    input_serializer = dto.AdminAppointmentReasonSerializer

    @extend_schema(
        operation_id="adminCancelAppointment",
        tags=TAG,
        parameters=[CSRF, *ORDER_MUTATION_HEADERS],
        request=dto.AdminAppointmentReasonSerializer,
        responses={200: AppointmentCommandReceiptSerializer, **WRITE_ERRORS},
        description="Cancel a future confirmed visit with fresh MFA and an audited reason.",
    )
    def post(self, request, booking_id):
        return super().post(request, booking_id)


class AdminAppointmentRescheduleView(AdminAppointmentCommandView):
    action = Action.APPOINTMENTS_ADMIN_RESCHEDULE
    input_serializer = dto.AdminAppointmentRescheduleSerializer

    @extend_schema(
        operation_id="adminRescheduleAppointment",
        tags=TAG,
        parameters=[CSRF, *ORDER_MUTATION_HEADERS],
        request=dto.AdminAppointmentRescheduleSerializer,
        responses={200: AppointmentCommandReceiptSerializer, **WRITE_ERRORS},
        description=(
            "Move a future confirmed visit under the original price, duration and buffer. "
            "Requires fresh MFA."
        ),
    )
    def post(self, request, booking_id):
        return super().post(request, booking_id)
