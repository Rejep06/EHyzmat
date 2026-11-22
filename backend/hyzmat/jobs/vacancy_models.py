from uuid import uuid4

from django.conf import settings
from django.contrib.postgres.indexes import GinIndex
from django.db import models
from django.db.models import F, Q

MAX_SALARY_MINOR = 10**12
MAX_OPENINGS = 1000
MAX_EXPIRY_DAYS = 180


class EmployerKind(models.TextChoices):
    INDIVIDUAL = "INDIVIDUAL", "Individual"
    ORGANIZATION = "ORGANIZATION", "Organization"


class EmployerStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    PENDING_REVIEW = "PENDING_REVIEW", "Pending review"
    NEEDS_INFORMATION = "NEEDS_INFORMATION", "Needs information"
    VERIFIED = "VERIFIED", "Verified"
    REJECTED = "REJECTED", "Rejected"
    SUSPENDED = "SUSPENDED", "Suspended"


class VacancyStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    PENDING_REVIEW = "PENDING_REVIEW", "Pending review"
    PUBLISHED = "PUBLISHED", "Published"
    PAUSED = "PAUSED", "Paused"
    REJECTED = "REJECTED", "Rejected"
    CLOSED = "CLOSED", "Closed"
    EXPIRED = "EXPIRED", "Expired"


class WorkplaceMode(models.TextChoices):
    ONSITE = "ONSITE", "On site"
    REMOTE = "REMOTE", "Remote"
    HYBRID = "HYBRID", "Hybrid"


class EmploymentType(models.TextChoices):
    FULL_TIME = "FULL_TIME", "Full time"
    PART_TIME = "PART_TIME", "Part time"
    TEMPORARY = "TEMPORARY", "Temporary"
    SHIFT = "SHIFT", "Shift"
    PROJECT = "PROJECT", "Project"


class PayPeriod(models.TextChoices):
    HOUR = "HOUR", "Hour"
    DAY = "DAY", "Day"
    WEEK = "WEEK", "Week"
    MONTH = "MONTH", "Month"
    PROJECT = "PROJECT", "Project"


class EmployerProfile(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    owner = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="employer_profile"
    )
    kind = models.CharField(max_length=12, choices=EmployerKind)
    display_name = models.CharField(max_length=120)
    region = models.ForeignKey("geo.Region", on_delete=models.PROTECT)
    city = models.ForeignKey("geo.City", on_delete=models.PROTECT, null=True, blank=True)
    contact_method = models.CharField(max_length=6, default="IN_APP")
    status = models.CharField(max_length=20, choices=EmployerStatus, default=EmployerStatus.DRAFT)
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=(
                    Q(
                        kind__in=EmployerKind.values,
                        status__in=EmployerStatus.values,
                        contact_method="IN_APP",
                        version__gte=1,
                    )
                    & ~Q(display_name="")
                ),
                name="jobs_employer_shape",
            ),
        )
        indexes = (models.Index(fields=("region", "status", "id"), name="jobs_employer_review"),)

    def __str__(self):
        return str(self.pk)


class Vacancy(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    employer = models.ForeignKey(
        EmployerProfile, on_delete=models.PROTECT, related_name="vacancies"
    )
    region = models.ForeignKey("geo.Region", on_delete=models.PROTECT)
    city = models.ForeignKey("geo.City", on_delete=models.PROTECT, null=True, blank=True)
    title = models.CharField(max_length=160)
    responsibilities = models.TextField(max_length=4000)
    required_skills = models.JSONField(default=list)
    preferred_skills = models.JSONField(default=list)
    workplace_mode = models.CharField(max_length=6, choices=WorkplaceMode)
    employment_type = models.CharField(max_length=9, choices=EmploymentType)
    schedule = models.CharField(max_length=500)
    experience = models.CharField(max_length=500, blank=True)
    conditions = models.TextField(max_length=4000)
    salary_amount_min_minor = models.PositiveBigIntegerField(null=True, blank=True)
    salary_amount_max_minor = models.PositiveBigIntegerField(null=True, blank=True)
    salary_currency = models.CharField(max_length=3, blank=True)
    salary_pay_period = models.CharField(max_length=7, blank=True, choices=PayPeriod)
    openings = models.PositiveSmallIntegerField(null=True, blank=True)
    expires_at = models.DateTimeField()
    published_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=16, choices=VacancyStatus, default=VacancyStatus.DRAFT)
    version = models.PositiveIntegerField(default=1)
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=Q(
                    status__in=VacancyStatus.values,
                    workplace_mode__in=WorkplaceMode.values,
                    employment_type__in=EmploymentType.values,
                    revision__gte=1,
                    version__gte=F("revision"),
                ),
                name="jobs_vacancy_shape",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        salary_amount_min_minor__isnull=True,
                        salary_amount_max_minor__isnull=True,
                        salary_currency="",
                        salary_pay_period="",
                    )
                    | Q(
                        salary_amount_min_minor__isnull=False,
                        salary_amount_max_minor__isnull=False,
                        salary_amount_min_minor__lte=F("salary_amount_max_minor"),
                        salary_amount_max_minor__lte=MAX_SALARY_MINOR,
                        salary_currency="TMT",
                        salary_pay_period__in=PayPeriod.values,
                    )
                ),
                name="jobs_vacancy_salary_range",
            ),
            models.CheckConstraint(
                condition=Q(openings__isnull=True) | Q(openings__range=(1, MAX_OPENINGS)),
                name="jobs_vacancy_openings_range",
            ),
            models.CheckConstraint(
                condition=~Q(status__in=(VacancyStatus.PUBLISHED, VacancyStatus.PAUSED))
                | Q(published_at__isnull=False),
                name="jobs_vacancy_publication_shape",
            ),
        )
        indexes = (
            models.Index(fields=("status", "expires_at", "id"), name="jobs_vacancy_due"),
            models.Index(fields=("region", "status", "id"), name="jobs_vacancy_region"),
            models.Index(fields=("employer", "status", "id"), name="jobs_vacancy_employer"),
            models.Index(fields=("status", "workplace_mode", "id"), name="jobs_vacancy_workplace"),
            models.Index(
                fields=("status", "employment_type", "id"), name="jobs_vacancy_employment"
            ),
            GinIndex(fields=("required_skills",), name="jobs_vacancy_required_skills"),
            GinIndex(fields=("preferred_skills",), name="jobs_vacancy_preferred_skills"),
        )

    def __str__(self):
        return str(self.pk)

    @property
    def salary(self):
        if self.salary_amount_min_minor is None:
            return None
        return {
            "amount_min_minor": self.salary_amount_min_minor,
            "amount_max_minor": self.salary_amount_max_minor,
            "currency": self.salary_currency,
            "pay_period": self.salary_pay_period,
        }


class VacancyRevision(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    vacancy = models.ForeignKey(Vacancy, on_delete=models.PROTECT, related_name="revisions")
    revision = models.PositiveIntegerField()
    snapshot = models.JSONField()
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("vacancy", "revision"), name="jobs_vacancy_revision_unique"
            ),
            models.CheckConstraint(
                condition=Q(revision__gte=1), name="jobs_vacancy_revision_positive"
            ),
        )

    def __str__(self):
        return str(self.pk)


class VacancyView(models.Model):
    vacancy = models.ForeignKey(Vacancy, on_delete=models.PROTECT, related_name="view_events")
    viewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    viewed_on = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("vacancy", "viewer", "viewed_on"), name="jobs_vacancy_daily_view"
            ),
        )

    def __str__(self):
        return str(self.pk)
