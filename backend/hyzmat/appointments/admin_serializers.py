from datetime import timedelta

from rest_framework import serializers

from hyzmat.orders.serializers import AmountMinorField, OrderInputSerializer, OrderScheduleField

from .booking_models import BookingStatus
from .models import ProviderKind


class AdminAppointmentBaseFilterSerializer(OrderInputSerializer):
    region_id = serializers.UUIDField(required=False)
    category_id = serializers.UUIDField(required=False)
    cursor = serializers.CharField(required=False, max_length=4096)
    limit = serializers.IntegerField(required=False, min_value=1, max_value=100)


class AdminAppointmentBranchFilterSerializer(AdminAppointmentBaseFilterSerializer):
    provider_id = serializers.UUIDField(required=False)


class AdminAppointmentInventoryFilterSerializer(AdminAppointmentBaseFilterSerializer):
    branch_id = serializers.UUIDField(required=False)
    service_id = serializers.UUIDField(required=False)


class AdminAppointmentBookingFilterSerializer(AdminAppointmentInventoryFilterSerializer):
    resource_id = serializers.UUIDField(required=False)
    status = serializers.ChoiceField(choices=BookingStatus.choices, required=False)
    starts_at = serializers.DateTimeField(required=False)
    ends_at = serializers.DateTimeField(required=False)

    def validate(self, data):
        first, last = data.get("starts_at"), data.get("ends_at")
        if (
            first is not None
            and last is not None
            and not timedelta() < last - first <= timedelta(days=31)
        ):
            raise serializers.ValidationError("Укажите интервал до 31 дня.")
        return data


class AdminAppointmentCalendarFilterSerializer(AdminAppointmentBaseFilterSerializer):
    branch_id = serializers.UUIDField()
    resource_id = serializers.UUIDField(required=False)
    service_id = serializers.UUIDField(required=False)
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    state = serializers.ChoiceField(choices=("BOOKING", "AVAILABLE"), default="BOOKING")

    def validate(self, data):
        if not timedelta() < data["ends_at"] - data["starts_at"] <= timedelta(days=31):
            raise serializers.ValidationError("Укажите интервал до 31 дня.")
        if data["state"] == "AVAILABLE" and ("resource_id" not in data or "service_id" not in data):
            raise serializers.ValidationError("Для свободных слотов укажите услугу и ресурс.")
        return data


class AdminAppointmentProviderSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=ProviderKind.choices)
    display_name = serializers.CharField()
    is_active = serializers.BooleanField()
    version = serializers.IntegerField()


class AdminAppointmentBranchSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    provider_id = serializers.UUIDField()
    region_id = serializers.UUIDField(source="city.region_id")
    city_id = serializers.UUIDField()
    name = serializers.CharField()
    timezone = serializers.CharField()
    is_active = serializers.BooleanField()
    version = serializers.IntegerField()


class AdminAppointmentResourceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    branch_id = serializers.UUIDField()
    region_id = serializers.UUIDField(source="branch.city.region_id")
    display_name = serializers.CharField()
    account_linked = serializers.BooleanField()
    is_active = serializers.BooleanField()
    version = serializers.IntegerField()


class AdminAppointmentServiceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    branch_id = serializers.UUIDField()
    region_id = serializers.UUIDField(source="branch.city.region_id")
    category_id = serializers.UUIDField()
    name = serializers.CharField()
    duration_minutes = serializers.IntegerField()
    buffer_minutes = serializers.IntegerField()
    amount_minor = AmountMinorField()
    currency = serializers.ChoiceField(choices=("TMT",))
    is_active = serializers.BooleanField()
    version = serializers.IntegerField()


class AdminAppointmentBookingSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    order_id = serializers.UUIDField()
    branch_id = serializers.UUIDField(source="service.branch_id")
    resource_id = serializers.UUIDField()
    service_id = serializers.UUIDField()
    region_id = serializers.UUIDField(source="order.city.region_id")
    category_id = serializers.UUIDField(source="order.category_id")
    status = serializers.ChoiceField(choices=BookingStatus.choices)
    version = serializers.IntegerField(source="order.status_version")
    revision = serializers.IntegerField()
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()


class AdminAppointmentRevisionSerializer(serializers.Serializer):
    version = serializers.IntegerField()
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    resource_id = serializers.UUIDField()
    created_at = serializers.DateTimeField()
    superseded_at = serializers.DateTimeField(allow_null=True)


class AdminAppointmentHistorySerializer(serializers.Serializer):
    action = serializers.ChoiceField(
        choices=("appointments.admin.cancel", "appointments.admin.reschedule")
    )
    created_at = serializers.DateTimeField()


class AdminAppointmentDetailSerializer(AdminAppointmentBookingSerializer):
    available_actions = serializers.ListField(
        child=serializers.ChoiceField(choices=("CANCEL", "RESCHEDULE"))
    )
    admin_history = AdminAppointmentHistorySerializer(many=True)
    revisions = AdminAppointmentRevisionSerializer(source="recent_revisions", many=True)


class AdminAppointmentCalendarItemSerializer(serializers.Serializer):
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    state = serializers.ChoiceField(choices=("BOOKING", "AVAILABLE"))
    resource_id = serializers.UUIDField()
    booking_id = serializers.UUIDField(allow_null=True)
    booking_status = serializers.ChoiceField(choices=BookingStatus.choices, allow_null=True)
    region_id = serializers.UUIDField()
    category_id = serializers.UUIDField()


class AdminAppointmentProviderPageSerializer(serializers.Serializer):
    results = AdminAppointmentProviderSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class AdminAppointmentBranchPageSerializer(serializers.Serializer):
    results = AdminAppointmentBranchSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class AdminAppointmentResourcePageSerializer(serializers.Serializer):
    results = AdminAppointmentResourceSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class AdminAppointmentServicePageSerializer(serializers.Serializer):
    results = AdminAppointmentServiceSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class AdminAppointmentBookingPageSerializer(serializers.Serializer):
    results = AdminAppointmentBookingSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class AdminAppointmentRevisionPageSerializer(serializers.Serializer):
    results = AdminAppointmentRevisionSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class AdminAppointmentCalendarPageSerializer(serializers.Serializer):
    results = AdminAppointmentCalendarItemSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class AdminAppointmentReasonSerializer(OrderInputSerializer):
    reason = serializers.CharField(min_length=1, max_length=500)


class AdminAppointmentRescheduleSerializer(AdminAppointmentReasonSerializer):
    starts_at = OrderScheduleField()
    ends_at = OrderScheduleField()
    resource_id = serializers.UUIDField(required=False)
