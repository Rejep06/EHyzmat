from datetime import timedelta

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from hyzmat.catalog.models import Workflow
from hyzmat.home_services.models import MAX_AMOUNT_MINOR, AgreementKind, OrderAgreement

from .models import OrderStatus
from .serializers import AmountMinorField, OrderInputSerializer

OPERATIONAL_WORKFLOWS = (Workflow.HOME_SERVICE, Workflow.TAXI, Workflow.DELIVERY)


class AdminOrderFilterSerializer(OrderInputSerializer):
    workflow = serializers.ChoiceField(choices=OPERATIONAL_WORKFLOWS, required=False)
    region_id = serializers.UUIDField(required=False)
    category_id = serializers.UUIDField(required=False)
    status = serializers.ChoiceField(choices=OrderStatus.choices, required=False)
    updated_from = serializers.DateTimeField(required=False)
    updated_to = serializers.DateTimeField(required=False)
    cursor = serializers.CharField(required=False, max_length=4096)
    limit = serializers.IntegerField(required=False, min_value=1, max_value=100)

    def validate(self, data):
        start, end = data.get("updated_from"), data.get("updated_to")
        if (
            start is not None
            and end is not None
            and not timedelta() < end - start <= timedelta(days=366)
        ):
            raise serializers.ValidationError("Укажите интервал до 366 дней.")
        return data


class AdminOrderRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    workflow = serializers.ChoiceField(choices=OPERATIONAL_WORKFLOWS)
    status = serializers.ChoiceField(choices=OrderStatus.choices)
    version = serializers.IntegerField(source="status_version")
    region_id = serializers.UUIDField(source="city.region_id")
    category_id = serializers.UUIDField()
    assigned = serializers.BooleanField()
    updated_at = serializers.DateTimeField()


class AdminOrderPageSerializer(serializers.Serializer):
    results = AdminOrderRowSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class AdminOrderEventSerializer(serializers.Serializer):
    type = serializers.CharField()
    order_version = serializers.IntegerField()
    entity_version = serializers.IntegerField()
    occurred_at = serializers.DateTimeField()


class AdminOrderEventPageSerializer(serializers.Serializer):
    results = AdminOrderEventSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class AdminOrderTermSerializer(serializers.Serializer):
    version = serializers.IntegerField()
    kind = serializers.CharField()
    amount_minor = AmountMinorField()
    return_amount_minor = AmountMinorField(allow_null=True)
    diagnostic_fee_minor = serializers.SerializerMethodField()
    work_amount_minor = serializers.SerializerMethodField()
    currency = serializers.ChoiceField(choices=("TMT",))
    created_at = serializers.DateTimeField()
    rejected_at = serializers.DateTimeField(allow_null=True)

    @extend_schema_field(AmountMinorField(allow_null=True))
    def get_diagnostic_fee_minor(self, term):
        if not isinstance(term, OrderAgreement):
            return None
        if term.kind == AgreementKind.DIAGNOSTIC_VISIT:
            return term.amount_minor
        value = (
            term.snapshot.get("diagnostic_fee_minor") if isinstance(term.snapshot, dict) else None
        )
        return value if type(value) is int and 0 <= value <= MAX_AMOUNT_MINOR else None

    @extend_schema_field(AmountMinorField(allow_null=True))
    def get_work_amount_minor(self, term):
        if isinstance(term, OrderAgreement) and term.kind == AgreementKind.WORK:
            return term.amount_minor
        return None


class AdminOrderTermPageSerializer(serializers.Serializer):
    results = AdminOrderTermSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class AdminOrderAssignmentSerializer(serializers.Serializer):
    assigned_at = serializers.DateTimeField()
    executing = serializers.BooleanField(source="is_executing")


class AdminOrderEscalationSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    case_id = serializers.UUIDField(source="target_id")
    created_at = serializers.DateTimeField()


class AdminOrderDetailSerializer(AdminOrderRowSerializer):
    public_number = serializers.CharField()
    phase = serializers.CharField(allow_null=True)
    outcome = serializers.CharField(allow_null=True)
    service_kind = serializers.CharField(allow_null=True)
    passenger_count = serializers.IntegerField(allow_null=True)
    road_eta_seconds = serializers.IntegerField(allow_null=True)
    scheduled_at = serializers.DateTimeField(allow_null=True)
    scheduled_until = serializers.DateTimeField(allow_null=True)
    active_agreement_version = serializers.IntegerField(allow_null=True)
    pending_agreement_version = serializers.IntegerField(allow_null=True)
    assignment = AdminOrderAssignmentSerializer(allow_null=True)
    latest_events = AdminOrderEventSerializer(many=True)
    latest_terms = AdminOrderTermSerializer(many=True)
    escalations = AdminOrderEscalationSerializer(many=True)
    available_actions = serializers.ListField(
        child=serializers.ChoiceField(choices=("ESCALATE", "READ_CONTACTS", "READ_TRACKING"))
    )


class AdminOrderCaseReasonSerializer(OrderInputSerializer):
    case_id = serializers.UUIDField(help_text="Complaint ID for this order.")
    reason = serializers.CharField(min_length=1, max_length=500)


class AdminOrderProtectedReadSerializer(AdminOrderCaseReasonSerializer):
    purpose = serializers.ChoiceField(choices=("CASE_REVIEW", "SAFETY_REVIEW"))


class AdminOrderContactSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=("CLIENT", "EXECUTOR", "SENDER", "RECIPIENT"))
    phone = serializers.CharField()


class AdminOrderContactsSerializer(serializers.Serializer):
    contacts = AdminOrderContactSerializer(many=True)


class AdminOrderPositionSerializer(serializers.Serializer):
    latitude = serializers.FloatField()
    longitude = serializers.FloatField()
    accuracy_m = serializers.FloatField()
    captured_at = serializers.DateTimeField()
    received_at = serializers.DateTimeField()
    fresh = serializers.BooleanField()


class AdminOrderTrackingSerializer(serializers.Serializer):
    position = AdminOrderPositionSerializer(allow_null=True)
