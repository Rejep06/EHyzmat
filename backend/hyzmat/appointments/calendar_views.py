from django.db import transaction
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.views import APIView

from hyzmat.core.views import ErrorEnvelopeSerializer
from hyzmat.geo.http import IF_MATCH, versioned_response
from hyzmat.orders.api_http import ETAG, order_version, validated
from hyzmat.orders.serializers import OrderInputSerializer

from .calendar import (
    MAX_DAILY_WINDOWS,
    MAX_EXCEPTIONS,
    MAX_WEEKLY_WINDOWS,
    replace_staff_schedule,
    staff_schedule,
)

READ_ERRORS = {
    401: ErrorEnvelopeSerializer,
    403: ErrorEnvelopeSerializer,
    404: ErrorEnvelopeSerializer,
}
WRITE_ERRORS = {
    **READ_ERRORS,
    400: ErrorEnvelopeSerializer,
    409: ErrorEnvelopeSerializer,
    412: ErrorEnvelopeSerializer,
    428: ErrorEnvelopeSerializer,
}


class AppointmentCalendarWindowSerializer(OrderInputSerializer):
    start_minute = serializers.IntegerField(min_value=0, max_value=1439)
    end_minute = serializers.IntegerField(min_value=1, max_value=1440)


class AppointmentWeeklyWindowSerializer(AppointmentCalendarWindowSerializer):
    weekday = serializers.IntegerField(min_value=0, max_value=6, help_text="Monday is zero.")


class AppointmentCalendarExceptionSerializer(OrderInputSerializer):
    date = serializers.DateField()
    windows = AppointmentCalendarWindowSerializer(
        many=True, max_length=MAX_DAILY_WINDOWS, help_text="An empty list closes this local date."
    )
    reason = serializers.CharField(required=False, allow_blank=True, max_length=500)


class AppointmentScheduleInputSerializer(OrderInputSerializer):
    weekly = AppointmentWeeklyWindowSerializer(many=True, max_length=MAX_WEEKLY_WINDOWS)
    exceptions = AppointmentCalendarExceptionSerializer(many=True, max_length=MAX_EXCEPTIONS)


class AppointmentScheduleSerializer(AppointmentScheduleInputSerializer):
    staff_id = serializers.UUIDField()
    branch_id = serializers.UUIDField()
    timezone = serializers.CharField()
    version = serializers.IntegerField()


def schedule_response(resource):
    branch = resource.branch
    data = {
        "staff_id": resource.pk,
        "branch_id": branch.pk,
        "timezone": branch.timezone,
        "version": branch.version,
        "weekly": resource.weekly_schedule.all(),
        "exceptions": resource.calendar_exceptions.all(),
    }
    return versioned_response(AppointmentScheduleSerializer(data).data, branch.version)


class AppointmentStaffScheduleView(APIView):
    @extend_schema(
        operation_id="getAppointmentStaffSchedule",
        tags=["appointment-management"],
        parameters=[ETAG],
        responses={200: AppointmentScheduleSerializer, **READ_ERRORS},
    )
    @transaction.atomic
    def get(self, request, staff_id):
        return schedule_response(staff_schedule(request.user, staff_id, lock=True))

    @extend_schema(
        operation_id="replaceAppointmentStaffSchedule",
        tags=["appointment-management"],
        parameters=[IF_MATCH, ETAG],
        request=AppointmentScheduleInputSerializer,
        responses={200: AppointmentScheduleSerializer, **WRITE_ERRORS},
        description="Replace one resource's local schedule. If-Match uses the branch version.",
    )
    @transaction.atomic
    def put(self, request, staff_id):
        resource = replace_staff_schedule(
            actor=request.user,
            staff_id=staff_id,
            expected_version=order_version(request),
            **validated(AppointmentScheduleInputSerializer, request),
        )
        return schedule_response(resource)
