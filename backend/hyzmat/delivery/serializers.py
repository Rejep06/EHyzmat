from collections.abc import Mapping

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from hyzmat.catalog.models import AssignmentMode, PricingModel, Workflow
from hyzmat.orders import serializers as orders

from .models import (
    DeliveryAgreementKind,
    DeliveryContactChannel,
    DeliveryContactResult,
    DeliveryIncidentKind,
    DeliveryOutcome,
    DeliveryPayer,
    DeliveryPhase,
)
from .proof_models import AlternativeReason, AlternativeStatus, ProofMethod, ProofStage

DELIVERY_WORKFLOW = (Workflow.DELIVERY,)
DELIVERY_ACTIONS = (
    "publish",
    "accept",
    "decline",
    "cancel",
    "reopen-search",
    "en-route",
    "arrive",
    "amend-agreement",
    "accept-agreement",
    "reject-agreement",
    "proof-codes",
    "pickup-proof",
    "handover-proof",
    "return-proof",
    "alternative-proofs",
    "in-transit",
    "contact-attempts",
    "recipient-unavailable",
    "return-request",
    "incidents",
)


class DeliveryContactInputSerializer(orders.OrderInputSerializer):
    phone = serializers.CharField(max_length=40)
    name = serializers.CharField(max_length=100, required=False, allow_blank=True)


class DeliveryParcelInputSerializer(orders.OrderInputSerializer):
    content_code = serializers.SlugField(
        max_length=64, help_text="Content code allowed by the current approved delivery policy."
    )
    description = serializers.CharField(max_length=500)
    weight_grams = orders.StrictOrderIntegerField(min_value=1)
    length_cm = orders.StrictOrderIntegerField(min_value=1)
    width_cm = orders.StrictOrderIntegerField(min_value=1)
    height_cm = orders.StrictOrderIntegerField(min_value=1)
    fragile = serializers.BooleanField(required=False, default=False)
    declared_value_minor = orders.AmountMinorField(required=False, allow_null=True)


class DeliveryOrderDetailInputSerializer(orders.OrderInputSerializer):
    pickup = orders.TaxiPointInputSerializer()
    dropoff = orders.TaxiPointInputSerializer()
    sender = DeliveryContactInputSerializer()
    recipient = DeliveryContactInputSerializer()
    recipient_contact_acknowledged = serializers.BooleanField(
        help_text=(
            "Confirm the recipient has been informed that their contact details are shared "
            "with the assigned courier for arranging this delivery and its handover. "
            "The recipient does not need an account."
        )
    )
    parcel = DeliveryParcelInputSerializer()
    comment = serializers.CharField(max_length=800, required=False, allow_blank=True)


class DeliveryInitialTermsSerializer(orders.OrderInputSerializer):
    amount_minor = orders.AmountMinorField(help_text="Proposed delivery fee in minor TMT units.")
    currency = serializers.ChoiceField(choices=("TMT",), required=False)
    payer = serializers.ChoiceField(
        choices=DeliveryPayer.choices, help_text="Party that pays the courier directly."
    )


class CreateDeliveryOrderSerializer(orders.OrderInputSerializer):
    workflow = serializers.ChoiceField(choices=DELIVERY_WORKFLOW)
    category_id = serializers.UUIDField()
    city_id = serializers.UUIDField()
    service_area_id = serializers.UUIDField(required=False, allow_null=True)
    assignment_mode = serializers.ChoiceField(
        choices=orders.ORDER_ASSIGNMENT_MODES, default=AssignmentMode.FIRST_AVAILABLE
    )
    pricing_model = serializers.ChoiceField(
        choices=orders.TAXI_PRICING_MODELS, default=PricingModel.FIXED
    )
    scheduled_at = orders.OrderScheduleField(required=False, allow_null=True)
    scheduled_until = orders.OrderScheduleField(required=False, allow_null=True)
    detail = DeliveryOrderDetailInputSerializer()
    terms = DeliveryInitialTermsSerializer()
    custom_fields = serializers.DictField(required=False, default=dict)


class DeliveryAmendAgreementSerializer(orders.OrderInputSerializer):
    dropoff = orders.TaxiPointInputSerializer(required=False)
    recipient = DeliveryContactInputSerializer(required=False)
    recipient_contact_acknowledged = serializers.BooleanField(
        required=False,
        help_text="Confirm the replacement recipient has been told how their contact will be used.",
    )
    amount_minor = orders.AmountMinorField(required=False)
    payer = serializers.ChoiceField(choices=DeliveryPayer.choices, required=False)
    note = serializers.CharField(max_length=800, required=False, allow_blank=True)


class DeliveryContactSerializer(serializers.Serializer):
    name = serializers.CharField(read_only=True)
    phone = serializers.CharField(read_only=True)


class DeliveryParcelSerializer(serializers.Serializer):
    content_code = serializers.CharField(read_only=True)
    description = serializers.CharField(read_only=True, allow_null=True)
    weight_grams = serializers.IntegerField(read_only=True)
    length_cm = serializers.IntegerField(read_only=True)
    width_cm = serializers.IntegerField(read_only=True)
    height_cm = serializers.IntegerField(read_only=True)
    fragile = serializers.BooleanField(read_only=True)
    declared_value_minor = orders.AmountMinorField(read_only=True, allow_null=True)


class DeliveryOrderSummarySerializer(orders.OrderSummarySerializer):
    workflow = serializers.ChoiceField(choices=DELIVERY_WORKFLOW, read_only=True)
    delivery_phase = serializers.SerializerMethodField()

    @extend_schema_field(serializers.ChoiceField(choices=DeliveryPhase.choices))
    def get_delivery_phase(self, order) -> str:
        return order["detail"]["phase"] if isinstance(order, Mapping) else order.delivery.phase


class DeliveryOrderListItemSerializer(orders.OrderListItemSerializer):
    def to_representation(self, order):
        if order.workflow == Workflow.DELIVERY:
            return DeliveryOrderSummarySerializer(order, context=self.context).data
        return super().to_representation(order)


class DeliveryMixedOrderPageSerializer(serializers.Serializer):
    results = orders.AnyOrderVariant(
        "DeliveryOrderSummaryVariant",
        [
            orders.OrderSummarySerializer,
            orders.TaxiOrderSummarySerializer,
            DeliveryOrderSummarySerializer,
        ],
        many=True,
    )
    next_cursor = serializers.CharField(allow_null=True)


class DeliveryDetailSerializer(serializers.Serializer):
    phase = serializers.ChoiceField(choices=DeliveryPhase.choices, read_only=True)
    outcome = serializers.ChoiceField(
        choices=DeliveryOutcome.choices, read_only=True, allow_null=True
    )
    pickup = orders.TaxiPointSerializer(read_only=True, allow_null=True)
    dropoff = orders.TaxiPointSerializer(read_only=True, allow_null=True)
    pickup_area = orders.TaxiRouteAreaSerializer(read_only=True, allow_null=True)
    dropoff_area = orders.TaxiRouteAreaSerializer(read_only=True, allow_null=True)
    sender = DeliveryContactSerializer(read_only=True, allow_null=True)
    recipient = DeliveryContactSerializer(read_only=True, allow_null=True)
    parcel = DeliveryParcelSerializer(read_only=True)
    comment = serializers.CharField(read_only=True, allow_null=True)
    en_route_at = serializers.DateTimeField(read_only=True, allow_null=True)
    arrived_at = serializers.DateTimeField(read_only=True, allow_null=True)
    picked_up_at = serializers.DateTimeField(read_only=True, allow_null=True)
    in_transit_at = serializers.DateTimeField(read_only=True, allow_null=True)
    waiting_since = serializers.DateTimeField(read_only=True, allow_null=True)
    recipient_unavailable_at = serializers.DateTimeField(read_only=True, allow_null=True)
    recipient_unavailable_reason = serializers.CharField(read_only=True, allow_null=True)
    returning_at = serializers.DateTimeField(read_only=True, allow_null=True)
    ended_at = serializers.DateTimeField(read_only=True, allow_null=True)
    cancelled_at = serializers.DateTimeField(read_only=True, allow_null=True)
    cancel_reason = serializers.CharField(read_only=True, allow_null=True)
    proof_stage = serializers.ChoiceField(
        choices=ProofStage.choices, read_only=True, allow_null=True
    )


class DeliveryOrderSerializer(DeliveryOrderSummarySerializer):
    detail = DeliveryDetailSerializer(read_only=True)
    executor_profile_id = serializers.UUIDField(read_only=True, allow_null=True)
    active_agreement_version = serializers.IntegerField(read_only=True, allow_null=True)
    active_amount_minor = orders.AmountMinorField(read_only=True, allow_null=True)
    pending_agreement_version = serializers.IntegerField(read_only=True, allow_null=True)
    pending_amount_minor = orders.AmountMinorField(read_only=True, allow_null=True)
    payer = serializers.ChoiceField(choices=DeliveryPayer.choices, read_only=True, allow_null=True)
    return_amount_minor = orders.AmountMinorField(read_only=True, allow_null=True)
    return_payer = serializers.ChoiceField(
        choices=DeliveryPayer.choices, read_only=True, allow_null=True
    )
    catalog_config_version = serializers.IntegerField(read_only=True, allow_null=True)
    custom_fields = serializers.DictField(read_only=True, allow_null=True)
    currency = serializers.ChoiceField(choices=("TMT",), read_only=True)
    invitation = orders.TaxiInvitationSummarySerializer(read_only=True, allow_null=True)
    available_actions = serializers.ListField(
        child=serializers.ChoiceField(choices=DELIVERY_ACTIONS), read_only=True
    )


class DeliveryAgreementSnapshotSerializer(serializers.Serializer):
    schema_version = serializers.IntegerField(read_only=True)
    kind = serializers.ChoiceField(choices=DeliveryAgreementKind.choices, read_only=True)
    amount_minor = orders.AmountMinorField(read_only=True)
    currency = serializers.ChoiceField(choices=("TMT",), read_only=True)
    payer = serializers.ChoiceField(choices=DeliveryPayer.choices, read_only=True)
    return_amount_minor = orders.AmountMinorField(read_only=True, allow_null=True)
    return_payer = serializers.ChoiceField(
        choices=DeliveryPayer.choices, read_only=True, allow_null=True
    )
    return_reason = serializers.CharField(read_only=True, allow_null=True)
    return_target = orders.TaxiPointSerializer(read_only=True, allow_null=True)
    pickup = orders.TaxiPointSerializer(read_only=True, allow_null=True)
    dropoff = orders.TaxiPointSerializer(read_only=True, allow_null=True)
    sender = DeliveryContactSerializer(read_only=True, allow_null=True)
    recipient = DeliveryContactSerializer(read_only=True, allow_null=True)
    parcel = DeliveryParcelSerializer(read_only=True)
    comment = serializers.CharField(read_only=True, allow_null=True)
    note = serializers.CharField(read_only=True, allow_null=True)
    policy_version = serializers.IntegerField(read_only=True)
    policy_id = serializers.UUIDField(read_only=True)
    category_id = serializers.UUIDField(read_only=True)
    category_config_id = serializers.UUIDField(read_only=True, allow_null=True)
    city_id = serializers.UUIDField(read_only=True)
    service_area_id = serializers.UUIDField(read_only=True, allow_null=True)
    scheduled_at = serializers.DateTimeField(read_only=True, allow_null=True)
    scheduled_until = serializers.DateTimeField(read_only=True, allow_null=True)
    custom_fields = serializers.DictField(read_only=True, allow_null=True)


class DeliveryAgreementSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    kind = serializers.ChoiceField(choices=DeliveryAgreementKind.choices, read_only=True)
    amount_minor = orders.AmountMinorField(read_only=True)
    currency = serializers.ChoiceField(choices=("TMT",), read_only=True)
    snapshot_hash = serializers.CharField(read_only=True, allow_null=True)
    snapshot = DeliveryAgreementSnapshotSerializer(read_only=True)
    acceptances = orders.OrderAgreementAcceptanceSerializer(many=True, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    rejected_at = serializers.DateTimeField(read_only=True, allow_null=True)

    def to_representation(self, agreement):
        from .projections import agreement_projection

        return super().to_representation(
            agreement_projection(agreement, self.context["request"].user)
        )


class DeliveryAgreementPageSerializer(serializers.Serializer):
    results = DeliveryAgreementSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class DeliveryIssueCodeSerializer(orders.OrderInputSerializer):
    stage = serializers.ChoiceField(choices=ProofStage.choices)


class DeliveryIssuedCodeSerializer(orders.OrderCommandReceiptSerializer):
    challenge_id = serializers.UUIDField(read_only=True, allow_null=True)
    expires_at = serializers.DateTimeField(read_only=True, allow_null=True)
    code = serializers.CharField(
        read_only=True,
        allow_null=True,
        help_text=(
            "One-time code returned only to the order sender on the initial successful request. "
            "For HANDOVER, share it privately with the recipient so they can confirm physical "
            "receipt to the courier. A retried request has no code."
        ),
    )


class DeliveryProofCodeField(serializers.RegexField):
    def to_internal_value(self, data):
        if not isinstance(data, str):
            self.fail("invalid")
        return super().to_internal_value(data)


class DeliverySubmitCodeSerializer(orders.OrderInputSerializer):
    challenge_id = serializers.UUIDField()
    code = DeliveryProofCodeField(
        r"\A[0-9]{8}\Z", min_length=8, max_length=8, trim_whitespace=False, write_only=True
    )


class DeliveryActiveChallengeSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    stage = serializers.ChoiceField(choices=ProofStage.choices, read_only=True)
    expires_at = serializers.DateTimeField(read_only=True)
    issued_at = serializers.DateTimeField(read_only=True)


class DeliveryActiveChallengePageSerializer(serializers.Serializer):
    results = DeliveryActiveChallengeSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class DeliveryAlternativeInputSerializer(orders.OrderInputSerializer):
    stage = serializers.ChoiceField(choices=ProofStage.choices)
    reason = serializers.ChoiceField(choices=AlternativeReason.choices)
    evidence = serializers.CharField(
        max_length=2000,
        help_text="Describe the handover evidence and omit personal documents and contacts.",
    )


class DeliveryAlternativeReviewSerializer(orders.OrderInputSerializer):
    approve = serializers.BooleanField()
    review_note = serializers.CharField(max_length=1000)


class DeliveryAlternativeSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    stage = serializers.ChoiceField(choices=ProofStage.choices, read_only=True)
    agreement_version = serializers.IntegerField(read_only=True)
    reason = serializers.ChoiceField(choices=AlternativeReason.choices, read_only=True)
    evidence = serializers.CharField(read_only=True)
    status = serializers.ChoiceField(choices=AlternativeStatus.choices, read_only=True)
    requested_at = serializers.DateTimeField(read_only=True)
    reviewed_at = serializers.DateTimeField(read_only=True, allow_null=True)
    review_note = serializers.CharField(read_only=True, allow_null=True)

    def to_representation(self, alternative):
        data = super().to_representation(alternative)
        actor = self.context["request"].user
        if alternative.assignment.executor_id == actor.pk and alternative.assignment.released_at:
            data["review_note"] = None
        return data


class DeliveryAlternativePageSerializer(serializers.Serializer):
    results = DeliveryAlternativeSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class DeliveryConfirmationSerializer(serializers.Serializer):
    stage = serializers.ChoiceField(choices=ProofStage.choices, read_only=True)
    method = serializers.ChoiceField(choices=ProofMethod.choices, read_only=True)
    agreement_version = serializers.IntegerField(read_only=True)
    confirmed_at = serializers.DateTimeField(read_only=True)


class DeliveryConfirmationPageSerializer(serializers.Serializer):
    results = DeliveryConfirmationSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class DeliveryContactAttemptInputSerializer(orders.OrderInputSerializer):
    channel = serializers.ChoiceField(choices=DeliveryContactChannel.choices)
    result = serializers.ChoiceField(choices=DeliveryContactResult.choices)
    note = serializers.CharField(max_length=800, required=False, allow_blank=True)


class DeliveryContactAttemptSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    channel = serializers.ChoiceField(choices=DeliveryContactChannel.choices, read_only=True)
    result = serializers.ChoiceField(choices=DeliveryContactResult.choices, read_only=True)
    note = serializers.CharField(read_only=True)
    agreement_version = serializers.IntegerField(source="agreement.version", read_only=True)
    occurred_at = serializers.DateTimeField(read_only=True)


class DeliveryContactAttemptPageSerializer(serializers.Serializer):
    results = DeliveryContactAttemptSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class DeliveryUnavailableSerializer(orders.OrderInputSerializer):
    reason = serializers.CharField(max_length=800)


class DeliveryReturnRequestSerializer(DeliveryUnavailableSerializer):
    return_amount_minor = orders.AmountMinorField(required=False, default=0)


class DeliveryIncidentInputSerializer(orders.OrderInputSerializer):
    kind = serializers.ChoiceField(choices=DeliveryIncidentKind.choices)
    description = serializers.CharField(max_length=1000)


class DeliveryIncidentSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    kind = serializers.ChoiceField(choices=DeliveryIncidentKind.choices, read_only=True)
    description = serializers.CharField(read_only=True)
    phase = serializers.ChoiceField(choices=DeliveryPhase.choices, read_only=True)
    agreement_version = serializers.IntegerField(source="agreement.version", read_only=True)
    occurred_at = serializers.DateTimeField(read_only=True)


class DeliveryIncidentPageSerializer(serializers.Serializer):
    results = DeliveryIncidentSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)
