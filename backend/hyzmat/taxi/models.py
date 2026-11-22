from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q

MAX_AMOUNT_MINOR = 10**12
MAX_ETA_SECONDS = 24 * 60 * 60


class TaxiOutcome(models.TextChoices):
    TRIP_COMPLETED = "TRIP_COMPLETED"
    EARLY_END = "EARLY_END"


class TaxiAgreementSide(models.TextChoices):
    CLIENT = "CLIENT"
    EXECUTOR = "EXECUTOR"


class OfferStatus(models.TextChoices):
    OPEN = "OPEN"
    SELECTED = "SELECTED"
    CLOSED = "CLOSED"


class TaxiDetails(models.Model):
    order = models.OneToOneField(
        "orders.Order", on_delete=models.PROTECT, primary_key=True, related_name="taxi"
    )
    pricing_snapshot = models.JSONField(default=dict)
    pickup = models.JSONField()
    dropoff = models.JSONField()
    passenger_count = models.PositiveSmallIntegerField(default=1)
    luggage_count = models.PositiveSmallIntegerField(default=0)
    comment = models.CharField(max_length=800, blank=True)
    driver_snapshot = models.JSONField(default=dict)
    vehicle_snapshot = models.JSONField(default=dict)
    en_route_at = models.DateTimeField(null=True, blank=True)
    arrived_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=800, blank=True)
    early_end_reason = models.CharField(max_length=800, blank=True)
    completion_report = models.CharField(max_length=4000, blank=True)
    trip_outcome = models.CharField(  # noqa: DJ001 - null denotes no trip outcome
        max_length=20, choices=TaxiOutcome, null=True, blank=True
    )
    reported_amount_minor = models.PositiveBigIntegerField(null=True, blank=True)
    settled_amount_minor = models.PositiveBigIntegerField(null=True, blank=True)

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=Q(passenger_count__range=(1, 8), luggage_count__lte=20),
                name="taxi_valid_occupancy",
            ),
            models.CheckConstraint(
                condition=(
                    Q(trip_outcome__isnull=True, ended_at__isnull=True, early_end_reason="")
                    | Q(
                        trip_outcome=TaxiOutcome.TRIP_COMPLETED,
                        ended_at__isnull=False,
                        started_at__isnull=False,
                        early_end_reason="",
                    )
                    | Q(
                        ~Q(early_end_reason=""),
                        trip_outcome=TaxiOutcome.EARLY_END,
                        ended_at__isnull=False,
                        started_at__isnull=False,
                    )
                ),
                name="taxi_outcome_shape",
            ),
            models.CheckConstraint(
                condition=(
                    Q(reported_amount_minor__isnull=True)
                    | Q(reported_amount_minor__lte=MAX_AMOUNT_MINOR)
                )
                & (
                    Q(settled_amount_minor__isnull=True)
                    | Q(settled_amount_minor__lte=MAX_AMOUNT_MINOR)
                ),
                name="taxi_reported_amount_bounds",
            ),
        )

    def __str__(self):
        return str(self.pk)

    @property
    def pickup_latitude(self):
        return self.pickup.get("latitude")

    @property
    def pickup_longitude(self):
        return self.pickup.get("longitude")


class TaxiAgreement(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    order = models.ForeignKey(
        "orders.Order", on_delete=models.PROTECT, related_name="taxi_agreements"
    )
    version = models.PositiveIntegerField()
    amount_minor = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3, default="TMT")
    snapshot = models.JSONField()
    snapshot_hash = models.CharField(max_length=64)
    proposed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    rejected_at = models.DateTimeField(null=True, blank=True)
    rejected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", null=True, blank=True
    )

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("order", "version"), name="taxi_agreement_version"),
            models.CheckConstraint(
                condition=Q(version__gte=1, amount_minor__lte=MAX_AMOUNT_MINOR, currency="TMT"),
                name="taxi_agreement_terms_shape",
            ),
            models.CheckConstraint(
                condition=(
                    Q(rejected_by__isnull=True, rejected_at__isnull=True)
                    | Q(rejected_by__isnull=False, rejected_at__isnull=False)
                ),
                name="taxi_agreement_rejection_shape",
            ),
        )
        ordering = ("version",)

    def __str__(self):
        return str(self.pk)


class TaxiAgreementAcceptance(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    agreement = models.ForeignKey(
        TaxiAgreement, on_delete=models.PROTECT, related_name="acceptances"
    )
    side = models.CharField(max_length=8, choices=TaxiAgreementSide)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    accepted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("agreement", "side"), name="taxi_agreement_one_per_side"
            ),
            models.UniqueConstraint(
                fields=("agreement", "actor"), name="taxi_agreement_one_per_actor"
            ),
            models.CheckConstraint(
                condition=Q(side__in=TaxiAgreementSide.values), name="taxi_acceptance_valid_side"
            ),
        )
        ordering = ("accepted_at", "id")

    def __str__(self):
        return str(self.pk)


class Offer(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    invitation = models.OneToOneField(
        "orders.Invitation", on_delete=models.PROTECT, related_name="taxi_offer"
    )
    agreement = models.OneToOneField(TaxiAgreement, on_delete=models.PROTECT, related_name="offer")
    executor_profile = models.ForeignKey("executors.ExecutorProfile", on_delete=models.PROTECT)
    eta_seconds = models.PositiveIntegerField()
    status = models.CharField(max_length=8, choices=OfferStatus, default=OfferStatus.OPEN)
    created_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=Q(eta_seconds__lte=MAX_ETA_SECONDS, expires_at__gt=F("created_at")),
                name="taxi_offer_time_bounds",
            ),
            models.CheckConstraint(
                condition=(
                    Q(status=OfferStatus.OPEN, resolved_at__isnull=True)
                    | Q(
                        status__in=(OfferStatus.SELECTED, OfferStatus.CLOSED),
                        resolved_at__isnull=False,
                    )
                ),
                name="taxi_offer_resolution_shape",
            ),
        )
        indexes = (models.Index(fields=("status", "expires_at"), name="taxi_offer_expiry"),)

    def __str__(self):
        return str(self.pk)

    @property
    def order_id(self):
        return self.invitation.order_id

    @property
    def search_round(self):
        return self.invitation.search_round.number

    @property
    def executor_id(self):
        return self.invitation.executor_id

    @property
    def agreement_version(self):
        return self.agreement.version

    @property
    def amount_minor(self):
        return self.agreement.amount_minor

    @property
    def currency(self):
        return self.agreement.currency


# Register pricing models in the same Django app and migration graph.
from .pricing_models import TaxiQuote, TaxiTariff  # noqa: E402,F401
