from uuid import uuid4

from django.conf import settings
from django.contrib.gis.db import models
from django.db.models import F, Q


class TrackingStatus(models.TextChoices):
    OFFLINE = "OFFLINE", "Offline"
    ONLINE = "ONLINE", "Online"
    BUSY = "BUSY", "Busy"


class TaxiPoint(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    driver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, db_index=False)
    client_point_id = models.UUIDField()
    availability_session = models.ForeignKey(
        "executors.AvailabilitySession", on_delete=models.CASCADE, null=True, db_index=False
    )
    assignment = models.ForeignKey(
        "orders.OrderAssignment", on_delete=models.CASCADE, null=True, db_index=False
    )
    position = models.PointField(srid=4326, geography=True, spatial_index=False)
    accuracy_m = models.FloatField()
    captured_at = models.DateTimeField()
    received_at = models.DateTimeField()
    expires_at = models.DateTimeField()

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=(
                    Q(availability_session__isnull=False, assignment__isnull=True)
                    | Q(availability_session__isnull=True, assignment__isnull=False)
                ),
                name="taxi_point_has_one_scope",
            ),
            models.CheckConstraint(
                condition=Q(accuracy_m__gt=0, accuracy_m__lte=500)
                & Q(expires_at__gt=F("received_at")),
                name="taxi_point_has_valid_accuracy_ttl",
            ),
            models.UniqueConstraint(
                fields=["driver", "client_point_id"], name="taxi_point_client_id_unique"
            ),
        )
        indexes = (
            models.Index(fields=["driver", "-received_at"], name="taxi_point_driver_received_idx"),
            models.Index(
                fields=["availability_session", "-captured_at"], name="taxi_point_lease_capture_idx"
            ),
            models.Index(fields=["assignment", "-captured_at"], name="taxi_point_trip_capture_idx"),
            models.Index(fields=["expires_at"], name="taxi_point_expiry_idx"),
        )

    def __str__(self):
        return str(self.pk)
