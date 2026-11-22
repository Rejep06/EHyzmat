from django.db.models import OuterRef, Q, Subquery
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.core.views import ErrorEnvelopeSerializer
from hyzmat.geo.http import (
    IDEMPOTENCY_KEY,
    PAGE_PARAMS,
    collection_response,
    command_key,
    versioned_response,
)
from hyzmat.orders.api_http import command_args, order_page, run_command, validated
from hyzmat.orders.serializers import AnyOrderVariant, OrderInputSerializer
from hyzmat.orders.views import COMMAND_ERRORS, CREATE_ERRORS, READ_ERRORS

from . import booking, calendar, resources
from . import serializers as dto
from .booking_models import AppointmentBooking, BookingRevision
from .models import AppointmentProvider

ETAG = OpenApiParameter(
    "ETag",
    str,
    OpenApiParameter.HEADER,
    response=[200, 201],
    required=True,
    description="Quoted booking version.",
)
LOCATION = OpenApiParameter(
    "Location",
    str,
    OpenApiParameter.HEADER,
    response=[201],
    required=True,
    description="URI of the new booking.",
)
APPOINTMENT_IF_MATCH = OpenApiParameter(
    "If-Match",
    str,
    OpenApiParameter.HEADER,
    required=True,
    description='Quoted booking version from ETag, e.g. "1".',
)
APPOINTMENT_MUTATION_HEADERS = [IDEMPOTENCY_KEY, APPOINTMENT_IF_MATCH, ETAG]
PUBLIC_ERRORS = {400: ErrorEnvelopeSerializer, 404: ErrorEnvelopeSerializer}
SLOT_CONFLICT = AnyOrderVariant(
    "AppointmentSlotConflict",
    [dto.AppointmentUnavailableErrorSerializer, ErrorEnvelopeSerializer],
)


def _query(serializer, request):
    query = serializer(data=request.query_params)
    query.is_valid(raise_exception=True)
    return query.validated_data


def _public_services(filters):
    fields = {
        "city_id": "branch__city_id",
        "provider_id": "branch__provider_id",
        "branch_id": "branch_id",
        "category_id": "category_id",
    }
    return resources.public_services().filter(
        **{fields[key]: value for key, value in filters.items()}
    )


def _visible_bookings(actor):
    terms = BookingRevision.objects.filter(booking_id=OuterRef("pk"), version=OuterRef("revision"))
    return (
        booking.visible_bookings(actor)
        .select_related("service__branch__provider", "service__branch__city", "resource", "order")
        .annotate(api_terms=Subquery(terms.values("snapshot")[:1]))
    )


def _receipt(result, *, status=200):
    booking_id = AppointmentBooking.objects.values_list("id", flat=True).get(
        order_id=result.order_id
    )
    data = dto.AppointmentCommandReceiptSerializer(
        {
            "booking_id": booking_id,
            "order_id": result.order_id,
            "version": result.status_version,
            "replayed": result.replayed,
        }
    ).data
    response = versioned_response(data, result.status_version, status=status)
    if status == 201:
        response["Location"] = f"/api/v1/appointments/{booking_id}"
    return response


class PublicAppointmentView(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()


class AppointmentProviderCollectionView(PublicAppointmentView):
    @extend_schema(
        operation_id="listAppointmentProviders",
        tags=["appointment-catalog"],
        parameters=[*PAGE_PARAMS, dto.AppointmentCatalogFilterSerializer],
        responses={200: dto.AppointmentProviderPageSerializer, **PUBLIC_ERRORS},
        description="Providers with eligible public services in the selected city or category.",
    )
    def get(self, request):
        filters = _query(dto.AppointmentCatalogFilterSerializer, request)
        provider_ids = _public_services(filters).order_by().values("branch__provider_id")
        queryset = AppointmentProvider.objects.filter(pk__in=provider_ids)
        return collection_response(request, queryset, dto.AppointmentProviderCardSerializer)


class AppointmentServiceCollectionView(PublicAppointmentView):
    @extend_schema(
        operation_id="listAppointmentServices",
        tags=["appointment-catalog"],
        parameters=[*PAGE_PARAMS, dto.AppointmentServiceFilterSerializer],
        responses={200: dto.AppointmentServicePageSerializer, **PUBLIC_ERRORS},
        description="Published provider services, branch addresses and rules for booking.",
    )
    def get(self, request):
        filters = _query(dto.AppointmentServiceFilterSerializer, request)
        queryset = _public_services(filters).select_related("branch")
        return collection_response(request, queryset, dto.AppointmentServiceCardSerializer)


class AppointmentStaffCollectionView(PublicAppointmentView):
    @extend_schema(
        operation_id="listAppointmentStaff",
        tags=["appointment-catalog"],
        parameters=[*PAGE_PARAMS, dto.AppointmentStaffFilterSerializer],
        responses={200: dto.AppointmentStaffPageSerializer, **PUBLIC_ERRORS},
        description="Public resource cards for staff permitted to perform the selected service.",
    )
    def get(self, request):
        filters = _query(dto.AppointmentStaffFilterSerializer, request)
        service = get_object_or_404(resources.public_services(), pk=filters["service_id"])
        queryset = resources.eligible_resources(service)
        return collection_response(request, queryset, dto.AppointmentStaffCardSerializer)


class AppointmentAvailabilityView(APIView):
    permission_classes = (AllowAny,)

    @extend_schema(
        operation_id="listAppointmentAvailability",
        tags=["appointment-catalog"],
        parameters=[dto.AppointmentAvailabilityFilterSerializer],
        responses={
            200: dto.AppointmentAvailabilitySerializer,
            **PUBLIC_ERRORS,
            401: ErrorEnvelopeSerializer,
        },
        description=(
            "Return the earliest available visit intervals in UTC and the branch time zone. "
            "The request covers up to 31 days. Each resource is rechecked inside the booking "
            "transaction. Public slots contain resource identifiers and omit the private calendar."
        ),
    )
    def get(self, request):
        filters = _query(dto.AppointmentAvailabilityFilterSerializer, request)
        service_id = filters.pop("service_id")
        branch_id = filters.pop("branch_id", None)
        queryset = resources.public_services().select_related("branch")
        if branch_id is not None:
            queryset = queryset.filter(branch_id=branch_id)
        service = get_object_or_404(queryset, pk=service_id)
        slots = calendar.available_slots(
            service,
            start=filters.pop("starts_at"),
            end=filters.pop("ends_at"),
            actor=request.user,
            **filters,
        )
        return Response(
            dto.AppointmentAvailabilitySerializer(
                {
                    "service_id": service.pk,
                    "branch_id": service.branch_id,
                    "time_zone": service.branch.timezone,
                    "results": slots,
                }
            ).data
        )


class AppointmentCollectionView(APIView):
    @extend_schema(
        operation_id="listMyAppointments",
        tags=["appointments"],
        parameters=[*PAGE_PARAMS, dto.AppointmentBookingFilterSerializer],
        responses={200: dto.AppointmentBookingPageSerializer, **READ_ERRORS},
        description="Upcoming appointments and history visible to the customer or provider side.",
    )
    def get(self, request):
        filters = _query(dto.AppointmentBookingFilterSerializer, request)
        queryset = _visible_bookings(request.user)
        period = filters.pop("period", None)
        branch_id = filters.pop("branch_id", None)
        if branch_id is not None:
            queryset = queryset.filter(service__branch_id=branch_id)
        upcoming = Q(starts_at__gte=timezone.now(), status=AppointmentBooking.Status.CONFIRMED)
        if period == "UPCOMING":
            queryset = queryset.filter(upcoming)
        elif period == "HISTORY":
            queryset = queryset.exclude(upcoming)
        return order_page(
            request,
            queryset.filter(**filters),
            sort_field="starts_at",
            serializer=dto.AppointmentBookingSerializer,
            reverse=period != "UPCOMING",
        )

    @extend_schema(
        operation_id="bookAppointmentSlot",
        tags=["appointments"],
        request=dto.AppointmentBookSlotSerializer,
        parameters=[IDEMPOTENCY_KEY, ETAG, LOCATION],
        responses={
            201: dto.AppointmentCommandReceiptSerializer,
            **CREATE_ERRORS,
            409: SLOT_CONFLICT,
            412: ErrorEnvelopeSerializer,
        },
        description=(
            "Confirm one staff resource and create the linked APPOINTMENT order. "
            "The receipt identifies the booking and its version. The Location URI serves the "
            "confirmed terms. A replay returns the original receipt and ETag."
        ),
    )
    def post(self, request):
        result = run_command(
            request,
            booking.book,
            actor=request.user,
            idempotency_key=str(command_key(request)),
            **validated(dto.AppointmentBookSlotSerializer, request),
        )
        return _receipt(result, status=201)


class AppointmentDetailView(APIView):
    @extend_schema(
        operation_id="getAppointment",
        tags=["appointments"],
        parameters=[ETAG],
        responses={200: dto.AppointmentBookingSerializer, **READ_ERRORS},
    )
    def get(self, request, booking_id):
        instance = get_object_or_404(_visible_bookings(request.user), pk=booking_id)
        return versioned_response(
            dto.AppointmentBookingSerializer(instance, context={"request": request}).data,
            instance.version,
        )


class AppointmentRevisionCollectionView(APIView):
    @extend_schema(
        operation_id="listAppointmentRevisions",
        tags=["appointments"],
        parameters=PAGE_PARAMS,
        responses={200: dto.AppointmentBookingRevisionPageSerializer, **READ_ERRORS},
        description="Terms and time of the current and superseded booking revisions.",
    )
    def get(self, request, booking_id):
        instance = get_object_or_404(booking.visible_bookings(request.user), pk=booking_id)
        return order_page(
            request,
            instance.revisions.all(),
            sort_field="version",
            serializer=dto.AppointmentBookingRevisionSerializer,
            reverse=True,
        )


def appointment_command(operation_id, request=None, *, description, slot_conflict=False):
    responses = {200: dto.AppointmentCommandReceiptSerializer, **COMMAND_ERRORS}
    if slot_conflict:
        responses[409] = SLOT_CONFLICT
    return extend_schema_view(
        post=extend_schema(
            operation_id=operation_id,
            tags=["appointments"],
            request=request,
            parameters=APPOINTMENT_MUTATION_HEADERS,
            responses=responses,
            description=description,
        )
    )


class AppointmentCommandView(APIView):
    action = ""
    input_serializer = OrderInputSerializer

    def post(self, request, booking_id):
        result = run_command(
            request,
            getattr(booking, self.action),
            booking_id=booking_id,
            **validated(self.input_serializer, request),
            **command_args(request),
        )
        return _receipt(result)


@appointment_command(
    "rescheduleAppointment",
    dto.AppointmentIntervalSerializer,
    description="Atomically replace the current reservation and retain the former revision.",
    slot_conflict=True,
)
class AppointmentRescheduleView(AppointmentCommandView):
    action = "reschedule"
    input_serializer = dto.AppointmentIntervalSerializer


@appointment_command(
    "cancelAppointment",
    dto.AppointmentReasonSerializer,
    description="Cancel the booking according to its agreed cancellation rules.",
)
class AppointmentCancelView(AppointmentCommandView):
    action = "cancel"
    input_serializer = dto.AppointmentReasonSerializer


@appointment_command("checkInAppointment", description="Record the customer's arrival.")
class AppointmentCheckInView(AppointmentCommandView):
    action = "check_in"


@appointment_command("startAppointment", description="Start the service after check-in.")
class AppointmentStartView(AppointmentCommandView):
    action = "start"


@appointment_command("completeAppointment", description="Complete the visit and release its hold.")
class AppointmentCompleteView(AppointmentCommandView):
    action = "complete"


@appointment_command(
    "markAppointmentNoShow",
    dto.AppointmentReasonSerializer,
    description="Record a no-show after the applicable waiting window.",
)
class AppointmentNoShowView(AppointmentCommandView):
    action = "no_show"
    input_serializer = dto.AppointmentReasonSerializer
