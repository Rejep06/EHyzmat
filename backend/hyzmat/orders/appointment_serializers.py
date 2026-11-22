from rest_framework import serializers

from hyzmat.appointments.booking_models import BookingStatus
from hyzmat.catalog.models import Workflow
from hyzmat.delivery.serializers import (
    DeliveryOrderListItemSerializer,
    DeliveryOrderSummarySerializer,
)

from .serializers import AnyOrderVariant, OrderSummarySerializer, TaxiOrderSummarySerializer

APPOINTMENT_WORKFLOW = (Workflow.APPOINTMENT,)


class AppointmentOrderSummarySerializer(OrderSummarySerializer):
    workflow = serializers.ChoiceField(choices=APPOINTMENT_WORKFLOW, read_only=True)
    appointment_id = serializers.UUIDField(source="appointment.pk", read_only=True)
    booking_status = serializers.ChoiceField(
        source="appointment.status", choices=BookingStatus.choices, read_only=True
    )


class AppointmentOrderListItemSerializer(DeliveryOrderListItemSerializer):
    def to_representation(self, order):
        if order.workflow == Workflow.APPOINTMENT:
            return AppointmentOrderSummarySerializer(order, context=self.context).data
        return super().to_representation(order)


class AppointmentMixedOrderPageSerializer(serializers.Serializer):
    results = AnyOrderVariant(
        "AppointmentOrderSummaryVariant",
        [
            OrderSummarySerializer,
            TaxiOrderSummarySerializer,
            DeliveryOrderSummarySerializer,
            AppointmentOrderSummarySerializer,
        ],
        many=True,
    )
    next_cursor = serializers.CharField(allow_null=True)
