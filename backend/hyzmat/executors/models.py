from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from hyzmat.catalog.models import PricingModel


class VerificationKind(models.TextChoices):
    IDENTITY = "IDENTITY"
    CATEGORY = "CATEGORY"


class VerificationState(models.TextChoices):
    DRAFT = "DRAFT"
    SUBMITTED = "SUBMITTED"
    UNDER_REVIEW = "UNDER_REVIEW"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    NEEDS_INFORMATION = "NEEDS_INFORMATION"


OPEN_VERIFICATION_STATES = (
    VerificationState.DRAFT,
    VerificationState.SUBMITTED,
    VerificationState.UNDER_REVIEW,
    VerificationState.NEEDS_INFORMATION,
)


class ExecutorRecord(models.Model):
    class Meta:
        abstract = True

    def __str__(self):
        return str(self.pk)


class ExecutorProfile(ExecutorRecord):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    display_name = models.CharField(max_length=100)
    biography = models.CharField(max_length=800, blank=True)
    home_city = models.ForeignKey("geo.City", on_delete=models.PROTECT)
    identity_approved_case = models.ForeignKey(
        "VerificationCase", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    first_service_activated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class Vehicle(ExecutorRecord):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    profile = models.ForeignKey(ExecutorProfile, on_delete=models.PROTECT, related_name="vehicles")
    make = models.CharField(max_length=60)
    model = models.CharField(max_length=60)
    color = models.CharField(max_length=40)
    passenger_capacity = models.PositiveSmallIntegerField(null=True, blank=True)
    luggage_capacity = models.PositiveSmallIntegerField(null=True, blank=True)
    # Registration numbers belong in protected vehicle evidence.
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=(
                    Q(passenger_capacity__isnull=True, luggage_capacity__isnull=True)
                    | Q(
                        passenger_capacity__isnull=False,
                        passenger_capacity__gte=1,
                        passenger_capacity__lte=8,
                        luggage_capacity__isnull=False,
                        luggage_capacity__lte=20,
                    )
                ),
                name="executors_vehicle_capacity_pair",
            ),
        )


class ExecutorService(ExecutorRecord):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    profile = models.ForeignKey(ExecutorProfile, on_delete=models.PROTECT, related_name="services")
    category = models.ForeignKey("catalog.Category", on_delete=models.PROTECT)
    city = models.ForeignKey("geo.City", on_delete=models.PROTECT)
    service_area = models.ForeignKey(
        "geo.ServiceArea", on_delete=models.PROTECT, null=True, blank=True
    )
    vehicle = models.ForeignKey(Vehicle, on_delete=models.PROTECT, null=True, blank=True)
    pricing_model = models.CharField(max_length=32, choices=PricingModel)
    approved_case = models.ForeignKey(
        "VerificationCase", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    is_active = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["profile", "category", "city", "service_area"],
                nulls_distinct=False,
                name="executor_service_unique_scope",
            ),
        )
        indexes = (models.Index(fields=["category", "city", "is_active"]),)


class VerificationCase(ExecutorRecord):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    profile = models.ForeignKey(
        ExecutorProfile, on_delete=models.PROTECT, related_name="verification_cases"
    )
    service = models.ForeignKey(
        ExecutorService, on_delete=models.PROTECT, null=True, blank=True, related_name="cases"
    )
    region = models.ForeignKey("geo.Region", on_delete=models.PROTECT)
    # Snapshot of the category scope used to assign the reviewer.
    category = models.ForeignKey(
        "catalog.Category", on_delete=models.PROTECT, null=True, blank=True
    )
    kind = models.CharField(max_length=16, choices=VerificationKind)
    state = models.CharField(
        max_length=24, choices=VerificationState, default=VerificationState.DRAFT
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="assigned_executor_verifications",
    )
    version = models.PositiveIntegerField(default=1)
    reason = models.CharField(max_length=800, blank=True)
    identity_valid_until = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=(
                    Q(kind=VerificationKind.IDENTITY, service__isnull=True, category__isnull=True)
                    | Q(
                        kind=VerificationKind.CATEGORY,
                        service__isnull=False,
                        category__isnull=False,
                    )
                ),
                name="executor_verification_valid_scope",
            ),
            models.UniqueConstraint(
                fields=["profile"],
                condition=Q(kind=VerificationKind.IDENTITY, state__in=OPEN_VERIFICATION_STATES),
                name="executor_one_open_identity_case",
            ),
            models.UniqueConstraint(
                fields=["service"],
                condition=Q(kind=VerificationKind.CATEGORY, state__in=OPEN_VERIFICATION_STATES),
                name="executor_one_open_service_case",
            ),
        )
        indexes = (models.Index(fields=["state", "region", "category"]),)


class VerificationDocument(ExecutorRecord):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    case = models.ForeignKey(VerificationCase, on_delete=models.PROTECT, related_name="documents")
    requirement = models.ForeignKey(
        "catalog.CategoryRequirement", on_delete=models.PROTECT, null=True, blank=True
    )
    content_type = models.CharField(max_length=16)
    size_bytes = models.PositiveIntegerField()
    digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["case", "requirement", "digest"],
                nulls_distinct=False,
                name="executor_verification_unique_file",
            ),
        )


class Qualification(ExecutorRecord):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    case = models.ForeignKey(
        VerificationCase, on_delete=models.PROTECT, related_name="qualifications"
    )
    requirement = models.ForeignKey("catalog.CategoryRequirement", on_delete=models.PROTECT)
    proof = models.ForeignKey(VerificationDocument, on_delete=models.PROTECT)
    valid_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["case", "requirement"], name="executor_one_proof_per_requirement"
            ),
        )
        indexes = (models.Index(fields=["valid_until"]),)


class VerificationTransition(ExecutorRecord):
    case = models.ForeignKey(VerificationCase, on_delete=models.PROTECT, related_name="history")
    version = models.PositiveIntegerField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    state = models.CharField(max_length=24, choices=VerificationState)
    reason = models.CharField(max_length=800, blank=True)
    command = models.CharField(max_length=24)
    occurred_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["case", "version"], name="executor_case_version_unique"
            ),
        )


class VerificationCommand(ExecutorRecord):
    case = models.ForeignKey(VerificationCase, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    key = models.CharField(max_length=128)
    command = models.CharField(max_length=24)
    fingerprint = models.CharField(max_length=64)
    result = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["case", "actor", "key"], name="executor_verify_idempotency_key"
            ),
        )


class AvailabilitySession(ExecutorRecord):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    service = models.ForeignKey(ExecutorService, on_delete=models.PROTECT, related_name="sessions")
    starts_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    stopped_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["service"],
                condition=Q(stopped_at__isnull=True),
                name="executor_one_open_availability_session",
            ),
            models.CheckConstraint(
                condition=Q(expires_at__gt=F("starts_at")),
                name="executor_availability_expiry_after_start",
            ),
        )


class ServiceSchedule(ExecutorRecord):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    service = models.ForeignKey(ExecutorService, on_delete=models.PROTECT, related_name="schedule")
    weekday = models.PositiveSmallIntegerField()
    starts_at = models.TimeField()
    ends_at = models.TimeField()

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=Q(weekday__gte=0, weekday__lte=6, starts_at__lt=F("ends_at")),
                name="executor_service_schedule_valid_window",
            ),
            models.UniqueConstraint(
                fields=["service", "weekday", "starts_at"], name="executor_schedule_start_unique"
            ),
        )
