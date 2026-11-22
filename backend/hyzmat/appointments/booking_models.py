from uuid import uuid4

from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateTimeRangeField, RangeOperators
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


class BookingStatus(models.TextChoices):
    CONFIRMED = "CONFIRMED"
    CHECKED_IN = "CHECKED_IN"
    IN_SERVICE = "IN_SERVICE"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    NO_SHOW = "NO_SHOW"


class AppointmentBooking(models.Model):
    Status = BookingStatus
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    order = models.OneToOneField(
        "orders.Order", on_delete=models.PROTECT, related_name="appointment"
    )
    service = models.ForeignKey(
        "appointments.AppointmentService", on_delete=models.PROTECT, related_name="bookings"
    )
    resource = models.ForeignKey(
        "appointments.AppointmentStaffResource", on_delete=models.PROTECT, related_name="bookings"
    )
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    reserved_until = models.DateTimeField()
    status = models.CharField(max_length=16, choices=BookingStatus, default=BookingStatus.CONFIRMED)
    version = models.PositiveIntegerField(default=1)
    revision = models.PositiveIntegerField(default=1)
    reason = models.CharField(max_length=500, blank=True)
    reminder_sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=Q(starts_at__lt=F("ends_at"), ends_at__lte=F("reserved_until")),
                name="appointments_booking_valid_interval",
            ),
            models.CheckConstraint(
                condition=Q(revision__gte=1, version__gte=F("revision")),
                name="appointments_booking_valid_versions",
            ),
            models.CheckConstraint(
                condition=(
                    Q(status__in=(BookingStatus.CANCELLED, BookingStatus.NO_SHOW)) & ~Q(reason="")
                )
                | (
                    Q(
                        status__in=(
                            BookingStatus.CONFIRMED,
                            BookingStatus.CHECKED_IN,
                            BookingStatus.IN_SERVICE,
                            BookingStatus.COMPLETED,
                        ),
                        reason="",
                    )
                ),
                name="appointments_booking_status_reason",
            ),
            models.UniqueConstraint(
                fields=("resource",),
                condition=Q(status__in=(BookingStatus.CHECKED_IN, BookingStatus.IN_SERVICE)),
                name="appointments_one_executing_resource",
            ),
        )
        indexes = (
            models.Index(fields=("status", "starts_at", "id"), name="appointment_due_reminder"),
        )

    def __str__(self):
        return str(self.pk)

    @property
    def current_revision(self):
        return self.revisions.get(version=self.revision)


class BookingRevision(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    booking = models.ForeignKey(
        AppointmentBooking, on_delete=models.PROTECT, related_name="revisions"
    )
    version = models.PositiveIntegerField()
    resource = models.ForeignKey("appointments.AppointmentStaffResource", on_delete=models.PROTECT)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    reserved_until = models.DateTimeField()
    snapshot = models.JSONField()
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    superseded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("version",)
        constraints = (
            models.UniqueConstraint(
                fields=("booking", "version"), name="appointments_unique_revision"
            ),
            models.UniqueConstraint(
                fields=("booking",),
                condition=Q(superseded_at__isnull=True),
                name="appointments_one_current_revision",
            ),
            models.CheckConstraint(
                condition=Q(
                    version__gte=1, starts_at__lt=F("ends_at"), ends_at__lte=F("reserved_until")
                ),
                name="appointments_revision_valid_interval",
            ),
            models.CheckConstraint(
                condition=Q(superseded_at__isnull=True) | Q(superseded_at__gte=F("created_at")),
                name="appointments_revision_valid_supersession",
            ),
        )

    def __str__(self):
        return str(self.pk)


class ResourceReservation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    booking = models.OneToOneField(
        AppointmentBooking, on_delete=models.PROTECT, related_name="reservation"
    )
    resource = models.ForeignKey(
        "appointments.AppointmentStaffResource",
        on_delete=models.PROTECT,
        related_name="reservations",
    )
    period = DateTimeRangeField(default_bounds="[)")
    released_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = (
            ExclusionConstraint(
                name="appointments_no_resource_overlap",
                expressions=(
                    ("resource", RangeOperators.EQUAL),
                    ("period", RangeOperators.OVERLAPS),
                ),
                condition=Q(released_at__isnull=True),
            ),
            models.CheckConstraint(
                condition=Q(period__isempty=False), name="appointments_nonempty_period"
            ),
        )

    def __str__(self):
        return str(self.pk)
