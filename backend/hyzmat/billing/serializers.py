from collections.abc import Mapping

from rest_framework import serializers

from .models import PAID_PLANS, PlanCode, PlanVersionStatus, PolicyState


class InputSerializer(serializers.Serializer):
    def to_internal_value(self, data):
        if isinstance(data, Mapping) and data.keys() - self.fields.keys():
            raise serializers.ValidationError(
                {"non_field_errors": ["Запрос содержит неизвестные поля."]}
            )
        return super().to_internal_value(data)


class ReasonInput(InputSerializer):
    reason = serializers.CharField(max_length=500)


class PlanVersionInput(ReasonInput):
    plan_code = serializers.ChoiceField(choices=PAID_PLANS)
    price_minor = serializers.IntegerField(min_value=1, max_value=9223372036854775807)
    duration_days = serializers.IntegerField(min_value=1, max_value=366)


class PlanApprovalInput(ReasonInput):
    effective_at = serializers.DateTimeField(required=False)


class PublicPlanVersion(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    number = serializers.IntegerField(read_only=True)
    price_minor = serializers.IntegerField(read_only=True)
    duration_days = serializers.IntegerField(read_only=True)
    currency = serializers.ChoiceField(choices=["TMT"], read_only=True)
    effective_at = serializers.DateTimeField(read_only=True)


class AdminPlanVersion(PublicPlanVersion):
    plan_code = serializers.ChoiceField(source="plan_id", choices=PlanCode.values, read_only=True)
    effective_at = serializers.DateTimeField(allow_null=True, read_only=True)
    status = serializers.ChoiceField(choices=PlanVersionStatus.values, read_only=True)
    version = serializers.IntegerField(read_only=True)
    approved_by_id = serializers.UUIDField(read_only=True, allow_null=True)
    approved_at = serializers.DateTimeField(read_only=True, allow_null=True)
    created_at = serializers.DateTimeField(read_only=True)


class AdminPlanVersionPage(serializers.Serializer):
    results = AdminPlanVersion(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class PublicPlan(serializers.Serializer):
    code = serializers.ChoiceField(choices=PlanCode.values, read_only=True)
    current_version = PublicPlanVersion(allow_null=True, read_only=True)
    purchase_available = serializers.BooleanField(read_only=True)


class PublicPlanPage(serializers.Serializer):
    results = PublicPlan(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class AccessInterval(serializers.Serializer):
    starts_at = serializers.DateTimeField(read_only=True)
    ends_at = serializers.DateTimeField(read_only=True)


class SubscriptionOverview(serializers.Serializer):
    trial = AccessInterval(allow_null=True, read_only=True)
    migration_grace = AccessInterval(allow_null=True, read_only=True)
    scheduled_enforcement_at = serializers.DateTimeField(allow_null=True, read_only=True)
    client_pro_access = serializers.BooleanField(read_only=True)
    executor_pro_access = serializers.BooleanField(read_only=True)


class PaidPeriod(AccessInterval):
    id = serializers.UUIDField(read_only=True)
    plan_code = serializers.ChoiceField(
        source="plan_version.plan_id", choices=PlanCode.values, read_only=True
    )
    plan_version_id = serializers.UUIDField(read_only=True)
    revoked_at = serializers.DateTimeField(allow_null=True, read_only=True)
    is_test = serializers.BooleanField(read_only=True)


class PaidPeriodPage(serializers.Serializer):
    results = PaidPeriod(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class ManualGrantInput(ReasonInput):
    user_id = serializers.UUIDField()
    plan_code = serializers.ChoiceField(choices=PAID_PLANS)
    duration_days = serializers.IntegerField(min_value=1, max_value=366)


class ManualGrantDetails(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    plan_code = serializers.ChoiceField(
        source="entitlement.plan_id", choices=PlanCode.values, read_only=True
    )
    starts_at = serializers.DateTimeField(source="entitlement.starts_at", read_only=True)
    ends_at = serializers.DateTimeField(source="entitlement.ends_at", read_only=True)
    revoked_at = serializers.DateTimeField(
        source="entitlement.revoked_at", allow_null=True, read_only=True
    )
    version = serializers.IntegerField(read_only=True)


class AdminManualGrantDetails(ManualGrantDetails):
    user_id = serializers.UUIDField(source="entitlement.user_id", read_only=True)
    granted_by_id = serializers.UUIDField(read_only=True)
    reason = serializers.CharField(read_only=True)


class ManualGrantPage(serializers.Serializer):
    results = ManualGrantDetails(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class AdminManualGrantPage(serializers.Serializer):
    results = AdminManualGrantDetails(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class BillingPolicyInput(ReasonInput):
    platform_subscription_sales_enabled = serializers.BooleanField(default=False)
    executor_paid_access_enforced = serializers.BooleanField(default=False)
    client_pro_catalog_enabled = serializers.BooleanField(default=False)
    executor_pro_catalog_enabled = serializers.BooleanField(default=False)
    checkout_approval_reference = serializers.CharField(
        max_length=200, allow_blank=True, default=""
    )


class BillingPolicyDetails(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    platform_subscription_sales_enabled = serializers.BooleanField(read_only=True)
    executor_paid_access_enforced = serializers.BooleanField(read_only=True)
    client_pro_catalog_enabled = serializers.BooleanField(read_only=True)
    executor_pro_catalog_enabled = serializers.BooleanField(read_only=True)
    checkout_approval_reference = serializers.CharField(read_only=True, allow_blank=True)
    state = serializers.ChoiceField(choices=PolicyState.values, read_only=True)
    preview_affected = serializers.IntegerField(read_only=True, allow_null=True)
    preview_at = serializers.DateTimeField(read_only=True, allow_null=True)
    scheduled_for = serializers.DateTimeField(read_only=True, allow_null=True)
    activated_at = serializers.DateTimeField(read_only=True, allow_null=True)
    finished_at = serializers.DateTimeField(read_only=True, allow_null=True)
    failure_code = serializers.CharField(read_only=True, allow_blank=True)
    created_at = serializers.DateTimeField(read_only=True)


class BillingPolicyPage(serializers.Serializer):
    results = BillingPolicyDetails(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class PolicyScheduleInput(ReasonInput):
    scheduled_for = serializers.DateTimeField()


class BillingConfigurationInput(ReasonInput):
    trial_days = serializers.IntegerField(min_value=1, max_value=366, required=False)
    grace_days = serializers.IntegerField(min_value=1, max_value=366, required=False)
    sales_paused = serializers.BooleanField(required=False)


class BillingConfigurationDetails(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    trial_days = serializers.IntegerField(read_only=True)
    grace_days = serializers.IntegerField(read_only=True)
    sales_paused = serializers.BooleanField(read_only=True)
    active_policy_id = serializers.UUIDField(allow_null=True, read_only=True)
    first_enforcement_at = serializers.DateTimeField(allow_null=True, read_only=True)


class JobBoardPolicyDetails(serializers.Serializer):
    version = serializers.IntegerField(read_only=True)
    job_paid_postings_enforced = serializers.BooleanField(read_only=True)
    job_paid_promotions_enabled = serializers.BooleanField(read_only=True)


class CommandReceipt(serializers.Serializer):
    object_id = serializers.UUIDField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    replayed = serializers.BooleanField(read_only=True)
