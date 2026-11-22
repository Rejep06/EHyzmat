from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


class CaseTarget(models.TextChoices):
    ORDER = "ORDER"
    CATEGORY = "CATEGORY"
    ACCOUNT = "ACCOUNT"
    VACANCY = "VACANCY"
    JOB_APPLICATION = "JOB_APPLICATION"


class CaseReason(models.TextChoices):
    GENERAL = "GENERAL"
    SERVICE_QUALITY = "SERVICE_QUALITY"
    HARASSMENT = "HARASSMENT"
    SAFETY_THREAT = "SAFETY_THREAT"
    FRAUD = "FRAUD"
    JOB_PLACEMENT_FEE = "JOB_PLACEMENT_FEE"
    DISCRIMINATION = "DISCRIMINATION"
    SPAM = "SPAM"
    FAKE_COMPANY = "FAKE_COMPANY"


class CasePriority(models.TextChoices):
    STANDARD = "STANDARD"
    SAFETY = "SAFETY"


class CaseStatus(models.TextChoices):
    SUBMITTED = "SUBMITTED"
    TRIAGE = "TRIAGE"
    AWAITING_PARTIES = "AWAITING_PARTIES"
    IN_REVIEW = "IN_REVIEW"
    RESOLUTION_PROPOSED = "RESOLUTION_PROPOSED"
    RESOLVED = "RESOLVED"
    REJECTED = "REJECTED"
    APPEALED = "APPEALED"


class CaseCommandType(models.TextChoices):
    ASSIGN = "ASSIGN"
    REASSIGN = "REASSIGN"
    REQUEST_STATEMENTS = "REQUEST_STATEMENTS"
    START_REVIEW = "START_REVIEW"
    PROPOSE_RESOLUTION = "PROPOSE_RESOLUTION"
    RESOLVE = "RESOLVE"
    REJECT = "REJECT"
    ASSIGN_APPEAL = "ASSIGN_APPEAL"


class Complaint(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="filed_complaints"
    )
    reported_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name="+"
    )
    target_type = models.CharField(max_length=20, choices=CaseTarget)
    order = models.ForeignKey("orders.Order", on_delete=models.PROTECT, null=True)
    region = models.ForeignKey("geo.Region", on_delete=models.PROTECT, null=True)
    category = models.ForeignKey("catalog.Category", on_delete=models.PROTECT, null=True)
    vacancy = models.ForeignKey("jobs.Vacancy", on_delete=models.PROTECT, null=True)
    application = models.ForeignKey("jobs.JobApplication", on_delete=models.PROTECT, null=True)
    reason = models.CharField(max_length=24, choices=CaseReason)
    priority = models.CharField(max_length=10, choices=CasePriority)
    description = models.CharField(max_length=4000)
    desired_resolution = models.CharField(max_length=1000)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        indexes = (
            models.Index(fields=("reporter", "id"), name="cases_reporter_list"),
            models.Index(fields=("region", "category", "id"), name="cases_scope_list"),
        )
        constraints = (
            models.CheckConstraint(
                condition=Q(reason__in=CaseReason.values, priority__in=CasePriority.values)
                & ~Q(description="")
                & ~Q(desired_resolution="")
                & (Q(reported_user__isnull=True) | ~Q(reporter=F("reported_user"))),
                name="cases_valid_complaint",
            ),
            models.CheckConstraint(
                condition=Q(
                    target_type=CaseTarget.ORDER,
                    order__isnull=False,
                    region__isnull=False,
                    category__isnull=False,
                    vacancy__isnull=True,
                    application__isnull=True,
                )
                | Q(
                    target_type=CaseTarget.CATEGORY,
                    order__isnull=True,
                    category__isnull=False,
                    vacancy__isnull=True,
                    application__isnull=True,
                    reported_user__isnull=True,
                )
                | Q(
                    target_type=CaseTarget.ACCOUNT,
                    order__isnull=True,
                    region__isnull=True,
                    category__isnull=True,
                    vacancy__isnull=True,
                    application__isnull=True,
                    reported_user__isnull=False,
                )
                | Q(
                    target_type__in=(CaseTarget.VACANCY, CaseTarget.JOB_APPLICATION),
                    order__isnull=True,
                    region__isnull=False,
                    category__isnull=True,
                    vacancy__isnull=False,
                    reported_user__isnull=False,
                )
                & (
                    Q(target_type=CaseTarget.VACANCY, application__isnull=True)
                    | Q(target_type=CaseTarget.JOB_APPLICATION, application__isnull=False)
                ),
                name="cases_valid_target",
            ),
        )

    def __str__(self):
        return str(self.pk)


class DisputeCase(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    complaint = models.OneToOneField(Complaint, on_delete=models.PROTECT, related_name="dispute")
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name="+"
    )
    status = models.CharField(max_length=20, choices=CaseStatus, default=CaseStatus.SUBMITTED)
    version = models.PositiveIntegerField(default=1)
    deadline_at = models.DateTimeField()
    respondent_visible_at = models.DateTimeField(null=True)
    context = models.JSONField(default=dict)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = (models.Index(fields=("status", "deadline_at", "id"), name="cases_deadline"),)
        constraints = (
            models.CheckConstraint(
                condition=Q(status__in=CaseStatus.values, version__gte=1)
                & (
                    Q(status=CaseStatus.SUBMITTED, assigned_to__isnull=True)
                    | (~Q(status=CaseStatus.SUBMITTED) & Q(assigned_to__isnull=False))
                ),
                name="cases_valid_dispute",
            ),
        )

    def __str__(self):
        return str(self.pk)


class CaseAction(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    dispute = models.ForeignKey(DisputeCase, on_delete=models.PROTECT, related_name="actions")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    kind = models.CharField(max_length=25)
    version = models.PositiveIntegerField()
    status = models.CharField(max_length=20, choices=CaseStatus)
    reason = models.CharField(max_length=500, blank=True)
    participant_note = models.CharField(max_length=1000, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("dispute", "version"), name="cases_one_action_version"),
        )

    def __str__(self):
        return str(self.pk)


class CaseStatement(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    action = models.OneToOneField(CaseAction, on_delete=models.PROTECT, related_name="statement")
    body = models.CharField(max_length=4000)

    def __str__(self):
        return str(self.pk)


class ResolutionStatus(models.TextChoices):
    PROPOSED = "PROPOSED"
    ACCEPTED = "ACCEPTED"
    DECLINED = "DECLINED"
    WITHDRAWN = "WITHDRAWN"


class ResolutionOffer(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    action = models.OneToOneField(CaseAction, on_delete=models.PROTECT, related_name="offer")
    status = models.CharField(
        max_length=10, choices=ResolutionStatus, default=ResolutionStatus.PROPOSED
    )
    responded_at = models.DateTimeField(null=True)

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=Q(
                    status__in=(ResolutionStatus.PROPOSED, ResolutionStatus.WITHDRAWN),
                    responded_at__isnull=True,
                )
                | Q(
                    status__in=(ResolutionStatus.ACCEPTED, ResolutionStatus.DECLINED),
                    responded_at__isnull=False,
                ),
                name="cases_offer_response_time",
            ),
        )

    def __str__(self):
        return str(self.pk)


class CaseAppealStatus(models.TextChoices):
    SUBMITTED = "SUBMITTED"
    IN_REVIEW = "IN_REVIEW"
    UPHELD = "UPHELD"
    REJECTED = "REJECTED"


class CaseAppeal(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    dispute = models.OneToOneField(DisputeCase, on_delete=models.PROTECT, related_name="appeal")
    action = models.OneToOneField(CaseAction, on_delete=models.PROTECT)
    original_decision = models.ForeignKey(CaseAction, on_delete=models.PROTECT, related_name="+")
    status = models.CharField(
        max_length=12, choices=CaseAppealStatus, default=CaseAppealStatus.SUBMITTED
    )
    statement = models.CharField(max_length=4000)
    decided_at = models.DateTimeField(null=True)

    def __str__(self):
        return str(self.pk)


class CaseCommand(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    key = models.UUIDField()
    operation = models.CharField(max_length=25)
    payload_digest = models.CharField(max_length=64)
    complaint = models.ForeignKey(Complaint, on_delete=models.PROTECT)
    result_version = models.PositiveIntegerField()
    rate_group = models.CharField(max_length=10, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("actor", "key"), name="cases_unique_command"),
        )
        indexes = (
            models.Index(fields=("actor", "rate_group", "created_at"), name="cases_submit_rate"),
        )

    def __str__(self):
        return str(self.pk)
