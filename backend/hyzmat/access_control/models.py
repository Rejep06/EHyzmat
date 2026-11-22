from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


class Role(models.TextChoices):
    SUPER_ADMIN = "SUPER_ADMIN"
    REGIONAL_MANAGER = "REGIONAL_MANAGER"
    CATEGORY_MANAGER = "CATEGORY_MANAGER"
    SUPPORT = "SUPPORT"
    MODERATOR = "MODERATOR"
    FINANCE_VIEWER = "FINANCE_VIEWER"
    INSURANCE_OPERATOR = "INSURANCE_OPERATOR"


class Action(models.TextChoices):
    ADMIN_OPERATIONS_READ = "admin.operations.read"
    ADMIN_AUDIT_READ = "admin.audit.read"
    ADMIN_AUDIT_EXPORT = "admin.audit.export"
    GRANTS_MANAGE = "access.grants.manage"
    MANUAL_OTP_HANDOFF = "auth.otp.manual_handoff"
    USERS_REGISTRY_READ = "admin.users.read"
    EXECUTORS_REGISTRY_READ = "admin.executors.read"
    GEO_TERRITORIES_MANAGE = "geo.territories.manage"
    CATALOG_CATEGORIES_MANAGE = "catalog.categories.manage"
    CATALOG_PROPOSALS_REVIEW = "catalog.proposals.review"
    EXECUTOR_SERVICE_REVIEW = "executor.verify.review"
    EXECUTOR_SERVICE_DOCUMENTS_READ = "executor.verify.documents.read"
    EXECUTOR_IDENTITY_REVIEW = "executor.identity.review"
    EXECUTOR_IDENTITY_DOCUMENTS_READ = "executor.identity.documents.read"
    ORDERS_ADMIN_READ = "orders.admin.read"
    ORDERS_ADMIN_ESCALATE = "orders.admin.escalate"
    ORDERS_ADMIN_CONTACTS_READ = "orders.admin.contacts.read"
    ORDERS_ADMIN_TRACKING_READ = "orders.admin.tracking.read"
    APPOINTMENTS_ADMIN_READ = "appointments.admin.read"
    APPOINTMENTS_ADMIN_CANCEL = "appointments.admin.cancel"
    APPOINTMENTS_ADMIN_RESCHEDULE = "appointments.admin.reschedule"
    FREE_MODE_ACTIVATE = "platform.free_mode.activate"
    JOB_VACANCIES_MODERATE = "jobs.vacancies.moderate"
    JOB_VACANCIES_INTERVENE = "jobs.vacancies.intervene"
    JOB_APPLICATIONS_READ = "jobs.applications.read"
    JOB_APPLICATIONS_RESUME_READ = "jobs.applications.resume.read"
    JOB_APPLICATIONS_EXPORT = "jobs.applications.export"
    COMPLAINTS_REVIEW = "complaints.review"
    COMPLAINTS_ARBITRATE = "complaints.arbitrate"
    COMPLAINTS_EVIDENCE_READ = "complaints.evidence.read"
    COMPLAINTS_EVIDENCE_HOLD = "complaints.evidence.hold"
    COMPLAINTS_STATEMENTS_READ = "complaints.statements.read"
    RESTRICTIONS_MANAGE = "access.restrictions.manage"
    RESTRICTION_APPEALS_REVIEW = "access.restriction_appeals.review"
    REVIEWS_MODERATE = "reviews.moderate"
    BILLING_CONFIGURE = "billing.configure"
    BILLING_GRANTS_MANAGE = "billing.grants.manage"
    BILLING_HISTORY_READ = "billing.history.read"
    PAYMENTS_READ = "payments.transactions.read"
    PAYMENTS_RECONCILE = "payments.reconcile"
    INSURANCE_CONFIGURE = "insurance.configure"
    INSURANCE_CASES_MANAGE = "insurance.cases.manage"
    INSURANCE_CASES_READ = "insurance.cases.read"
    INSURANCE_RECORDS_READ = "insurance.records.read"
    INSURANCE_PAYOUTS_RECORD = "insurance.payouts.record"
    FINANCE_REPORTS_READ = "finance.reports.read"
    REWARDS_RULES_MANAGE = "rewards.rules.manage"
    REWARDS_ACCRUALS_MANAGE = "rewards.accruals.manage"
    REWARDS_ACCRUALS_READ = "rewards.accruals.read"
    REWARDS_SETTLEMENTS_MANAGE = "rewards.settlements.manage"


OWNER_ONLY_ACTIONS = frozenset(
    {
        Action.GRANTS_MANAGE,
        Action.FREE_MODE_ACTIVATE,
        Action.BILLING_CONFIGURE,
        Action.BILLING_GRANTS_MANAGE,
        Action.BILLING_HISTORY_READ,
        Action.PAYMENTS_RECONCILE,
        Action.INSURANCE_CONFIGURE,
        Action.REWARDS_RULES_MANAGE,
        Action.REWARDS_ACCRUALS_MANAGE,
        Action.REWARDS_SETTLEMENTS_MANAGE,
    }
)
SENSITIVE_ACTIONS = frozenset(
    {
        Action.ADMIN_AUDIT_EXPORT,
        Action.MANUAL_OTP_HANDOFF,
        Action.EXECUTOR_SERVICE_DOCUMENTS_READ,
        Action.EXECUTOR_IDENTITY_DOCUMENTS_READ,
        Action.ORDERS_ADMIN_ESCALATE,
        Action.ORDERS_ADMIN_CONTACTS_READ,
        Action.ORDERS_ADMIN_TRACKING_READ,
        Action.APPOINTMENTS_ADMIN_CANCEL,
        Action.APPOINTMENTS_ADMIN_RESCHEDULE,
        Action.JOB_APPLICATIONS_READ,
        Action.JOB_APPLICATIONS_RESUME_READ,
        Action.JOB_APPLICATIONS_EXPORT,
        Action.JOB_VACANCIES_INTERVENE,
        Action.COMPLAINTS_EVIDENCE_READ,
        Action.COMPLAINTS_EVIDENCE_HOLD,
        Action.COMPLAINTS_STATEMENTS_READ,
        Action.COMPLAINTS_ARBITRATE,
        Action.RESTRICTION_APPEALS_REVIEW,
        Action.PAYMENTS_READ,
        Action.BILLING_HISTORY_READ,
        Action.INSURANCE_CASES_MANAGE,
        Action.INSURANCE_CASES_READ,
        Action.INSURANCE_RECORDS_READ,
        Action.INSURANCE_PAYOUTS_RECORD,
    }
)
OWNER_BOOTSTRAP_ACTIONS = tuple(
    action
    for action in Action
    if action not in SENSITIVE_ACTIONS or action == Action.BILLING_HISTORY_READ
)


class Permission(models.Model):
    code = models.CharField(max_length=100, primary_key=True, choices=Action)

    def __str__(self):
        return self.code


class Scope(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    # External identifiers validated against their catalogs when grants are issued.
    region_id = models.UUIDField(null=True)
    category_id = models.UUIDField(null=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("region_id", "category_id"),
                nulls_distinct=False,
                name="access_unique_scope_pair",
            ),
        )

    def __str__(self):
        return str(self.id)


class RoleGrant(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    role = models.CharField(max_length=30, choices=Role)
    scope = models.ForeignKey(Scope, on_delete=models.PROTECT)
    permissions = models.ManyToManyField(Permission, related_name="grants")
    reason = models.CharField(max_length=500)
    granted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", null=True
    )
    starts_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", null=True
    )
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("role",),
                condition=Q(role=Role.SUPER_ADMIN),
                name="access_unique_super_admin",
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(role=Role.SUPER_ADMIN) | Q(expires_at__isnull=True, revoked_at__isnull=True)
                ),
                name="access_owner_not_expiring_or_revoked",
            ),
            models.UniqueConstraint(
                fields=("scope",),
                condition=Q(role=Role.CATEGORY_MANAGER, revoked_at__isnull=True),
                name="access_category_manager_per_scope",
            ),
            models.CheckConstraint(
                condition=Q(expires_at__isnull=True) | Q(expires_at__gt=F("starts_at")),
                name="access_grant_expiry_after_start",
            ),
        )
        indexes = (models.Index(fields=("user", "revoked_at", "expires_at")),)

    def __str__(self):
        return f"{self.role}:{self.id}"


class RestrictionKind(models.TextChoices):
    ACCOUNT = "ACCOUNT"
    SERVICE_AREA = "SERVICE_AREA"
    ACTION = "ACTION"
    SANCTION = "SANCTION"


class Sanction(models.TextChoices):
    WARNING = "WARNING"
    CATEGORY_PAUSE = "CATEGORY_PAUSE"
    NEW_ORDERS_PAUSE = "NEW_ORDERS_PAUSE"
    TEMPORARY_ACCOUNT_RESTRICTION = "TEMPORARY_ACCOUNT_RESTRICTION"
    PERMANENT_RESTRICTION = "PERMANENT_RESTRICTION"


ACCOUNT_SANCTIONS = (
    Sanction.TEMPORARY_ACCOUNT_RESTRICTION,
    Sanction.PERMANENT_RESTRICTION,
)


class Restriction(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    kind = models.CharField(max_length=20, choices=RestrictionKind)
    scope = models.ForeignKey(Scope, on_delete=models.PROTECT, null=True, blank=True)
    action = models.CharField(max_length=100, blank=True)
    reason = models.CharField(max_length=500)
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    starts_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", null=True
    )
    sanction = models.CharField(max_length=32, choices=Sanction, blank=True)
    jobs_scope = models.BooleanField(default=False)
    case = models.ForeignKey("cases.Complaint", on_delete=models.PROTECT, null=True)
    evidence = models.ForeignKey("case_evidence.CaseEvidence", on_delete=models.PROTECT, null=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        indexes = (models.Index(fields=("user", "kind", "revoked_at", "expires_at")),)
        constraints = (
            models.CheckConstraint(
                condition=(
                    Q(kind=RestrictionKind.ACCOUNT, scope__isnull=True, action="")
                    | Q(kind=RestrictionKind.SERVICE_AREA, scope__isnull=False, action="")
                    | (Q(kind=RestrictionKind.ACTION) & ~Q(action=""))
                    | Q(kind=RestrictionKind.SANCTION, action="")
                ),
                name="access_restriction_shape",
            ),
            models.CheckConstraint(
                condition=Q(expires_at__isnull=True) | Q(expires_at__gt=F("starts_at")),
                name="access_restriction_expiry_after_start",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        kind=RestrictionKind.SANCTION,
                        sanction__in=Sanction.values,
                        case__isnull=False,
                        evidence__isnull=False,
                    )
                    | (
                        ~Q(kind=RestrictionKind.SANCTION)
                        & Q(sanction="", case__isnull=True, evidence__isnull=True, jobs_scope=False)
                    )
                ),
                name="access_restriction_sanction_provenance",
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(kind=RestrictionKind.SANCTION)
                    | Q(sanction=Sanction.PERMANENT_RESTRICTION, expires_at__isnull=True)
                    | (~Q(sanction=Sanction.PERMANENT_RESTRICTION) & Q(expires_at__isnull=False))
                ),
                name="access_restriction_sanction_expiry",
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(kind=RestrictionKind.SANCTION)
                    | Q(sanction__in=ACCOUNT_SANCTIONS, scope__isnull=True, jobs_scope=False)
                    | (~Q(sanction__in=ACCOUNT_SANCTIONS) & Q(scope__isnull=False))
                ),
                name="access_restriction_sanction_scope",
            ),
            models.UniqueConstraint(
                fields=("case", "evidence", "user", "sanction"),
                condition=Q(kind=RestrictionKind.SANCTION),
                name="access_one_sanction_per_case_evidence",
            ),
        )

    def __str__(self):
        return f"{self.kind}:{self.id}"


class Appeal(models.Model):
    class Status(models.TextChoices):
        SUBMITTED = "SUBMITTED"
        UNDER_REVIEW = "UNDER_REVIEW"
        UPHELD = "UPHELD"
        REJECTED = "REJECTED"

    class Decision(models.TextChoices):
        OPEN_REVIEW = "OPEN_REVIEW"
        UPHOLD_APPEAL = "UPHOLD_APPEAL"
        REJECT_APPEAL = "REJECT_APPEAL"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    restriction = models.ForeignKey(Restriction, on_delete=models.PROTECT)
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    status = models.CharField(max_length=20, choices=Status, default=Status.SUBMITTED)
    statement = models.TextField()
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    version = models.PositiveIntegerField(default=1)
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", null=True
    )
    decision_reason = models.CharField(max_length=500, blank=True)
    decided_at = models.DateTimeField(null=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("restriction", "submitted_by"), name="access_one_restriction_appeal"
            ),
        )

    def __str__(self):
        return str(self.id)


class RestrictionCommand(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    operation = models.CharField(max_length=32)
    key = models.CharField(max_length=128)
    request_hash = models.CharField(max_length=64)
    restriction = models.ForeignKey(Restriction, on_delete=models.PROTECT)
    appeal = models.ForeignKey(Appeal, on_delete=models.PROTECT, null=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("actor", "operation", "key"), name="access_unique_restriction_command"
            ),
        )

    def __str__(self):
        return f"{self.operation}:{self.pk}"


class AdminCredential(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    password_hash = models.CharField(max_length=128)
    mfa_nonce = models.UUIDField(default=uuid4)
    last_totp_step = models.BigIntegerField(default=-1)
    generation = models.PositiveIntegerField(default=1)

    def __str__(self):
        return str(self.user_id)


class GrantCommand(models.Model):
    """Transactional replay record for grant mutations."""

    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    operation = models.CharField(max_length=16)
    key = models.CharField(max_length=128)
    request_hash = models.CharField(max_length=64)
    grant = models.ForeignKey(RoleGrant, on_delete=models.PROTECT)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("actor", "operation", "key"), name="access_unique_grant_command"
            ),
        )

    def __str__(self):
        return f"{self.operation}:{self.pk}"
