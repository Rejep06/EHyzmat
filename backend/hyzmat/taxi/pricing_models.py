from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q


class TaxiTariff(models.Model):
    """Append-only revision. The greatest version in a city/category is authoritative."""
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    city = models.ForeignKey("geo.City", on_delete=models.PROTECT)
    category = models.ForeignKey("catalog.Category", on_delete=models.PROTECT)
    version = models.PositiveIntegerField()
    enabled = models.BooleanField(default=False)
    rules = models.JSONField()
    reason = models.CharField(max_length=500)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    command_key = models.UUIDField()
    command_fingerprint = models.CharField(max_length=64)

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("city", "category", "version"), name="taxi_tariff_revision"),
            models.UniqueConstraint(fields=("city", "category", "created_by", "command_key"), name="taxi_tariff_command"),
            models.CheckConstraint(condition=Q(version__gte=1) & ~Q(reason=""), name="taxi_tariff_valid_revision"),
        )
        ordering = ("-version",)

    def __str__(self):
        return f"{self.city_id}/{self.category_id}/v{self.version}"


class TaxiQuote(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    client = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    tariff = models.ForeignKey(TaxiTariff, on_delete=models.PROTECT)
    route_signature = models.CharField(max_length=64)
    snapshot = models.JSONField()
    created_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    order = models.OneToOneField("orders.Order", on_delete=models.PROTECT, null=True, blank=True,
                                related_name="fare_quote")

    class Meta:
        constraints = (models.CheckConstraint(condition=Q(expires_at__gt=F("created_at")), name="taxi_quote_expiry_valid"),)
        indexes = (models.Index(fields=("expires_at",), name="taxi_quote_expiry"),)

    def __str__(self):
        return str(self.pk)
