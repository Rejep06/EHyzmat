from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q


class VacancyModerationState(models.TextChoices):
    PENDING = "PENDING"
    NEEDS_INFORMATION = "NEEDS_INFORMATION"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    SUPERSEDED = "SUPERSEDED"


class ModerationAction(models.TextChoices):
    VERIFY = "VERIFY"
    PUBLISH = "PUBLISH"
    NEEDS_INFORMATION = "NEEDS_INFORMATION"
    REJECT = "REJECT"
    SUSPEND = "SUSPEND"
    UPHOLD = "UPHOLD"
    DISMISS = "DISMISS"
    PAUSE = "PAUSE"
    CLOSE = "CLOSE"


class VacancyReportCategory(models.TextChoices):
    FRAUD = "FRAUD"
    PAYMENT_DEMAND = "PAYMENT_DEMAND"
    DISCRIMINATION = "DISCRIMINATION"
    SPAM = "SPAM"
    FAKE_COMPANY = "FAKE_COMPANY"
    OTHER = "OTHER"


class VacancyReportStatus(models.TextChoices):
    OPEN = "OPEN"
    UPHELD = "UPHELD"
    DISMISSED = "DISMISSED"


class ApplicationExportStatus(models.TextChoices):
    PENDING = "PENDING"
    READY = "READY"
    DENIED = "DENIED"
    TOO_LARGE = "TOO_LARGE"


class VacancyModerationCase(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    vacancy_revision = models.OneToOneField(
        "jobs.VacancyRevision", on_delete=models.PROTECT, related_name="moderation_case"
    )
    state = models.CharField(
        max_length=24, choices=VacancyModerationState, default=VacancyModerationState.PENDING
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=Q(state__in=VacancyModerationState.values), name="jobs_case_valid_state"
            ),
        )

    def __str__(self):
        return str(self.pk)


class VacancyReport(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    vacancy_revision = models.ForeignKey(
        "jobs.VacancyRevision", on_delete=models.PROTECT, related_name="reports"
    )
    reporter = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    category = models.CharField(max_length=24, choices=VacancyReportCategory)
    reason = models.CharField(max_length=500)
    status = models.CharField(
        max_length=12, choices=VacancyReportStatus, default=VacancyReportStatus.OPEN
    )
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("vacancy_revision", "reporter", "category"), name="jobs_report_unique"
            ),
            models.CheckConstraint(
                condition=Q(category__in=VacancyReportCategory.values),
                name="jobs_report_valid_category",
            ),
            models.CheckConstraint(
                condition=Q(status__in=VacancyReportStatus.values),
                name="jobs_report_valid_status",
            ),
        )
        indexes = (models.Index(fields=("status", "created_at"), name="jobs_report_queue_idx"),)

    def __str__(self):
        return str(self.pk)


class JobModerationDecision(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    employer = models.ForeignKey(
        "jobs.EmployerProfile", on_delete=models.PROTECT, null=True, related_name="review_decisions"
    )
    vacancy_case = models.ForeignKey(
        VacancyModerationCase, on_delete=models.PROTECT, null=True, related_name="decisions"
    )
    report = models.ForeignKey(
        VacancyReport, on_delete=models.PROTECT, null=True, related_name="decisions"
    )
    action = models.CharField(max_length=24, choices=ModerationAction)
    reason = models.CharField(max_length=500)
    entity_version = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=(
                    Q(employer__isnull=False, vacancy_case__isnull=True, report__isnull=True)
                    | Q(employer__isnull=True, vacancy_case__isnull=False, report__isnull=True)
                    | Q(employer__isnull=True, vacancy_case__isnull=True, report__isnull=False)
                ),
                name="jobs_review_one_target",
            ),
            models.CheckConstraint(
                condition=Q(action__in=ModerationAction.values), name="jobs_review_valid_action"
            ),
        )

    def __str__(self):
        return str(self.pk)


class ApplicationExport(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    region = models.ForeignKey("geo.Region", on_delete=models.PROTECT)
    created_from = models.DateTimeField()
    created_before = models.DateTimeField()
    reason = models.CharField(max_length=500)
    status = models.CharField(
        max_length=12, choices=ApplicationExportStatus, default=ApplicationExportStatus.PENDING
    )
    version = models.PositiveIntegerField(default=1)
    rows = models.JSONField(default=list, editable=False)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=Q(created_from__lt=F("created_before")), name="jobs_export_valid_dates"
            ),
            models.CheckConstraint(
                condition=Q(status__in=ApplicationExportStatus.values),
                name="jobs_export_valid_status",
            ),
        )
        indexes = (models.Index(fields=("status", "created_at"), name="jobs_export_queue_idx"),)

    def __str__(self):
        return str(self.pk)
