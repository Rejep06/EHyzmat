from django.db import models
from django.db.models import F, Q


class WeeklySchedule(models.Model):
    resource = models.ForeignKey(
        "appointments.AppointmentStaffResource",
        on_delete=models.PROTECT,
        related_name="weekly_schedule",
    )
    weekday = models.PositiveSmallIntegerField()
    start_minute = models.PositiveSmallIntegerField()
    end_minute = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ("weekday", "start_minute")
        constraints = (
            models.CheckConstraint(
                condition=Q(weekday__lte=6, end_minute__lte=1440, start_minute__lt=F("end_minute")),
                name="appointment_valid_weekly_window",
            ),
            models.UniqueConstraint(
                fields=("resource", "weekday", "start_minute"),
                name="appointment_unique_weekly_window",
            ),
        )

    def __str__(self):
        return f"{self.resource_id}:{self.weekday}:{self.start_minute}"


class CalendarException(models.Model):
    resource = models.ForeignKey(
        "appointments.AppointmentStaffResource",
        on_delete=models.PROTECT,
        related_name="calendar_exceptions",
    )
    date = models.DateField()
    windows = models.JSONField(default=list)
    reason = models.CharField(max_length=500, blank=True)

    class Meta:
        ordering = ("date",)
        constraints = (
            models.UniqueConstraint(
                fields=("resource", "date"), name="appointment_unique_calendar_exception"
            ),
        )

    def __str__(self):
        return f"{self.resource_id}:{self.date}"
