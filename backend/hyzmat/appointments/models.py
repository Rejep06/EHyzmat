from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import Q

from .booking_models import AppointmentBooking as AppointmentBooking
from .booking_models import BookingRevision as BookingRevision
from .booking_models import ResourceReservation as ResourceReservation
from .calendar_models import CalendarException as CalendarException
from .calendar_models import WeeklySchedule as WeeklySchedule

MIN_DURATION_MINUTES = 5
MAX_DURATION_MINUTES = 480
MAX_BUFFER_MINUTES = 120
MAX_NOTICE_MINUTES = 10_080
MAX_HORIZON_DAYS = 90
MAX_SERVICE_AMOUNT_MINOR = 10**12


class ProviderKind(models.TextChoices):
    INDIVIDUAL = "INDIVIDUAL", "INDIVIDUAL"
    ORGANIZATION = "ORGANIZATION", "ORGANIZATION"


class AppointmentRecord(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    version = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True

    def __str__(self):
        return str(self.pk)


class AppointmentProvider(AppointmentRecord):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    kind = models.CharField(max_length=12, choices=ProviderKind)
    display_name = models.CharField(max_length=120)

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=Q(kind__in=ProviderKind.values), name="appt_provider_kind"
            ),
        )
        indexes = (models.Index(fields=("owner", "id"), name="appt_provider_owner"),)


class AppointmentBranch(AppointmentRecord):
    provider = models.ForeignKey(
        AppointmentProvider, on_delete=models.PROTECT, related_name="branches"
    )
    city = models.ForeignKey("geo.City", on_delete=models.PROTECT)
    name = models.CharField(max_length=120)
    address = models.CharField(max_length=300)
    timezone = models.CharField(max_length=100, default="Asia/Ashgabat")
    min_lead_minutes = models.PositiveIntegerField(default=60)
    horizon_days = models.PositiveSmallIntegerField(default=30)
    cancel_notice_minutes = models.PositiveIntegerField(default=120)

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=Q(
                    min_lead_minutes__lte=MAX_NOTICE_MINUTES,
                    horizon_days__range=(1, MAX_HORIZON_DAYS),
                    cancel_notice_minutes__lte=MAX_NOTICE_MINUTES,
                ),
                name="appt_branch_policy_range",
            ),
        )


class AppointmentStaffResource(AppointmentRecord):
    branch = models.ForeignKey(
        AppointmentBranch, on_delete=models.PROTECT, related_name="resources"
    )
    display_name = models.CharField(max_length=120)
    executor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("branch", "executor"),
                condition=Q(executor__isnull=False),
                name="appt_one_account_per_branch",
            ),
        )

    @property
    def account_linked(self):
        return self.executor_id is not None


class AppointmentService(AppointmentRecord):
    branch = models.ForeignKey(AppointmentBranch, on_delete=models.PROTECT, related_name="services")
    category = models.ForeignKey("catalog.Category", on_delete=models.PROTECT)
    name = models.CharField(max_length=120)
    duration_minutes = models.PositiveSmallIntegerField()
    buffer_minutes = models.PositiveSmallIntegerField(default=0)
    amount_minor = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3, default="TMT")

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=Q(
                    duration_minutes__range=(MIN_DURATION_MINUTES, MAX_DURATION_MINUTES),
                    buffer_minutes__lte=MAX_BUFFER_MINUTES,
                    amount_minor__lte=MAX_SERVICE_AMOUNT_MINOR,
                    currency="TMT",
                ),
                name="appt_service_terms_range",
            ),
        )
        indexes = (
            models.Index(fields=("category", "is_active", "id"), name="appt_service_category"),
        )


class StaffServicePermission(models.Model):
    resource = models.ForeignKey(
        AppointmentStaffResource, on_delete=models.PROTECT, related_name="service_permissions"
    )
    service = models.ForeignKey(
        AppointmentService, on_delete=models.PROTECT, related_name="staff_permissions"
    )

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("service", "resource"), name="appt_staff_service_unique"
            ),
        )

    def __str__(self):
        return f"{self.service_id}:{self.resource_id}"


class AppointmentManagementCommand(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    command = models.CharField(max_length=40)
    key = models.UUIDField()
    payload_digest = models.CharField(max_length=64)
    object_id = models.UUIDField()
    object_version = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("actor", "command", "key"), name="appt_management_command_unique"
            ),
        )

    def __str__(self):
        return str(self.key)
