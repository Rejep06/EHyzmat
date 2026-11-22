from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


class JobApplicationStatus(models.TextChoices):
    SUBMITTED = "SUBMITTED"
    VIEWED = "VIEWED"
    SHORTLISTED = "SHORTLISTED"
    INTERVIEW = "INTERVIEW"
    REJECTED = "REJECTED"
    WITHDRAWN = "WITHDRAWN"
    HIRED = "HIRED"


class JobApplicationActorRole(models.TextChoices):
    CANDIDATE = "CANDIDATE"
    EMPLOYER = "EMPLOYER"


class JobApplication(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    vacancy = models.ForeignKey(
        "jobs.Vacancy", on_delete=models.PROTECT, related_name="applications"
    )
    vacancy_revision = models.ForeignKey("jobs.VacancyRevision", on_delete=models.PROTECT)
    candidate = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="job_applications"
    )
    resume_version = models.ForeignKey("jobs.CandidateResumeVersion", on_delete=models.PROTECT)
    cover_letter = models.CharField(max_length=1000, blank=True)
    status = models.CharField(
        max_length=16, choices=JobApplicationStatus, default=JobApplicationStatus.SUBMITTED
    )
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("vacancy", "candidate"), name="jobs_one_application_per_candidate"
            ),
            models.CheckConstraint(
                condition=Q(status__in=JobApplicationStatus.values, version__gte=1),
                name="jobs_valid_application_state",
            ),
        )
        indexes = (
            models.Index(fields=("candidate", "-created_at", "id"), name="jobs_candidate_apps"),
            models.Index(fields=("vacancy", "status", "id"), name="jobs_vacancy_apps"),
        )

    def __str__(self):
        return str(self.pk)


class JobApplicationStatusEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    application = models.ForeignKey(
        JobApplication, on_delete=models.PROTECT, related_name="status_events"
    )
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    actor_role = models.CharField(max_length=12, choices=JobApplicationActorRole)
    previous_status = models.CharField(  # noqa: DJ001 - null represents the initial event
        max_length=16, choices=JobApplicationStatus, null=True
    )
    status = models.CharField(max_length=16, choices=JobApplicationStatus)
    version = models.PositiveIntegerField()
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("application", "version"), name="jobs_application_status_event_version"
            ),
            models.CheckConstraint(
                condition=Q(status__in=JobApplicationStatus.values)
                & Q(actor_role__in=JobApplicationActorRole.values)
                & (
                    Q(
                        version=1,
                        previous_status__isnull=True,
                        status=JobApplicationStatus.SUBMITTED,
                        actor_role=JobApplicationActorRole.CANDIDATE,
                    )
                    | (
                        Q(version__gte=2, previous_status__isnull=False)
                        & Q(previous_status__in=JobApplicationStatus.values)
                        & ~Q(previous_status=F("status"))
                    )
                ),
                name="jobs_valid_application_status_event",
            ),
        )

    def __str__(self):
        return str(self.pk)
