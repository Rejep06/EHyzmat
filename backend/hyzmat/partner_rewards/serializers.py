from collections.abc import Mapping
from datetime import timedelta

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from .models import MAX_BASIS_POINTS, MAX_DIRECT_AMOUNT


class StrictInput(serializers.Serializer):
    def to_internal_value(self, data):
        if isinstance(data, Mapping) and data.keys() - self.fields.keys():
            raise serializers.ValidationError(
                {"non_field_errors": ["Запрос содержит неизвестные поля."]}
            )
        return super().to_internal_value(data)


class RewardReasonInput(StrictInput):
    reason = serializers.CharField(min_length=3, max_length=500)


class RewardWeightInput(StrictInput):
    category_id = serializers.UUIDField()
    revenue_weight_bps = serializers.IntegerField(min_value=1, max_value=MAX_BASIS_POINTS)
    reward_rate_bps = serializers.IntegerField(min_value=0, max_value=MAX_BASIS_POINTS)


class RewardRuleInput(RewardReasonInput):
    effective_at = serializers.DateTimeField()
    terms_reference = serializers.CharField(min_length=3, max_length=300)
    weights = RewardWeightInput(many=True, min_length=1, max_length=100)


class RewardRuleDetail(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    basis = serializers.CharField(read_only=True)
    effective_at = serializers.DateTimeField(read_only=True)
    terms_reference = serializers.CharField(read_only=True)
    approved_at = serializers.DateTimeField(read_only=True, allow_null=True)
    approved_by_id = serializers.UUIDField(read_only=True, allow_null=True)
    created_at = serializers.DateTimeField(read_only=True)
    weights = RewardWeightInput(many=True, read_only=True)


class RewardRulePage(serializers.Serializer):
    results = RewardRuleDetail(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class RewardCalculationQuery(StrictInput):
    payment_id = serializers.UUIDField()
    refund_id = serializers.UUIDField(required=False)


class RewardCalculationInput(RewardCalculationQuery, RewardReasonInput):
    rule_id = serializers.UUIDField()
    preview_hash = serializers.RegexField(r"\A[0-9a-f]{64}\Z")


class RewardCalculationLine(serializers.Serializer):
    category_id = serializers.UUIDField(read_only=True)
    weight_bps = serializers.IntegerField(read_only=True)
    reward_rate_bps = serializers.IntegerField(read_only=True)
    amount_minor = serializers.IntegerField(read_only=True)
    manager_grant_id = serializers.UUIDField(read_only=True, allow_null=True)
    manager_id = serializers.UUIDField(read_only=True, allow_null=True)
    reward_minor = serializers.IntegerField(read_only=True)


class RewardCalculationPreview(serializers.Serializer):
    payment_id = serializers.UUIDField(read_only=True)
    refund_id = serializers.UUIDField(read_only=True, allow_null=True)
    rule_id = serializers.UUIDField(read_only=True)
    net_before_minor = serializers.IntegerField(read_only=True)
    net_after_minor = serializers.IntegerField(read_only=True)
    occurred_at = serializers.DateTimeField(read_only=True)
    is_test = serializers.BooleanField(read_only=True)
    preview_hash = serializers.CharField(read_only=True)
    lines = RewardCalculationLine(many=True, read_only=True)


class RewardCalculationDetail(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    payment_id = serializers.UUIDField(read_only=True)
    refund_id = serializers.UUIDField(read_only=True, allow_null=True)
    original_id = serializers.UUIDField(read_only=True, allow_null=True)
    rule_id = serializers.UUIDField(read_only=True)
    net_before_minor = serializers.IntegerField(read_only=True)
    net_after_minor = serializers.IntegerField(read_only=True)
    refund_amount_minor = serializers.IntegerField(read_only=True)
    occurred_at = serializers.DateTimeField(read_only=True)
    is_test = serializers.BooleanField(read_only=True)
    lines = serializers.SerializerMethodField()

    @extend_schema_field(RewardCalculationLine(many=True))
    def get_lines(self, calculation):
        data = []
        for row in calculation.allocations.all():
            reward = getattr(row, "reward", None)
            data.append(
                {
                    "category_id": row.category_id,
                    "weight_bps": row.weight_bps,
                    "reward_rate_bps": row.reward_rate_bps,
                    "amount_minor": row.amount_minor,
                    "manager_id": row.manager_grant.user_id if row.manager_grant else None,
                    "manager_grant_id": row.manager_grant_id,
                    "reward_minor": reward.amount_minor if reward else 0,
                }
            )
        return RewardCalculationLine(data, many=True).data


class RewardCalculationPage(serializers.Serializer):
    results = RewardCalculationDetail(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class SyntheticRewardQuery(serializers.Serializer):
    synthetic_only = serializers.BooleanField(default=False)


class RewardAccrualQuery(SyntheticRewardQuery):
    category_id = serializers.UUIDField(required=False)


class RewardAccrualDetail(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    calculation_id = serializers.UUIDField(read_only=True, source="allocation.calculation_id")
    category_id = serializers.UUIDField(read_only=True, source="allocation.category_id")
    manager_id = serializers.UUIDField(read_only=True)
    amount_minor = serializers.IntegerField(read_only=True)
    occurred_at = serializers.DateTimeField(
        read_only=True, source="allocation.calculation.occurred_at"
    )
    is_test = serializers.BooleanField(read_only=True, source="allocation.calculation.is_test")
    settled = serializers.BooleanField(read_only=True)


class RewardAccrualPage(serializers.Serializer):
    results = RewardAccrualDetail(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class RewardSettlementInput(RewardReasonInput):
    accrual_ids = serializers.ListField(child=serializers.UUIDField(), min_length=1, max_length=100)
    external_reference = serializers.CharField(min_length=3, max_length=160)
    document_reference = serializers.CharField(min_length=3, max_length=300)
    confirmed_at = serializers.DateTimeField()
    amount_minor = serializers.IntegerField(min_value=1, max_value=(1 << 63) - 1)

    def validate_accrual_ids(self, value):
        if len(value) != len(set(value)):
            raise serializers.ValidationError("Начисления не должны повторяться.")
        return value


class RewardSettlementDetail(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    manager_id = serializers.UUIDField(read_only=True)
    category_id = serializers.UUIDField(read_only=True)
    external_reference = serializers.CharField(read_only=True)
    document_reference = serializers.CharField(read_only=True)
    confirmed_at = serializers.DateTimeField(read_only=True)
    amount_minor = serializers.IntegerField(read_only=True)
    is_test = serializers.BooleanField(read_only=True)
    recorded_by_id = serializers.UUIDField(read_only=True)


class RewardSettlementPage(serializers.Serializer):
    results = RewardSettlementDetail(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class ServicePaymentReportInput(StrictInput):
    amount_minor = serializers.IntegerField(min_value=1, max_value=MAX_DIRECT_AMOUNT)


class ServicePaymentReportDetail(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    order_id = serializers.UUIDField(read_only=True)
    amount_minor = serializers.IntegerField(read_only=True)
    reported_at = serializers.DateTimeField(read_only=True)
    bank_verified = serializers.BooleanField(read_only=True, default=False)


class FinanceReportQuery(SyntheticRewardQuery):
    start_at = serializers.DateTimeField()
    end_at = serializers.DateTimeField()
    region_id = serializers.UUIDField(required=False)
    category_id = serializers.UUIDField(required=False)

    def validate(self, attrs):
        if not timedelta(0) < attrs["end_at"] - attrs["start_at"] <= timedelta(days=92):
            raise serializers.ValidationError("Укажите период от нуля до 92 дней.")
        if attrs["synthetic_only"] and (attrs.get("region_id") or attrs.get("category_id")):
            raise serializers.ValidationError("Тестовый отчёт доступен только по платформе.")
        return attrs


class PlatformLedgerReport(serializers.Serializer):
    receipts_minor = serializers.IntegerField(read_only=True)
    refunds_minor = serializers.IntegerField(read_only=True)
    fees_minor = serializers.IntegerField(read_only=True)
    insurance_transit_minor = serializers.IntegerField(read_only=True)
    net_platform_revenue_minor = serializers.IntegerField(read_only=True)
    allocated_minor = serializers.IntegerField(read_only=True)
    unallocated_minor = serializers.IntegerField(read_only=True)
    manager_accruals_minor = serializers.IntegerField(read_only=True)
    external_settlements_minor = serializers.IntegerField(read_only=True)


class DirectServiceActivityReport(serializers.Serializer):
    completed_orders = serializers.IntegerField(read_only=True)
    completed_orders_with_agreed_amount = serializers.IntegerField(read_only=True)
    completed_order_agreed_amount_minor = serializers.IntegerField(read_only=True, allow_null=True)
    executor_reported_payments = serializers.IntegerField(read_only=True)
    executor_reported_amount_minor = serializers.IntegerField(read_only=True, allow_null=True)


class FinanceReportDetail(serializers.Serializer):
    currency = serializers.CharField(read_only=True)
    start_at = serializers.DateTimeField(read_only=True)
    end_at = serializers.DateTimeField(read_only=True)
    region_id = serializers.UUIDField(read_only=True, allow_null=True)
    category_id = serializers.UUIDField(read_only=True, allow_null=True)
    synthetic_only = serializers.BooleanField(read_only=True)
    platform = PlatformLedgerReport(read_only=True, allow_null=True)
    service_activity = DirectServiceActivityReport(read_only=True, allow_null=True)
