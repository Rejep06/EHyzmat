import math
import re
from collections.abc import Mapping

from drf_spectacular.serializers import PolymorphicProxySerializerExtension
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import (
    PolymorphicProxySerializer,
    extend_schema_field,
    extend_schema_serializer,
)
from rest_framework import serializers

from hyzmat.catalog.models import AssignmentMode, PricingModel, Workflow
from hyzmat.home_services.models import (
    MAX_AMOUNT_MINOR,
    AgreementKind,
    AgreementSide,
    HomeServicePhase,
    LineItemKind,
    ServiceKind,
)
from hyzmat.taxi.models import OfferStatus

from .models import CompletionOutcome, OrderStatus

# Only these values have a runtime order handler in Stage 2.
ORDER_ASSIGNMENT_MODES = (AssignmentMode.DIRECT, AssignmentMode.FIRST_AVAILABLE)
TAXI_ASSIGNMENT_MODES = (*ORDER_ASSIGNMENT_MODES, AssignmentMode.BIDDING)
TAXI_PRICING_MODELS = (PricingModel.FIXED, PricingModel.NEGOTIATED)
TAXI_WORKFLOW = (Workflow.TAXI,)
TAXI_TRIP_OUTCOMES = ("TRIP_COMPLETED", "EARLY_END")
TAXI_ORDER_ACTIONS = ("make-offer", "select-offer")
VIEWER_ROLES = (*AgreementSide.values, "INVITED_EXECUTOR")
ORDER_ACTIONS = (
    "publish",
    "accept",
    "decline",
    "cancel",
    "reopen-search",
    "en-route",
    "arrive",
    "start",
    "complete",
    "confirm-completion",
    "propose-agreement",
    "accept-agreement",
    "reject-agreement",
)


class AnyOrderVariant(PolymorphicProxySerializer):
    """OpenAPI-only union for backward-compatible payloads that may overlap."""

    def __init__(self, component_name, serializers, **kwargs):
        super().__init__(component_name, serializers, resource_type_field_name=None, **kwargs)


class AnyOrderVariantExtension(PolymorphicProxySerializerExtension):
    target_class = AnyOrderVariant
    priority = 1

    def map_serializer(self, auto_schema, direction):
        return {"anyOf": super().map_serializer(auto_schema, direction)["oneOf"]}


class OrderInputSerializer(serializers.Serializer):
    def to_internal_value(self, data):
        if isinstance(data, Mapping) and data.keys() - self.fields.keys():
            raise serializers.ValidationError(
                {"non_field_errors": ["Запрос содержит неизвестные поля."]}
            )
        return super().to_internal_value(data)


@extend_schema_field(OpenApiTypes.INT64)
class AmountMinorField(serializers.IntegerField):
    def __init__(self, **kwargs):
        super().__init__(min_value=0, max_value=MAX_AMOUNT_MINOR, **kwargs)

    def to_internal_value(self, data):
        if type(data) is not int:
            raise serializers.ValidationError("Сумма должна быть целым числом.")
        return super().to_internal_value(data)


class OrderScheduleField(serializers.DateTimeField):
    def to_internal_value(self, data):
        if not isinstance(data, str) or not re.search(r"(Z|\+00:00)$", data):
            raise serializers.ValidationError("Передайте дату и время в UTC.")
        return super().to_internal_value(data)


class StrictOrderIntegerField(serializers.IntegerField):
    def to_internal_value(self, data):
        if type(data) is not int:
            raise serializers.ValidationError("Передайте целое число.")
        return super().to_internal_value(data)


class CoordinateField(serializers.FloatField):
    def to_internal_value(self, data):
        if type(data) not in {int, float} or not -180 <= data <= 180 or not math.isfinite(data):
            raise serializers.ValidationError("Передайте числовую координату.")
        return super().to_internal_value(data)


@extend_schema_serializer(component_name="TaxiOrderPointInput")
class TaxiPointInputSerializer(OrderInputSerializer):
    address = serializers.CharField(max_length=300, required=False, allow_blank=True)
    landmark = serializers.CharField(max_length=300, required=False, allow_blank=True)
    latitude = CoordinateField(min_value=-90, max_value=90, required=False, allow_null=True)
    longitude = CoordinateField(min_value=-180, max_value=180, required=False, allow_null=True)

    def validate(self, attrs):
        latitude = attrs.get("latitude")
        longitude = attrs.get("longitude")
        if (latitude is None) != (longitude is None):
            raise serializers.ValidationError("Передайте обе координаты точки.")
        if latitude is None and not (attrs.get("address") or attrs.get("landmark")):
            raise serializers.ValidationError("Укажите адрес, ориентир или координаты точки.")
        return attrs


class TaxiDetailInputSerializer(OrderInputSerializer):
    pickup = TaxiPointInputSerializer()
    dropoff = TaxiPointInputSerializer()
    passenger_count = StrictOrderIntegerField(min_value=1, max_value=8, default=1)
    luggage_count = StrictOrderIntegerField(min_value=0, max_value=20, default=0)
    comment = serializers.CharField(max_length=800, required=False, allow_blank=True)


class TaxiInitialTermsSerializer(OrderInputSerializer):
    amount_minor = AmountMinorField(help_text="Fare proposed by the passenger in TMT minor units.")
    currency = serializers.ChoiceField(choices=("TMT",), required=False)


class CreateTaxiOrderSerializer(OrderInputSerializer):
    workflow = serializers.ChoiceField(choices=TAXI_WORKFLOW)
    category_id = serializers.UUIDField()
    city_id = serializers.UUIDField()
    service_area_id = serializers.UUIDField(required=False, allow_null=True)
    assignment_mode = serializers.ChoiceField(
        choices=TAXI_ASSIGNMENT_MODES, default=AssignmentMode.FIRST_AVAILABLE
    )
    pricing_model = serializers.ChoiceField(choices=TAXI_PRICING_MODELS, default=PricingModel.FIXED)
    scheduled_at = OrderScheduleField(
        required=False, allow_null=True, help_text="UTC. Omit for immediate dispatch."
    )
    scheduled_until = OrderScheduleField(
        required=False, allow_null=True, help_text="Optional UTC end of the reservation window."
    )
    detail = TaxiDetailInputSerializer()
    terms = TaxiInitialTermsSerializer()
    custom_fields = serializers.DictField(
        required=False, default=dict, help_text="Fields declared by the published category policy."
    )


class HomeServiceDetailInputSerializer(OrderInputSerializer):
    service_kind = serializers.ChoiceField(choices=ServiceKind.choices, required=False)
    description = serializers.CharField(max_length=4000)
    address = serializers.CharField(max_length=300)
    landmark = serializers.CharField(max_length=300, required=False, allow_blank=True)
    cleaning_type = serializers.CharField(max_length=120, required=False, allow_blank=True)
    approximate_area_sq_m = serializers.IntegerField(
        min_value=1, max_value=100_000, required=False, allow_null=True
    )
    rooms_count = serializers.IntegerField(
        min_value=1, max_value=1000, required=False, allow_null=True
    )
    additional_tasks = serializers.ListField(
        child=serializers.CharField(max_length=250), required=False, max_length=20
    )
    provide_supplies = serializers.BooleanField(required=False, allow_null=True)


class OrderAgreementLineInputSerializer(OrderInputSerializer):
    kind = serializers.ChoiceField(choices=LineItemKind.choices)
    description = serializers.CharField(max_length=250)
    amount_minor = AmountMinorField()


class InitialOrderTermsSerializer(OrderInputSerializer):
    scope = serializers.CharField(
        max_length=4000, required=False, help_text="Defaults to the order description."
    )
    amount_minor = AmountMinorField(
        required=False,
        allow_null=True,
        help_text="Work amount in TMT minor units, required for FIXED and NEGOTIATED.",
    )
    diagnostic_fee_minor = AmountMinorField(
        required=False,
        allow_null=True,
        help_text="Visit fee for DIAGNOSTIC_THEN_QUOTE. Use 0 for a free visit.",
    )
    currency = serializers.ChoiceField(choices=("TMT",), required=False)
    line_items = OrderAgreementLineInputSerializer(many=True, required=False, max_length=30)


class CreateHomeServiceOrderSerializer(OrderInputSerializer):
    category_id = serializers.UUIDField()
    city_id = serializers.UUIDField()
    service_area_id = serializers.UUIDField(required=False, allow_null=True)
    assignment_mode = serializers.ChoiceField(choices=ORDER_ASSIGNMENT_MODES)
    pricing_model = serializers.ChoiceField(choices=PricingModel.choices)
    scheduled_at = OrderScheduleField(
        required=False, allow_null=True, help_text="UTC. Both bounds are required for a booking."
    )
    scheduled_until = OrderScheduleField(
        required=False, allow_null=True, help_text="UTC. Scheduled windows are at most 24 hours."
    )
    detail = HomeServiceDetailInputSerializer()
    terms = InitialOrderTermsSerializer()
    attachment_ids = serializers.ListField(
        child=serializers.UUIDField(), max_length=5, required=False
    )
    custom_fields = serializers.DictField(
        required=False, default=dict, help_text="Fields declared by the published category policy."
    )

    def validate_attachment_ids(self, ids):
        if len(ids) != len(set(ids)):
            raise serializers.ValidationError("Приложение уже указано.")
        return ids


class PublishOrderSerializer(OrderInputSerializer):
    executor_profile_id = serializers.UUIDField(required=False, allow_null=True)


class ReopenOrderSearchSerializer(PublishOrderSerializer):
    assignment_mode = serializers.ChoiceField(choices=ORDER_ASSIGNMENT_MODES)


class TaxiRescheduleSerializer(OrderInputSerializer):
    scheduled_at = OrderScheduleField(
        allow_null=True, help_text="UTC. Pass null to request immediate dispatch."
    )
    scheduled_until = OrderScheduleField(required=False, allow_null=True)


class ReopenTaxiOrderSearchSerializer(PublishOrderSerializer):
    assignment_mode = serializers.ChoiceField(choices=TAXI_ASSIGNMENT_MODES)
    amount_minor = AmountMinorField(required=False)
    schedule = TaxiRescheduleSerializer(required=False)


class DeclineOrderInvitationSerializer(OrderInputSerializer):
    search_round = serializers.IntegerField(min_value=1)


class AcceptOrderInvitationSerializer(DeclineOrderInvitationSerializer):
    agreement_version = serializers.IntegerField(min_value=1)


class CancelOrderSerializer(OrderInputSerializer):
    reason = serializers.CharField(max_length=800)


class CompleteOrderSerializer(OrderInputSerializer):
    report = serializers.CharField(max_length=4000, required=False, allow_blank=True, default="")


class CompleteTaxiOrderSerializer(CompleteOrderSerializer):
    early_end_reason = serializers.CharField(max_length=800, required=False)
    reported_amount_minor = AmountMinorField(
        required=False,
        help_text="Optional amount reported for an early end. It is not an accepted fare.",
    )

    def validate(self, attrs):
        if "reported_amount_minor" in attrs and not attrs.get("early_end_reason"):
            raise serializers.ValidationError("Укажите причину досрочного завершения.")
        return attrs


class ConfirmOrderCompletionSerializer(OrderInputSerializer):
    has_problem = serializers.BooleanField(required=False, default=False)
    note = serializers.CharField(
        max_length=2000,
        required=False,
        allow_blank=True,
        default="",
        help_text="A nonempty note is required when has_problem is true.",
    )


class ProposeOrderAgreementSerializer(OrderInputSerializer):
    scope = serializers.CharField(max_length=4000)
    amount_minor = AmountMinorField()
    line_items = OrderAgreementLineInputSerializer(many=True, required=False, max_length=30)
    diagnostic_report = serializers.CharField(max_length=4000, required=False, allow_blank=True)


class ProposeTaxiAgreementSerializer(OrderInputSerializer):
    pickup = TaxiPointInputSerializer(required=False)
    dropoff = TaxiPointInputSerializer(required=False)
    amount_minor = AmountMinorField(required=False)
    currency = serializers.ChoiceField(choices=("TMT",), required=False)
    note = serializers.CharField(max_length=800, required=False, allow_blank=True)

    def validate(self, attrs):
        if not {"pickup", "dropoff", "amount_minor"}.intersection(attrs):
            raise serializers.ValidationError("Укажите изменённый маршрут или цену.")
        return attrs


class MakeTaxiOfferSerializer(AcceptOrderInvitationSerializer):
    amount_minor = AmountMinorField()
    eta_seconds = StrictOrderIntegerField(
        min_value=0, max_value=86400, help_text="Estimated pickup time stated by the driver."
    )


class SelectTaxiOfferSerializer(AcceptOrderInvitationSerializer):
    offer_id = serializers.UUIDField()


class OrderCommandReceiptSerializer(serializers.Serializer):
    order_id = serializers.UUIDField(read_only=True)
    status_version = serializers.IntegerField(read_only=True)
    replayed = serializers.BooleanField(read_only=True)


class OrderListFiltersSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=OrderStatus.choices, required=False)
    category_id = serializers.UUIDField(required=False)
    city_id = serializers.UUIDField(required=False)
    role = serializers.ChoiceField(choices=VIEWER_ROLES, required=False)


class OrderSummarySerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    public_number = serializers.CharField(read_only=True)
    workflow = serializers.ChoiceField(choices=Workflow.choices, read_only=True)
    status = serializers.ChoiceField(choices=OrderStatus.choices, read_only=True)
    status_version = serializers.IntegerField(read_only=True)
    search_round = serializers.IntegerField(read_only=True)
    assignment_mode = serializers.ChoiceField(choices=AssignmentMode.choices, read_only=True)
    pricing_model = serializers.ChoiceField(choices=PricingModel.choices, read_only=True)
    category_id = serializers.UUIDField(read_only=True)
    city_id = serializers.UUIDField(read_only=True)
    service_area_id = serializers.UUIDField(read_only=True, allow_null=True)
    scheduled_at = serializers.DateTimeField(read_only=True, allow_null=True)
    scheduled_until = serializers.DateTimeField(read_only=True, allow_null=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)
    viewer_role = serializers.ChoiceField(choices=VIEWER_ROLES, read_only=True)


class OrderPageSerializer(serializers.Serializer):
    results = OrderSummarySerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class TaxiOrderSummarySerializer(OrderSummarySerializer):
    workflow = serializers.ChoiceField(choices=TAXI_WORKFLOW, read_only=True)
    dispatch_at = serializers.DateTimeField(read_only=True, allow_null=True)
    search_pending = serializers.SerializerMethodField(
        help_text="Dispatch is queued for dispatch_at and no driver has been assigned."
    )

    def get_search_pending(self, order) -> bool:
        dispatch_at = order["dispatch_at"] if isinstance(order, Mapping) else order.dispatch_at
        return dispatch_at is not None


class OrderListItemSerializer(OrderSummarySerializer):
    def to_representation(self, order):
        if order.workflow == Workflow.TAXI:
            return TaxiOrderSummarySerializer(order, context=self.context).data
        return super().to_representation(order)


class MixedOrderPageSerializer(serializers.Serializer):
    results = AnyOrderVariant(
        "OrderSummaryVariant", [OrderSummarySerializer, TaxiOrderSummarySerializer], many=True
    )
    next_cursor = serializers.CharField(allow_null=True)


class OrderInvitationSummarySerializer(serializers.Serializer):
    search_round = serializers.IntegerField(read_only=True)
    agreement_version = serializers.IntegerField(read_only=True)
    expires_at = serializers.DateTimeField(read_only=True)
    kind = serializers.ChoiceField(choices=AgreementKind.choices, read_only=True, allow_null=True)
    amount_minor = AmountMinorField(read_only=True, allow_null=True)
    diagnostic_fee_minor = AmountMinorField(read_only=True, allow_null=True)
    work_amount_minor = AmountMinorField(read_only=True, allow_null=True)


class HomeServiceDetailSerializer(serializers.Serializer):
    service_kind = serializers.ChoiceField(choices=ServiceKind.choices, read_only=True)
    phase = serializers.ChoiceField(choices=HomeServicePhase.choices, read_only=True)
    description = serializers.CharField(read_only=True, allow_null=True)
    address = serializers.CharField(read_only=True, allow_null=True)
    landmark = serializers.CharField(read_only=True, allow_null=True)
    cleaning_type = serializers.CharField(read_only=True, allow_null=True)
    approximate_area_sq_m = serializers.IntegerField(read_only=True, allow_null=True)
    rooms_count = serializers.IntegerField(read_only=True, allow_null=True)
    additional_tasks = serializers.ListField(child=serializers.CharField(), read_only=True)
    provide_supplies = serializers.BooleanField(read_only=True, allow_null=True)
    diagnostic_report = serializers.CharField(read_only=True, allow_null=True)
    completion_report = serializers.CharField(read_only=True, allow_null=True)
    completion_note = serializers.CharField(read_only=True, allow_null=True)
    diagnostics_only_completed = serializers.BooleanField(read_only=True)


class OrderPhotoSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    content_type = serializers.CharField(read_only=True)
    size_bytes = serializers.IntegerField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)


class HomeServiceOrderSerializer(OrderSummarySerializer):
    detail = HomeServiceDetailSerializer(read_only=True)
    executor_profile_id = serializers.UUIDField(read_only=True, allow_null=True)
    active_agreement_version = serializers.IntegerField(read_only=True, allow_null=True)
    active_amount_minor = AmountMinorField(read_only=True, allow_null=True)
    pending_agreement_version = serializers.IntegerField(read_only=True, allow_null=True)
    catalog_config_version = serializers.IntegerField(read_only=True, allow_null=True)
    custom_fields = serializers.DictField(read_only=True, allow_null=True)
    currency = serializers.ChoiceField(choices=("TMT",), read_only=True)
    completion_outcome = serializers.ChoiceField(
        choices=CompletionOutcome.choices, read_only=True, allow_null=True
    )
    completion_due_at = serializers.DateTimeField(read_only=True, allow_null=True)
    invitation = OrderInvitationSummarySerializer(read_only=True, allow_null=True)
    photos = OrderPhotoSerializer(many=True, read_only=True)
    available_actions = serializers.ListField(
        child=serializers.ChoiceField(choices=ORDER_ACTIONS), read_only=True
    )


class TaxiPointSerializer(serializers.Serializer):
    address = serializers.CharField(read_only=True)
    landmark = serializers.CharField(read_only=True)
    latitude = serializers.FloatField(read_only=True, allow_null=True)
    longitude = serializers.FloatField(read_only=True, allow_null=True)


class AssignedTaxiDriverSerializer(serializers.Serializer):
    profile_id = serializers.UUIDField(read_only=True)
    display_name = serializers.CharField(read_only=True)


class AssignedTaxiVehicleSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    make = serializers.CharField(read_only=True)
    model = serializers.CharField(read_only=True)
    color = serializers.CharField(read_only=True)
    passenger_capacity = serializers.IntegerField(read_only=True, allow_null=True)
    luggage_capacity = serializers.IntegerField(read_only=True, allow_null=True)


class TaxiRouteAreaSerializer(serializers.Serializer):
    latitude = serializers.FloatField(read_only=True)
    longitude = serializers.FloatField(read_only=True)


class TaxiDetailSerializer(serializers.Serializer):
    pickup = TaxiPointSerializer(read_only=True, allow_null=True)
    dropoff = TaxiPointSerializer(read_only=True, allow_null=True)
    pickup_area = TaxiRouteAreaSerializer(
        read_only=True,
        allow_null=True,
        help_text="Pickup coordinates rounded to two decimal places. Null for a text-only point.",
    )
    dropoff_area = TaxiRouteAreaSerializer(
        read_only=True,
        allow_null=True,
        help_text="Dropoff coordinates rounded to two decimal places. Null for a text-only point.",
    )
    passenger_count = serializers.IntegerField(read_only=True)
    luggage_count = serializers.IntegerField(read_only=True)
    comment = serializers.CharField(read_only=True, allow_null=True)
    en_route_at = serializers.DateTimeField(read_only=True, allow_null=True)
    arrived_at = serializers.DateTimeField(read_only=True, allow_null=True)
    started_at = serializers.DateTimeField(read_only=True, allow_null=True)
    ended_at = serializers.DateTimeField(read_only=True, allow_null=True)
    cancelled_at = serializers.DateTimeField(read_only=True, allow_null=True)
    cancel_reason = serializers.CharField(read_only=True, allow_null=True)
    early_end_reason = serializers.CharField(read_only=True, allow_null=True)
    completion_report = serializers.CharField(read_only=True, allow_null=True)
    trip_outcome = serializers.ChoiceField(
        choices=TAXI_TRIP_OUTCOMES, read_only=True, allow_null=True
    )
    reported_amount_minor = AmountMinorField(read_only=True, allow_null=True)
    settled_amount_minor = AmountMinorField(
        read_only=True, allow_null=True, help_text="Mutually agreed fare, not proof of payment."
    )
    driver = AssignedTaxiDriverSerializer(read_only=True, allow_null=True)
    vehicle = AssignedTaxiVehicleSerializer(read_only=True, allow_null=True)


class TaxiInvitationSummarySerializer(serializers.Serializer):
    search_round = serializers.IntegerField(read_only=True)
    agreement_version = serializers.IntegerField(read_only=True)
    expires_at = serializers.DateTimeField(read_only=True)
    amount_minor = AmountMinorField(read_only=True, allow_null=True)


class TaxiOrderSerializer(TaxiOrderSummarySerializer):
    detail = TaxiDetailSerializer(read_only=True)
    executor_profile_id = serializers.UUIDField(read_only=True, allow_null=True)
    active_agreement_version = serializers.IntegerField(read_only=True, allow_null=True)
    active_amount_minor = AmountMinorField(read_only=True, allow_null=True)
    pending_agreement_version = serializers.IntegerField(read_only=True, allow_null=True)
    pending_amount_minor = AmountMinorField(read_only=True, allow_null=True)
    catalog_config_version = serializers.IntegerField(read_only=True, allow_null=True)
    custom_fields = serializers.DictField(read_only=True, allow_null=True)
    currency = serializers.ChoiceField(choices=("TMT",), read_only=True)
    invitation = TaxiInvitationSummarySerializer(read_only=True, allow_null=True)
    available_actions = serializers.ListField(
        child=serializers.ChoiceField(choices=(*ORDER_ACTIONS, *TAXI_ORDER_ACTIONS)),
        read_only=True,
    )


class OrderAgreementLineSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=LineItemKind.choices, read_only=True)
    description = serializers.CharField(read_only=True)
    amount_minor = AmountMinorField(read_only=True)


class OrderAgreementAcceptanceSerializer(serializers.Serializer):
    side = serializers.ChoiceField(choices=AgreementSide.choices, read_only=True)
    accepted_at = serializers.DateTimeField(read_only=True)


class OrderAgreementSnapshotSerializer(serializers.Serializer):
    schema_version = serializers.IntegerField(read_only=True)
    pricing_model = serializers.ChoiceField(choices=PricingModel.choices, read_only=True)
    kind = serializers.ChoiceField(choices=AgreementKind.choices, read_only=True)
    currency = serializers.ChoiceField(choices=("TMT",), read_only=True)
    amount_minor = AmountMinorField(read_only=True)
    work_amount_minor = AmountMinorField(read_only=True, allow_null=True)
    diagnostic_fee_minor = AmountMinorField(read_only=True, allow_null=True)
    scope = serializers.CharField(read_only=True)
    service_kind = serializers.ChoiceField(choices=ServiceKind.choices, read_only=True)
    description = serializers.CharField(read_only=True)
    address = serializers.CharField(read_only=True)
    landmark = serializers.CharField(read_only=True)
    category_id = serializers.UUIDField(read_only=True)
    category_config_id = serializers.UUIDField(read_only=True, allow_null=True)
    city_id = serializers.UUIDField(read_only=True)
    service_area_id = serializers.UUIDField(read_only=True, allow_null=True)
    custom_fields = serializers.DictField(read_only=True)
    scheduled_at = serializers.DateTimeField(read_only=True, allow_null=True)
    scheduled_until = serializers.DateTimeField(read_only=True, allow_null=True)
    cleaning_type = serializers.CharField(read_only=True)
    approximate_area_sq_m = serializers.IntegerField(read_only=True, allow_null=True)
    rooms_count = serializers.IntegerField(read_only=True, allow_null=True)
    additional_tasks = serializers.ListField(child=serializers.CharField(), read_only=True)
    provide_supplies = serializers.BooleanField(read_only=True, allow_null=True)
    line_items = OrderAgreementLineSerializer(many=True, read_only=True)
    diagnostic_report = serializers.CharField(read_only=True, allow_null=True, default=None)


class OrderAgreementSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    kind = serializers.ChoiceField(choices=AgreementKind.choices, read_only=True)
    scope = serializers.CharField(read_only=True)
    currency = serializers.ChoiceField(choices=("TMT",), read_only=True)
    amount_minor = AmountMinorField(read_only=True, allow_null=True)
    snapshot_hash = serializers.CharField(read_only=True)
    snapshot = OrderAgreementSnapshotSerializer(read_only=True)
    line_items = OrderAgreementLineSerializer(many=True, read_only=True)
    acceptances = OrderAgreementAcceptanceSerializer(many=True, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    rejected_at = serializers.DateTimeField(read_only=True, allow_null=True)


class OrderAgreementPageSerializer(serializers.Serializer):
    results = OrderAgreementSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class TaxiAgreementSnapshotSerializer(serializers.Serializer):
    schema_version = serializers.IntegerField(read_only=True)
    pricing_model = serializers.ChoiceField(choices=PricingModel.choices, read_only=True)
    currency = serializers.ChoiceField(choices=("TMT",), read_only=True)
    amount_minor = AmountMinorField(read_only=True)
    pickup = TaxiPointSerializer(read_only=True)
    dropoff = TaxiPointSerializer(read_only=True)
    passenger_count = serializers.IntegerField(read_only=True)
    luggage_count = serializers.IntegerField(read_only=True)
    comment = serializers.CharField(read_only=True)
    note = serializers.CharField(read_only=True)
    category_id = serializers.UUIDField(read_only=True)
    category_config_id = serializers.UUIDField(read_only=True, allow_null=True)
    city_id = serializers.UUIDField(read_only=True)
    service_area_id = serializers.UUIDField(read_only=True, allow_null=True)
    scheduled_at = serializers.DateTimeField(read_only=True, allow_null=True)
    scheduled_until = serializers.DateTimeField(read_only=True, allow_null=True)
    custom_fields = serializers.DictField(read_only=True)


class TaxiAgreementSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    currency = serializers.ChoiceField(choices=("TMT",), read_only=True)
    amount_minor = AmountMinorField(read_only=True)
    snapshot_hash = serializers.CharField(read_only=True)
    snapshot = TaxiAgreementSnapshotSerializer(read_only=True)
    acceptances = OrderAgreementAcceptanceSerializer(many=True, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    rejected_at = serializers.DateTimeField(read_only=True, allow_null=True)


class TaxiAgreementPageSerializer(serializers.Serializer):
    results = TaxiAgreementSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class TaxiOfferSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    executor_profile_id = serializers.UUIDField(read_only=True)
    search_round = serializers.IntegerField(read_only=True)
    agreement_version = serializers.IntegerField(
        read_only=True, help_text="Offer terms revision required when selecting this offer."
    )
    amount_minor = AmountMinorField(read_only=True)
    currency = serializers.ChoiceField(choices=("TMT",), read_only=True)
    eta_seconds = serializers.IntegerField(read_only=True)
    expires_at = serializers.DateTimeField(read_only=True)
    status = serializers.ChoiceField(choices=OfferStatus.choices, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)


class TaxiOfferPageSerializer(serializers.Serializer):
    results = TaxiOfferSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class OrderHistoryEventSerializer(serializers.Serializer):
    event_id = serializers.UUIDField(source="id", read_only=True)
    type = serializers.CharField(read_only=True)
    schema_version = serializers.IntegerField(default=1, read_only=True)
    entity_id = serializers.UUIDField(read_only=True)
    entity_version = serializers.IntegerField(read_only=True)
    occurred_at = serializers.DateTimeField(read_only=True)
    payload = serializers.DictField(read_only=True)


class OrderHistoryPageSerializer(serializers.Serializer):
    results = OrderHistoryEventSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)
