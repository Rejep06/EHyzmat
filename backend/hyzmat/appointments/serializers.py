from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from hyzmat.core.views import ErrorDetailsSerializer
from hyzmat.orders.serializers import (
    AmountMinorField,
    OrderInputSerializer,
    OrderScheduleField,
    StrictOrderIntegerField,
)

from . import booking
from .booking_models import AppointmentBooking
from .models import ProviderKind

APPOINTMENT_ACTIONS = ("reschedule", "cancel", "check-in", "start", "complete", "no-show")
APPOINTMENT_PERIODS = ("UPCOMING", "HISTORY")
DIRECT_PAYMENT = "DIRECT_AT_PROVIDER"


class AppointmentCatalogFilterSerializer(serializers.Serializer):
    city_id = serializers.UUIDField(required=False)
    category_id = serializers.UUIDField(required=False)


class AppointmentServiceFilterSerializer(AppointmentCatalogFilterSerializer):
    provider_id = serializers.UUIDField(required=False)
    branch_id = serializers.UUIDField(required=False)


class AppointmentStaffFilterSerializer(serializers.Serializer):
    service_id = serializers.UUIDField()


class AppointmentProviderCardSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    kind = serializers.ChoiceField(choices=ProviderKind.choices, read_only=True)
    display_name = serializers.CharField(read_only=True)


class AppointmentBranchCardSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    provider_id = serializers.UUIDField(read_only=True)
    city_id = serializers.UUIDField(read_only=True)
    name = serializers.CharField(read_only=True)
    address = serializers.CharField(read_only=True)
    time_zone = serializers.CharField(source="timezone", read_only=True)
    min_lead_minutes = serializers.IntegerField(read_only=True)
    horizon_days = serializers.IntegerField(read_only=True)
    cancel_notice_minutes = serializers.IntegerField(read_only=True)


class AppointmentServiceCardSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)
    category_id = serializers.UUIDField(read_only=True)
    branch = AppointmentBranchCardSerializer(read_only=True)
    duration_minutes = serializers.IntegerField(read_only=True)
    buffer_minutes = serializers.IntegerField(read_only=True)
    amount_minor = AmountMinorField(read_only=True)
    currency = serializers.ChoiceField(choices=("TMT",), read_only=True)
    payment_mode = serializers.ChoiceField(
        choices=(DIRECT_PAYMENT,),
        default=DIRECT_PAYMENT,
        read_only=True,
        help_text="Pay the salon or specialist directly.",
    )


class AppointmentStaffCardSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    branch_id = serializers.UUIDField(read_only=True)
    display_name = serializers.CharField(read_only=True)


class AppointmentProviderPageSerializer(serializers.Serializer):
    results = AppointmentProviderCardSerializer(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class AppointmentServicePageSerializer(serializers.Serializer):
    results = AppointmentServiceCardSerializer(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class AppointmentStaffPageSerializer(serializers.Serializer):
    results = AppointmentStaffCardSerializer(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class AppointmentAvailabilityFilterSerializer(serializers.Serializer):
    service_id = serializers.UUIDField()
    branch_id = serializers.UUIDField(required=False)
    staff_id = serializers.UUIDField(required=False)
    starts_at = OrderScheduleField(help_text="Start of the search window in UTC.")
    ends_at = OrderScheduleField(help_text="End of the search window in UTC, within 31 days.")
    limit = serializers.IntegerField(min_value=1, max_value=200, default=200)


class AppointmentSlotSerializer(serializers.Serializer):
    starts_at = serializers.DateTimeField(read_only=True)
    ends_at = serializers.DateTimeField(
        read_only=True, help_text="Exclusive end of the visit, before the cleanup buffer."
    )
    staff_ids = serializers.ListField(child=serializers.UUIDField(), read_only=True)


class AppointmentAvailabilitySerializer(serializers.Serializer):
    service_id = serializers.UUIDField(read_only=True)
    branch_id = serializers.UUIDField(read_only=True)
    time_zone = serializers.CharField(read_only=True, help_text="IANA time zone of the branch.")
    results = AppointmentSlotSerializer(many=True, read_only=True)


class AppointmentIntervalSerializer(OrderInputSerializer):
    starts_at = OrderScheduleField(help_text="Exact start of the slot in UTC.")
    ends_at = OrderScheduleField(help_text="Exclusive end of the visit in UTC.")
    staff_id = serializers.UUIDField(
        required=False,
        allow_null=True,
        help_text="Omit or pass null to let the server choose an eligible available specialist.",
    )

    def validate(self, attrs):
        if attrs["ends_at"] <= attrs["starts_at"]:
            raise serializers.ValidationError("Окончание визита должно быть позже начала.")
        return attrs


class AppointmentBookSlotSerializer(AppointmentIntervalSerializer):
    service_id = serializers.UUIDField()
    service_version = StrictOrderIntegerField(
        min_value=1, help_text="Version of the service whose terms the customer confirms."
    )


class AppointmentReasonSerializer(OrderInputSerializer):
    reason = serializers.CharField(max_length=booking.BOOKING_REASON_MAX_LENGTH)


class AppointmentBookingFilterSerializer(serializers.Serializer):
    period = serializers.ChoiceField(
        choices=APPOINTMENT_PERIODS,
        required=False,
        help_text="UPCOMING contains confirmed future visits. HISTORY contains the other visits.",
    )
    status = serializers.ChoiceField(choices=AppointmentBooking.Status.choices, required=False)
    branch_id = serializers.UUIDField(required=False)


class AppointmentTermsSerializer(serializers.Serializer):
    service_id = serializers.UUIDField(read_only=True)
    service_name = serializers.CharField(read_only=True)
    service_version = serializers.IntegerField(read_only=True)
    branch_id = serializers.UUIDField(read_only=True)
    branch_name = serializers.CharField(read_only=True)
    branch_address = serializers.CharField(read_only=True)
    timezone = serializers.CharField(read_only=True)
    provider_id = serializers.UUIDField(read_only=True)
    provider_name = serializers.CharField(read_only=True)
    resource_id = serializers.UUIDField(read_only=True)
    resource_name = serializers.CharField(read_only=True)
    duration_minutes = serializers.IntegerField(read_only=True)
    buffer_minutes = serializers.IntegerField(read_only=True)
    amount_minor = AmountMinorField(read_only=True)
    currency = serializers.ChoiceField(choices=("TMT",), read_only=True)
    payment_mode = serializers.ChoiceField(choices=(DIRECT_PAYMENT,), read_only=True)
    cancel_notice_minutes = serializers.IntegerField(read_only=True)


class AppointmentBookingSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    order_id = serializers.UUIDField(read_only=True)
    service_id = serializers.UUIDField(read_only=True)
    branch_id = serializers.UUIDField(source="service.branch_id", read_only=True)
    provider_id = serializers.UUIDField(source="service.branch.provider_id", read_only=True)
    staff_id = serializers.UUIDField(source="resource_id", read_only=True)
    status = serializers.ChoiceField(choices=AppointmentBooking.Status.choices, read_only=True)
    version = serializers.IntegerField(read_only=True)
    revision = serializers.IntegerField(read_only=True)
    starts_at = serializers.DateTimeField(read_only=True)
    ends_at = serializers.DateTimeField(read_only=True)
    reserved_until = serializers.DateTimeField(read_only=True)
    reason = serializers.CharField(read_only=True, allow_blank=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)
    terms = AppointmentTermsSerializer(source="api_terms", read_only=True)
    available_actions = serializers.SerializerMethodField()

    @extend_schema_field(
        serializers.ListField(child=serializers.ChoiceField(choices=APPOINTMENT_ACTIONS))
    )
    def get_available_actions(self, instance):
        return booking.available_actions(instance, self.context["request"].user)


class AppointmentBookingPageSerializer(serializers.Serializer):
    results = AppointmentBookingSerializer(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class AppointmentBookingRevisionSerializer(serializers.Serializer):
    version = serializers.IntegerField(read_only=True)
    staff_id = serializers.UUIDField(source="resource_id", read_only=True)
    starts_at = serializers.DateTimeField(read_only=True)
    ends_at = serializers.DateTimeField(read_only=True)
    reserved_until = serializers.DateTimeField(read_only=True)
    snapshot = AppointmentTermsSerializer(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    superseded_at = serializers.DateTimeField(read_only=True, allow_null=True)


class AppointmentBookingRevisionPageSerializer(serializers.Serializer):
    results = AppointmentBookingRevisionSerializer(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class AppointmentCommandReceiptSerializer(serializers.Serializer):
    booking_id = serializers.UUIDField(read_only=True)
    order_id = serializers.UUIDField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    replayed = serializers.BooleanField(read_only=True)


class AppointmentUnavailableFieldsSerializer(serializers.Serializer):
    alternatives = AppointmentSlotSerializer(many=True, read_only=True)


class AppointmentUnavailableErrorDetailsSerializer(ErrorDetailsSerializer):
    code = serializers.ChoiceField(choices=("SLOT_UNAVAILABLE",), read_only=True)
    fields = AppointmentUnavailableFieldsSerializer(read_only=True)


class AppointmentUnavailableErrorSerializer(serializers.Serializer):
    error = AppointmentUnavailableErrorDetailsSerializer(read_only=True)
