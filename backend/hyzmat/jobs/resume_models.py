from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import Q

MAX_RESUME_FILE_BYTES = 512 * 1024
MAX_RESUME_SUMMARY = 2000
MAX_RESUME_EXPERIENCE = 4000
MAX_RESUME_SKILLS = 40
MAX_RESUME_SKILL = 80
RESUME_FILE_TYPE = "text/plain"


class CandidateResume(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    candidate = models.OneToOneField(
        settings.AUTH_USER_MODEL, related_name="candidate_resume", on_delete=models.PROTECT
    )
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = (
            models.CheckConstraint(condition=Q(version__gte=1), name="job_resume_positive_version"),
        )

    def __str__(self):
        return str(self.pk)


class ResumeFile(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    candidate = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    content_type = models.CharField(max_length=32, default=RESUME_FILE_TYPE)
    size_bytes = models.PositiveIntegerField()
    digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("candidate", "digest"), name="job_resume_unique_file"),
            models.CheckConstraint(
                condition=Q(
                    content_type=RESUME_FILE_TYPE, size_bytes__range=(1, MAX_RESUME_FILE_BYTES)
                ),
                name="job_resume_file_format",
            ),
        )

    def __str__(self):
        return str(self.pk)


class CandidateResumeVersion(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    resume = models.ForeignKey(CandidateResume, related_name="revisions", on_delete=models.PROTECT)
    version = models.PositiveIntegerField()
    summary = models.CharField(max_length=MAX_RESUME_SUMMARY)
    experience = models.CharField(max_length=MAX_RESUME_EXPERIENCE, blank=True)
    skills = models.JSONField(default=list)
    file = models.ForeignKey(ResumeFile, null=True, blank=True, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("resume", "version"), name="job_resume_unique_revision"
            ),
            models.CheckConstraint(
                condition=Q(version__gte=1) & ~Q(summary=""), name="job_resume_valid_revision"
            ),
        )

    def __str__(self):
        return str(self.pk)
