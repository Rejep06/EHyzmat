from collections.abc import Mapping

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from hyzmat.home_services.models import MAX_AMOUNT_MINOR

from . import services
from .models import ClaimStatus


class InsuranceInput(serializers.Serializer):
    def to_internal_value(self, data):
        if isinstance(data, Mapping) and data.keys() - self.fields.keys():
            raise serializers.ValidationError(
                {"non_field_errors": ["Запрос содержит неизвестные поля."]}
            )
        return super().to_internal_value(data)


class PartnerInput(InsuranceInput):
    code = serializers.SlugField(max_length=60)
    display_name = serializers.CharField(max_length=150)
    licence_reference = serializers.CharField(max_length=160)
    synthetic = serializers.BooleanField(default=False)
    reason = serializers.CharField(max_length=500)


class PartnerDetail(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    code = serializers.CharField(read_only=True)
    display_name = serializers.CharField(read_only=True)
    licence_reference = serializers.CharField(read_only=True)
    synthetic = serializers.BooleanField(read_only=True)


class ProductVersionInput(InsuranceInput):
    partner_id = serializers.UUIDField()
    code = serializers.SlugField(max_length=60)
    display_name = serializers.CharField(max_length=150)
    category_id = serializers.UUIDField()
    terms_reference = serializers.CharField(max_length=160)
    risk_codes = serializers.ListField(
        child=serializers.SlugField(max_length=48), allow_empty=False, max_length=40
    )
    required_evidence = serializers.CharField(max_length=1000)
    report_within_seconds = serializers.IntegerField(min_value=1, max_value=2**31 - 1)
    appeal_within_seconds = serializers.IntegerField(
        min_value=1, max_value=2**31 - 1, allow_null=True, default=None
    )
    policy_duration_seconds = serializers.IntegerField(min_value=1, max_value=2**31 - 1)
    limit_minor = serializers.IntegerField(
        min_value=1, max_value=MAX_AMOUNT_MINOR, allow_null=True, default=None
    )
    valid_from = serializers.DateTimeField()
    valid_until = serializers.DateTimeField()
    reason = serializers.CharField(max_length=500)

    def validate(self, attrs):
        if attrs["valid_from"] >= attrs["valid_until"]:
            raise serializers.ValidationError({"valid_until": "Укажите дату после начала."})
        if len(set(attrs["risk_codes"])) != len(attrs["risk_codes"]):
            raise serializers.ValidationError({"risk_codes": "Коды рисков должны быть уникальны."})
        return attrs


class ProductVersionDetail(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    partner = PartnerDetail(read_only=True)
    code = serializers.CharField(read_only=True)
    display_name = serializers.CharField(read_only=True)
    category_id = serializers.UUIDField(read_only=True)
    terms_reference = serializers.CharField(read_only=True)
    risk_codes = serializers.ListField(child=serializers.CharField(), read_only=True)
    required_evidence = serializers.CharField(read_only=True)
    report_within_seconds = serializers.IntegerField(read_only=True)
    appeal_within_seconds = serializers.IntegerField(read_only=True, allow_null=True)
    policy_duration_seconds = serializers.IntegerField(read_only=True)
    limit_minor = serializers.IntegerField(read_only=True, allow_null=True)
    valid_from = serializers.DateTimeField(read_only=True)
    valid_until = serializers.DateTimeField(read_only=True)
    version = serializers.IntegerField(read_only=True)


class InsuranceProductPage(serializers.Serializer):
    results = ProductVersionDetail(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class PolicyRequest(InsuranceInput):
    product_id = serializers.UUIDField()


class PolicyImport(InsuranceInput):
    order_id = serializers.UUIDField()
    product_id = serializers.UUIDField()
    insured_id = serializers.UUIDField()
    beneficiary_id = serializers.UUIDField()
    external_reference = serializers.CharField(max_length=160)
    terms_version = serializers.IntegerField(min_value=1, max_value=2**31 - 1)
    issued_at = serializers.DateTimeField()
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    risk_starts_at = serializers.DateTimeField()
    evidence_id = serializers.UUIDField()
    reason = serializers.CharField(max_length=500)


class InsurancePolicyDetail(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    external_reference = serializers.CharField(read_only=True)
    product = ProductVersionDetail(read_only=True)
    issued_at = serializers.DateTimeField(read_only=True)
    starts_at = serializers.DateTimeField(read_only=True)
    ends_at = serializers.DateTimeField(read_only=True)
    version = serializers.IntegerField(read_only=True)


class InsurancePolicyPage(serializers.Serializer):
    results = InsurancePolicyDetail(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class CoverageInput(InsuranceInput):
    policy_id = serializers.UUIDField()


class CoverageConfirmation(CoverageInput):
    terms_version = serializers.IntegerField(min_value=1, max_value=2**31 - 1)
    risk_starts_at = serializers.DateTimeField()
    risk_ends_at = serializers.DateTimeField()
    evidence_id = serializers.UUIDField()
    reason = serializers.CharField(max_length=500)


COVERAGE_STATES = ("NOT_CONFIRMED", "PENDING", "CONFIRMED", "HISTORICAL", "TEST_ONLY")


class CoverageDetail(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    order_id = serializers.UUIDField(read_only=True)
    policy_id = serializers.UUIDField(read_only=True)
    terms_version = serializers.IntegerField(read_only=True)
    risk_starts_at = serializers.DateTimeField(read_only=True)
    risk_ends_at = serializers.DateTimeField(read_only=True)
    state = serializers.SerializerMethodField()
    version = serializers.IntegerField(read_only=True)

    @extend_schema_field(serializers.ChoiceField(choices=COVERAGE_STATES))
    def get_state(self, obj) -> str:
        return services.coverage_state(obj, self.context.get("coverage_context"))


class OrderCoveragePage(serializers.Serializer):
    results = CoverageDetail(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)
    status = serializers.ChoiceField(choices=COVERAGE_STATES, read_only=True)


class ProtectionClaimInput(InsuranceInput):
    coverage_id = serializers.UUIDField()
    complaint_id = serializers.UUIDField(required=False)
    risk_code = serializers.SlugField(max_length=48)
    occurred_at = serializers.DateTimeField()
    statement = serializers.CharField(max_length=4000)


class ClaimAppealInput(InsuranceInput):
    statement = serializers.CharField(max_length=4000)


class ClaimReferralInput(InsuranceInput):
    evidence_id = serializers.UUIDField(required=False)
    external_reference = serializers.CharField(max_length=160, required=False)
    referred_at = serializers.DateTimeField(required=False)
    reason = serializers.CharField(max_length=500)

    def validate(self, attrs):
        expected = {"evidence_id", "external_reference", "referred_at"}
        if set(attrs) & expected and not expected <= set(attrs):
            raise serializers.ValidationError(
                {"evidence_id": "Укажите документ, дату и внешний номер передачи."}
            )
        return attrs


class ClaimDecisionInput(InsuranceInput):
    evidence_id = serializers.UUIDField()
    decision_reference = serializers.CharField(max_length=160)
    approved = serializers.BooleanField()
    decided_at = serializers.DateTimeField()
    reason = serializers.CharField(max_length=500)


class ClaimPayoutInput(InsuranceInput):
    evidence_id = serializers.UUIDField()
    external_reference = serializers.CharField(max_length=160)
    amount_minor = serializers.IntegerField(min_value=1, max_value=MAX_AMOUNT_MINOR)
    paid_at = serializers.DateTimeField()
    reason = serializers.CharField(max_length=500)


class ClaimDecisionDetail(serializers.Serializer):
    sequence = serializers.IntegerField(read_only=True)
    approved = serializers.BooleanField(read_only=True)
    decided_at = serializers.DateTimeField(read_only=True)
    reason = serializers.CharField(read_only=True)
    decision_reference = serializers.CharField(read_only=True)


class ClaimPayoutDetail(serializers.Serializer):
    amount_minor = serializers.IntegerField(read_only=True)
    currency = serializers.CharField(read_only=True)
    paid_at = serializers.DateTimeField(read_only=True)
    external_reference = serializers.CharField(read_only=True)


class ClaimSummary(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    coverage_id = serializers.UUIDField(read_only=True)
    complaint_id = serializers.UUIDField(read_only=True, allow_null=True)
    order_id = serializers.UUIDField(source="coverage.order_id", read_only=True)
    risk_code = serializers.CharField(source="incident.risk_code", read_only=True)
    occurred_at = serializers.DateTimeField(source="incident.occurred_at", read_only=True)
    status = serializers.ChoiceField(choices=ClaimStatus.choices, read_only=True)
    recorded_at = serializers.DateTimeField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    synthetic = serializers.BooleanField(source="coverage.policy.partner.synthetic", read_only=True)


class ClaimDetail(ClaimSummary):
    statement = serializers.CharField(read_only=True)
    referral_reference = serializers.CharField(
        source="referral.external_reference", read_only=True, allow_null=True
    )
    decisions = ClaimDecisionDetail(many=True, read_only=True)
    payout = ClaimPayoutDetail(read_only=True, allow_null=True)
    appeal_statement = serializers.CharField(
        source="appeal.statement", read_only=True, allow_null=True
    )


class AdminClaimDetail(ClaimDetail):
    claimant_id = serializers.UUIDField(read_only=True)
    partner_id = serializers.UUIDField(source="coverage.policy.partner_id", read_only=True)


class InsuranceClaimPage(serializers.Serializer):
    results = ClaimSummary(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)
