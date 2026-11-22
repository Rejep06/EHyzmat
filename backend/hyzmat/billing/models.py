from uuid import UUID, uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

CONFIG_ID = UUID("00000000-0000-0000-0000-000000000001")


class Record(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)

    class Meta:
        abstract = True

    def __str__(self):
        return str(self.pk)


class PlanCode(models.TextChoices):
    CLIENT_FREE = "CLIENT_FREE"
    CLIENT_PRO = "CLIENT_PRO"
    EXECUTOR_STANDARD = "EXECUTOR_STANDARD"
    EXECUTOR_PRO = "EXECUTOR_PRO"


PAID_PLANS = (PlanCode.CLIENT_PRO, PlanCode.EXECUTOR_STANDARD, PlanCode.EXECUTOR_PRO)


class Plan(models.Model):
    code = models.CharField(max_length=24, primary_key=True, choices=PlanCode)

    def __str__(self):
        return self.code


class PlanVersionStatus(models.TextChoices):
    DRAFT = "DRAFT"
    APPROVED = "APPROVED"


class PlanVersion(Record):
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="versions")
    number = models.PositiveIntegerField(default=1)
    version = models.PositiveIntegerField(default=1)
    price_minor = models.PositiveBigIntegerField()
    duration_days = models.PositiveSmallIntegerField()
    currency = models.CharField(max_length=3, default="TMT")
    status = models.CharField(
        max_length=8, choices=PlanVersionStatus, default=PlanVersionStatus.DRAFT
    )
    effective_at = models.DateTimeField(null=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )
    approved_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        indexes = (
            models.Index(fields=("plan", "-effective_at", "-number"), name="billing_current_plan"),
        )
        constraints = (
            models.UniqueConstraint(fields=("plan", "number"), name="billing_unique_plan_version"),
            models.CheckConstraint(
                condition=Q(
                    number__gte=1,
                    version__gte=1,
                    price_minor__gte=1,
                    duration_days__gte=1,
                    duration_days__lte=366,
                    currency="TMT",
                    plan__in=PAID_PLANS,
                ),
                name="billing_valid_plan_terms",
            ),
            models.CheckConstraint(
                condition=Q(
                    status=PlanVersionStatus.DRAFT,
                    effective_at__isnull=True,
                    approved_by__isnull=True,
                    approved_at__isnull=True,
                )
                | Q(
                    status=PlanVersionStatus.APPROVED,
                    effective_at__isnull=False,
                    approved_by__isnull=False,
                    approved_at__isnull=False,
                ),
                name="billing_plan_approval_shape",
            ),
        )


class PolicyState(models.TextChoices):
    DRAFT = "DRAFT"
    PREVIEWED = "PREVIEWED"
    SCHEDULED = "SCHEDULED"
    ACTIVE = "ACTIVE"
    REVERTED = "REVERTED"
    CANCELLED = "CANCELLED"
    BLOCKED = "BLOCKED"


class BillingPolicyVersion(Record):
    version = models.PositiveIntegerField(default=1)
    platform_subscription_sales_enabled = models.BooleanField(default=False)
    executor_paid_access_enforced = models.BooleanField(default=False)
    client_pro_catalog_enabled = models.BooleanField(default=False)
    executor_pro_catalog_enabled = models.BooleanField(default=False)
    checkout_approval_reference = models.CharField(max_length=200, blank=True)
    state = models.CharField(max_length=9, choices=PolicyState, default=PolicyState.DRAFT)
    preview_affected = models.PositiveBigIntegerField(null=True)
    preview_at = models.DateTimeField(null=True)
    scheduled_for = models.DateTimeField(null=True)
    activated_at = models.DateTimeField(null=True)
    finished_at = models.DateTimeField(null=True)
    failure_code = models.CharField(max_length=40, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("state",),
                condition=Q(state__in=(PolicyState.SCHEDULED, PolicyState.ACTIVE)),
                name="billing_one_policy_per_live_state",
            ),
            models.CheckConstraint(
                condition=Q(state__in=PolicyState.values, version__gte=1),
                name="billing_valid_policy_state",
            ),
        )


class BillingConfiguration(Record):
    id = models.UUIDField(primary_key=True, default=CONFIG_ID, editable=False)
    active_policy = models.ForeignKey(BillingPolicyVersion, null=True, on_delete=models.PROTECT)
    version = models.PositiveIntegerField(default=1)
    trial_days = models.PositiveSmallIntegerField(default=14)
    grace_days = models.PositiveSmallIntegerField(default=14)
    sales_paused = models.BooleanField(default=False)
    client_pro_catalog_enabled = models.BooleanField(default=False)
    executor_pro_catalog_enabled = models.BooleanField(default=False)
    first_enforcement_at = models.DateTimeField(null=True)

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=Q(
                    id=CONFIG_ID,
                    version__gte=1,
                    trial_days__gte=1,
                    trial_days__lte=366,
                    grace_days__gte=1,
                    grace_days__lte=366,
                ),
                name="billing_single_valid_configuration",
            ),
        )


class JobBoardPolicyVersion(Record):
    id = models.UUIDField(primary_key=True, default=CONFIG_ID, editable=False)
    version = models.PositiveIntegerField(default=1)
    job_paid_postings_enforced = models.BooleanField(default=False)
    job_paid_promotions_enabled = models.BooleanField(default=False)

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=Q(
                    id=CONFIG_ID,
                    version=1,
                    job_paid_postings_enforced=False,
                    job_paid_promotions_enabled=False,
                ),
                name="billing_job_monetization_reserved",
            ),
        )


class EntitlementRevision(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, primary_key=True
    )
    version = models.PositiveIntegerField()

    def __str__(self):
        return str(self.user_id)


class AccessPeriod(Record):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()

    class Meta:
        abstract = True
        indexes = (models.Index(fields=("user", "ends_at"), name="%(class)s_user_end"),)
        constraints = (
            models.CheckConstraint(
                condition=Q(ends_at__gt=F("starts_at")),
                name="billing_%(class)s_valid_interval",
            ),
        )


class TrialGrant(AccessPeriod):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)


class MigrationGraceGrant(AccessPeriod):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    policy = models.ForeignKey(BillingPolicyVersion, on_delete=models.PROTECT)


class TransitionNotice(Record):
    policy = models.ForeignKey(BillingPolicyVersion, on_delete=models.PROTECT)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("policy", "user"), name="billing_notice_once"),
        )


class EntitlementGrant(AccessPeriod):
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT)
    version = models.PositiveIntegerField(default=1)
    revoked_at = models.DateTimeField(null=True)


class ManualAccessGrant(Record):
    entitlement = models.OneToOneField(EntitlementGrant, on_delete=models.PROTECT)
    granted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    reason = models.CharField(max_length=500)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    @property
    def version(self):
        return self.entitlement.version


class SubscriptionPeriod(AccessPeriod):
    plan_version = models.ForeignKey(PlanVersion, on_delete=models.PROTECT)
    payment_reference = models.UUIDField(unique=True)
    is_test = models.BooleanField(default=False)
    revoked_at = models.DateTimeField(null=True)


class BillingCommand(Record):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    operation = models.CharField(max_length=40)
    key = models.UUIDField()
    payload_hash = models.CharField(max_length=64)
    object_id = models.UUIDField()
    version = models.PositiveIntegerField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("actor", "operation", "key"), name="billing_unique_command"
            ),
        )
