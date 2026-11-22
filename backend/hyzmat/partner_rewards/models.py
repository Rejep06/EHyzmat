from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

MAX_BASIS_POINTS = 10_000
MAX_DIRECT_AMOUNT = 100_000_000_000


class RewardRecord(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)

    class Meta:
        abstract = True

    def __str__(self):
        return str(self.pk)


class RevenueAllocationRuleVersion(RewardRecord):
    basis = "CONFIRMED_NET_SUBSCRIPTIONS"
    effective_at = models.DateTimeField(db_index=True)
    terms_reference = models.CharField(max_length=300)
    approved_at = models.DateTimeField(null=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("effective_at",),
                condition=Q(approved_at__isnull=False),
                name="rewards_unique_approved_start",
            ),
            models.CheckConstraint(
                condition=(
                    Q(approved_at__isnull=True, approved_by__isnull=True)
                    | Q(
                        approved_at__isnull=False,
                        approved_by__isnull=False,
                        effective_at__gte=F("approved_at"),
                    )
                ),
                name="rewards_rule_approval_shape",
            ),
        )

    @property
    def version(self):
        return 2 if self.approved_at else 1


class CategoryAllocationWeight(RewardRecord):
    rule = models.ForeignKey(
        RevenueAllocationRuleVersion, on_delete=models.PROTECT, related_name="weights"
    )
    category = models.ForeignKey("catalog.Category", on_delete=models.PROTECT)
    revenue_weight_bps = models.PositiveSmallIntegerField()
    reward_rate_bps = models.PositiveSmallIntegerField()

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("rule", "category"), name="rewards_unique_weight"),
            models.CheckConstraint(
                condition=Q(
                    revenue_weight_bps__range=(1, MAX_BASIS_POINTS),
                    reward_rate_bps__lte=MAX_BASIS_POINTS,
                ),
                name="rewards_weight_bounds",
            ),
        )


class RevenueCalculation(RewardRecord):
    rule = models.ForeignKey(RevenueAllocationRuleVersion, on_delete=models.PROTECT)
    payment = models.ForeignKey("payments.PaymentTransaction", on_delete=models.PROTECT)
    refund = models.OneToOneField("payments.PaymentRefund", null=True, on_delete=models.PROTECT)
    original = models.ForeignKey(
        "self", null=True, on_delete=models.PROTECT, related_name="adjustments"
    )
    occurred_at = models.DateTimeField()
    net_before_minor = models.PositiveBigIntegerField()
    net_after_minor = models.PositiveBigIntegerField()
    refund_amount_minor = models.PositiveBigIntegerField(default=0)
    is_test = models.BooleanField()
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        indexes = (
            models.Index(fields=("is_test", "occurred_at"), name="rewards_calculation_period"),
        )
        constraints = (
            models.UniqueConstraint(
                fields=("payment",),
                condition=Q(original__isnull=True),
                name="rewards_single_original_calculation",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        original__isnull=True,
                        refund__isnull=True,
                        net_before_minor=0,
                        refund_amount_minor=0,
                    )
                    | Q(
                        original__isnull=False,
                        refund__isnull=False,
                        net_after_minor__lte=F("net_before_minor"),
                        refund_amount_minor__gt=0,
                    )
                ),
                name="rewards_calculation_shape",
            ),
        )


class CategoryRevenueAllocation(RewardRecord):
    calculation = models.ForeignKey(
        RevenueCalculation, on_delete=models.PROTECT, related_name="allocations"
    )
    category = models.ForeignKey("catalog.Category", on_delete=models.PROTECT)
    manager_grant = models.ForeignKey(
        "access_control.RoleGrant", on_delete=models.PROTECT, null=True
    )
    weight_bps = models.PositiveSmallIntegerField()
    reward_rate_bps = models.PositiveSmallIntegerField()
    amount_minor = models.BigIntegerField()

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("calculation", "category"), name="rewards_unique_category_allocation"
            ),
            models.CheckConstraint(
                condition=Q(
                    weight_bps__range=(1, MAX_BASIS_POINTS), reward_rate_bps__lte=MAX_BASIS_POINTS
                ),
                name="rewards_allocation_weight_bounds",
            ),
        )


class RewardAccrual(RewardRecord):
    allocation = models.OneToOneField(
        CategoryRevenueAllocation, on_delete=models.PROTECT, related_name="reward"
    )
    manager_grant = models.ForeignKey("access_control.RoleGrant", on_delete=models.PROTECT)
    manager = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    amount_minor = models.BigIntegerField()

    class Meta:
        constraints = (
            models.CheckConstraint(condition=~Q(amount_minor=0), name="rewards_nonzero_accrual"),
        )


class SettlementStatement(RewardRecord):
    manager = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    category = models.ForeignKey("catalog.Category", on_delete=models.PROTECT)
    external_reference = models.CharField(max_length=160)
    document_reference = models.CharField(max_length=300)
    confirmed_at = models.DateTimeField()
    amount_minor = models.PositiveBigIntegerField()
    is_test = models.BooleanField()
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("is_test", "external_reference"), name="rewards_unique_settlement_reference"
            ),
            models.CheckConstraint(
                condition=Q(amount_minor__gt=0), name="rewards_positive_settlement"
            ),
        )


class SettlementLine(RewardRecord):
    statement = models.ForeignKey(
        SettlementStatement, on_delete=models.PROTECT, related_name="lines"
    )
    accrual = models.OneToOneField(RewardAccrual, on_delete=models.PROTECT)


class ReportedServicePayment(RewardRecord):
    order = models.OneToOneField("orders.Order", on_delete=models.PROTECT)
    reported_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    amount_minor = models.PositiveBigIntegerField()
    reported_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=Q(amount_minor__range=(1, MAX_DIRECT_AMOUNT)),
                name="rewards_reported_service_amount",
            ),
        )


class RewardsCommand(RewardRecord):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    action = models.CharField(max_length=32)
    key = models.UUIDField()
    payload_hash = models.CharField(max_length=64)
    result_id = models.UUIDField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("actor", "action", "key"), name="rewards_unique_command"
            ),
        )
