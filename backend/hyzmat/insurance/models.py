from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from hyzmat.catalog.models import Workflow


class InsuranceRecord(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    version = models.PositiveIntegerField(default=1)
    recorded_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        abstract = True

    def __str__(self):
        return str(self.pk)


class InsurancePartner(InsuranceRecord):
    code = models.SlugField(max_length=60, unique=True)
    display_name = models.CharField(max_length=150)
    licence_reference = models.CharField(max_length=160)
    synthetic = models.BooleanField(default=False)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)


class InsuranceProductVersion(InsuranceRecord):
    partner = models.ForeignKey(InsurancePartner, on_delete=models.PROTECT, related_name="products")
    code = models.SlugField(max_length=60)
    display_name = models.CharField(max_length=150)
    category = models.ForeignKey("catalog.Category", on_delete=models.PROTECT)
    terms_reference = models.CharField(max_length=160)
    risk_codes = models.JSONField()
    required_evidence = models.CharField(max_length=1000)
    report_within_seconds = models.PositiveIntegerField()
    appeal_within_seconds = models.PositiveIntegerField(null=True)
    policy_duration_seconds = models.PositiveIntegerField()
    limit_minor = models.PositiveBigIntegerField(null=True)
    valid_from = models.DateTimeField()
    valid_until = models.DateTimeField()
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("partner", "code", "version"), name="insurance_product_version_unique"
            ),
            models.CheckConstraint(
                condition=Q(
                    valid_until__gt=F("valid_from"),
                    report_within_seconds__gte=1,
                    policy_duration_seconds__gte=1,
                    version__gte=1,
                )
                & (Q(appeal_within_seconds__isnull=True) | Q(appeal_within_seconds__gte=1)),
                name="insurance_product_terms_valid",
            ),
        )
        indexes = (models.Index(fields=("category", "valid_from", "valid_until")),)


class DocumentedRecord(InsuranceRecord):
    evidence = models.ForeignKey("case_evidence.CaseEvidence", on_delete=models.PROTECT, null=True)
    evidence_digest = models.CharField(max_length=64, blank=True)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", null=True
    )

    class Meta:
        abstract = True


class PolicyReference(DocumentedRecord):
    product = models.ForeignKey(InsuranceProductVersion, on_delete=models.PROTECT)
    partner = models.ForeignKey(InsurancePartner, on_delete=models.PROTECT)
    source_order = models.ForeignKey(
        "orders.Order", null=True, on_delete=models.PROTECT, related_name="+"
    )
    external_reference = models.CharField(max_length=160)
    insured = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="insurance_policies"
    )
    beneficiary = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    issued_at = models.DateTimeField()
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("partner", "external_reference"), name="insurance_policy_partner_ref"
            ),
            models.CheckConstraint(
                condition=Q(starts_at__gte=F("issued_at"), ends_at__gt=F("starts_at")),
                name="insurance_policy_interval",
            ),
            models.CheckConstraint(
                condition=(
                    Q(evidence__isnull=True, evidence_digest="", confirmed_by__isnull=True)
                    | (
                        Q(evidence__isnull=False, confirmed_by__isnull=False)
                        & ~Q(evidence_digest="")
                    )
                ),
                name="insurance_policy_provenance",
            ),
        )
        indexes = (models.Index(fields=("insured", "starts_at", "ends_at")),)


class OrderCoverageSnapshot(DocumentedRecord):
    policy = models.ForeignKey(PolicyReference, on_delete=models.PROTECT, related_name="coverages")
    order = models.ForeignKey("orders.Order", on_delete=models.PROTECT, related_name="coverage")
    workflow = models.CharField(max_length=16, choices=Workflow.choices)
    terms_version = models.PositiveIntegerField()
    risk_starts_at = models.DateTimeField()
    risk_ends_at = models.DateTimeField()

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("policy", "order", "terms_version"), name="insurance_coverage_unique"
            ),
            models.CheckConstraint(
                condition=Q(
                    risk_ends_at__gt=F("risk_starts_at"),
                    terms_version__gte=1,
                    workflow__in=(
                        Workflow.TAXI,
                        Workflow.DELIVERY,
                        Workflow.HOME_SERVICE,
                        Workflow.APPOINTMENT,
                    ),
                ),
                name="insurance_order_coverage_shape",
            ),
            models.CheckConstraint(
                condition=(
                    Q(evidence__isnull=True, evidence_digest="", confirmed_by__isnull=True)
                    | (
                        Q(evidence__isnull=False, confirmed_by__isnull=False)
                        & ~Q(evidence_digest="")
                    )
                ),
                name="insurance_coverage_provenance",
            ),
        )


class ProtectionIncident(InsuranceRecord):
    order = models.ForeignKey("orders.Order", on_delete=models.PROTECT)
    risk_code = models.SlugField(max_length=48)
    occurred_at = models.DateTimeField()

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("order", "risk_code", "occurred_at"), name="insurance_incident_unique"
            ),
        )


class ClaimStatus(models.TextChoices):
    FILED = "FILED", "Filed"
    REFERRED = "REFERRED", "Referred"
    APPROVED = "APPROVED", "Approved"
    REJECTED = "REJECTED", "Rejected"
    PAID = "PAID", "External payment confirmed"
    APPEALED = "APPEALED", "Appeal filed"
    APPEAL_REFERRED = "APPEAL_REFERRED", "Appeal referred"


class ProtectionClaim(InsuranceRecord):
    coverage = models.ForeignKey(OrderCoverageSnapshot, on_delete=models.PROTECT)
    incident = models.ForeignKey(
        ProtectionIncident, on_delete=models.PROTECT, related_name="claims"
    )
    claimant = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    complaint = models.ForeignKey("cases.Complaint", on_delete=models.PROTECT, null=True)
    statement = models.CharField(max_length=4000)
    status = models.CharField(max_length=15, choices=ClaimStatus, default=ClaimStatus.FILED)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("coverage", "incident"), name="insurance_claim_once_per_coverage_incident"
            ),
            models.CheckConstraint(
                condition=Q(status__in=ClaimStatus.values, version__gte=1),
                name="insurance_claim_state",
            ),
        )
        indexes = (models.Index(fields=("claimant", "status", "recorded_at")),)


class ClaimReferral(DocumentedRecord):
    claim = models.OneToOneField(ProtectionClaim, on_delete=models.PROTECT, related_name="referral")
    partner = models.ForeignKey(InsurancePartner, on_delete=models.PROTECT)
    external_reference = models.CharField(max_length=160)
    referred_at = models.DateTimeField()

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("partner", "external_reference"), name="insurance_claim_partner_ref"
            ),
            models.CheckConstraint(
                condition=(
                    Q(evidence__isnull=True, evidence_digest="", confirmed_by__isnull=True)
                    | (
                        Q(evidence__isnull=False, confirmed_by__isnull=False)
                        & ~Q(evidence_digest="")
                    )
                ),
                name="insurance_referral_provenance",
            ),
        )


class InsurerDecision(DocumentedRecord):
    claim = models.ForeignKey(ProtectionClaim, on_delete=models.PROTECT, related_name="decisions")
    sequence = models.PositiveSmallIntegerField()
    approved = models.BooleanField()
    reason = models.CharField(max_length=1000)
    decision_reference = models.CharField(max_length=160)
    decided_at = models.DateTimeField()

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("claim", "sequence"), name="insurance_one_decision_per_review"
            ),
            models.CheckConstraint(
                condition=(
                    Q(sequence__in=(1, 2), evidence__isnull=False, confirmed_by__isnull=False)
                    & ~Q(evidence_digest="")
                ),
                name="insurance_decision_provenance",
            ),
        )


class ClaimAppeal(InsuranceRecord):
    claim = models.OneToOneField(ProtectionClaim, on_delete=models.PROTECT, related_name="appeal")
    statement = models.CharField(max_length=4000)


class ClaimAppealReferral(DocumentedRecord):
    appeal = models.OneToOneField(ClaimAppeal, on_delete=models.PROTECT)
    external_reference = models.CharField(max_length=160)
    referred_at = models.DateTimeField()

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=(
                    Q(evidence__isnull=False, confirmed_by__isnull=False) & ~Q(evidence_digest="")
                ),
                name="insurance_appeal_referral_documented",
            ),
        )


class ExternalPayoutReference(DocumentedRecord):
    incident = models.OneToOneField(ProtectionIncident, on_delete=models.PROTECT)
    claim = models.OneToOneField(ProtectionClaim, on_delete=models.PROTECT, related_name="payout")
    partner = models.ForeignKey(InsurancePartner, on_delete=models.PROTECT)
    external_reference = models.CharField(max_length=160)
    amount_minor = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3, default="TMT")
    paid_at = models.DateTimeField()

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("partner", "external_reference"), name="insurance_payout_partner_ref"
            ),
            models.CheckConstraint(
                condition=Q(
                    amount_minor__gte=1,
                    currency="TMT",
                    evidence__isnull=False,
                    confirmed_by__isnull=False,
                )
                & ~Q(evidence_digest=""),
                name="insurance_payout_documented",
            ),
        )


class InsuranceCommand(InsuranceRecord):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    operation = models.CharField(max_length=32)
    key = models.UUIDField()
    payload_digest = models.CharField(max_length=64)
    object_id = models.UUIDField()

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("actor", "operation", "key"), name="insurance_command_unique"
            ),
        )
        indexes = (models.Index(fields=("actor", "operation", "recorded_at")),)
