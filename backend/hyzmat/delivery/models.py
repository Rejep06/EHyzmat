from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from .policy_models import DeliveryPolicy as DeliveryPolicy
from .proof_models import (
    DeliveryProof as DeliveryProof,
)
from .proof_models import (
    DeliveryProofAlternative as DeliveryProofAlternative,
)
from .proof_models import (
    DeliveryProofAttempt as DeliveryProofAttempt,
)
from .proof_models import (
    DeliveryProofChallenge as DeliveryProofChallenge,
)

MAX_AMOUNT_MINOR = 10**12


class DeliveryPhase(models.TextChoices):
    WAITING_PICKUP = "WAITING_PICKUP"
    PICKED_UP = "PICKED_UP"
    IN_TRANSIT = "IN_TRANSIT"
    RECIPIENT_UNAVAILABLE = "RECIPIENT_UNAVAILABLE"
    RETURNING = "RETURNING"
    DELIVERED = "DELIVERED"
    RETURNED = "RETURNED"


class DeliveryOutcome(models.TextChoices):
    DELIVERED = "DELIVERED"
    RETURNED = "RETURNED"


class DeliveryPayer(models.TextChoices):
    SENDER = "SENDER"
    RECIPIENT = "RECIPIENT"


class DeliveryAgreementKind(models.TextChoices):
    DELIVERY = "DELIVERY"
    AMENDMENT = "AMENDMENT"
    RETURN = "RETURN"


class DeliveryAgreementSide(models.TextChoices):
    CLIENT = "CLIENT"
    EXECUTOR = "EXECUTOR"


class DeliveryContactChannel(models.TextChoices):
    PHONE = "PHONE"
    CHAT = "CHAT"
    IN_PERSON = "IN_PERSON"


class DeliveryContactResult(models.TextChoices):
    NO_ANSWER = "NO_ANSWER"
    UNREACHABLE = "UNREACHABLE"
    REFUSED = "REFUSED"
    CONTACTED = "CONTACTED"


class DeliveryIncidentKind(models.TextChoices):
    LOST = "LOST"
    DAMAGED = "DAMAGED"


class DeliveryDetails(models.Model):
    order = models.OneToOneField(
        "orders.Order", on_delete=models.PROTECT, primary_key=True, related_name="delivery"
    )
    policy = models.ForeignKey("delivery.DeliveryPolicy", on_delete=models.PROTECT)
    phase = models.CharField(
        max_length=24, choices=DeliveryPhase, default=DeliveryPhase.WAITING_PICKUP
    )
    pickup = models.JSONField()
    dropoff = models.JSONField()
    sender = models.JSONField()
    recipient = models.JSONField()
    parcel = models.JSONField()
    comment = models.CharField(max_length=800, blank=True)
    en_route_at = models.DateTimeField(null=True, blank=True)
    arrived_at = models.DateTimeField(null=True, blank=True)
    picked_up_at = models.DateTimeField(null=True, blank=True)
    in_transit_at = models.DateTimeField(null=True, blank=True)
    waiting_since = models.DateTimeField(null=True, blank=True)
    recipient_unavailable_at = models.DateTimeField(null=True, blank=True)
    recipient_unavailable_reason = models.CharField(max_length=800, blank=True)
    returning_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=800, blank=True)
    outcome = models.CharField(  # noqa: DJ001 - null denotes no delivery outcome
        max_length=12, choices=DeliveryOutcome, null=True, blank=True
    )

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=(
                    Q(phase=DeliveryPhase.WAITING_PICKUP, picked_up_at__isnull=True)
                    | Q(picked_up_at__isnull=False, phase__in=DeliveryPhase.values[1:])
                ),
                name="delivery_custody_phase_shape",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        phase__in=DeliveryPhase.values[:-2],
                        outcome__isnull=True,
                        ended_at__isnull=True,
                    )
                    | Q(
                        phase=DeliveryPhase.DELIVERED,
                        outcome=DeliveryOutcome.DELIVERED,
                        outcome__isnull=False,
                        ended_at__isnull=False,
                    )
                    | Q(
                        phase=DeliveryPhase.RETURNED,
                        outcome=DeliveryOutcome.RETURNED,
                        outcome__isnull=False,
                        ended_at__isnull=False,
                    )
                ),
                name="delivery_terminal_outcome_shape",
            ),
            models.CheckConstraint(
                condition=(
                    Q(cancelled_at__isnull=True, cancel_reason="")
                    | Q(
                        ~Q(cancel_reason=""),
                        cancelled_at__isnull=False,
                        phase=DeliveryPhase.WAITING_PICKUP,
                    )
                ),
                name="delivery_cancellation_shape",
            ),
            models.CheckConstraint(
                condition=(
                    Q(waiting_since__isnull=True, recipient_unavailable_at__isnull=True)
                    | Q(
                        waiting_since__isnull=False,
                        recipient_unavailable_at__isnull=False,
                        recipient_unavailable_at__gte=F("waiting_since"),
                    )
                ),
                name="delivery_wait_period_shape",
            ),
        )

    def __str__(self):
        return str(self.pk)


class DeliveryAgreement(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    order = models.ForeignKey(
        "orders.Order", on_delete=models.PROTECT, related_name="delivery_agreements"
    )
    version = models.PositiveIntegerField()
    kind = models.CharField(max_length=12, choices=DeliveryAgreementKind)
    amount_minor = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3, default="TMT")
    payer = models.CharField(max_length=12, choices=DeliveryPayer)
    return_amount_minor = models.PositiveBigIntegerField(null=True, blank=True)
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
            models.UniqueConstraint(fields=("order", "version"), name="delivery_agreement_version"),
            models.CheckConstraint(
                condition=Q(
                    version__gte=1,
                    amount_minor__lte=MAX_AMOUNT_MINOR,
                    currency="TMT",
                    payer__in=DeliveryPayer.values,
                ),
                name="delivery_agreement_terms_shape",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        kind=DeliveryAgreementKind.RETURN,
                        return_amount_minor__isnull=False,
                        return_amount_minor__lte=MAX_AMOUNT_MINOR,
                    )
                    | Q(
                        kind__in=(DeliveryAgreementKind.DELIVERY, DeliveryAgreementKind.AMENDMENT),
                        return_amount_minor__isnull=True,
                    )
                ),
                name="delivery_agreement_return_shape",
            ),
            models.CheckConstraint(
                condition=(
                    Q(rejected_by__isnull=True, rejected_at__isnull=True)
                    | Q(rejected_by__isnull=False, rejected_at__isnull=False)
                ),
                name="delivery_agreement_rejection_shape",
            ),
        )
        ordering = ("version",)

    def __str__(self):
        return str(self.pk)


class DeliveryAgreementAcceptance(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    agreement = models.ForeignKey(
        DeliveryAgreement, on_delete=models.PROTECT, related_name="acceptances"
    )
    side = models.CharField(max_length=8, choices=DeliveryAgreementSide)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    accepted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("agreement", "side"), name="delivery_agreement_one_per_side"
            ),
            models.UniqueConstraint(
                fields=("agreement", "actor"), name="delivery_agreement_one_per_actor"
            ),
            models.CheckConstraint(
                condition=Q(side__in=DeliveryAgreementSide.values),
                name="delivery_acceptance_valid_side",
            ),
        )
        ordering = ("accepted_at", "id")

    def __str__(self):
        return str(self.pk)


class DeliveryContactAttempt(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    order = models.ForeignKey(
        "orders.Order", on_delete=models.PROTECT, related_name="delivery_contact_attempts"
    )
    agreement = models.ForeignKey(DeliveryAgreement, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    channel = models.CharField(max_length=12, choices=DeliveryContactChannel)
    result = models.CharField(max_length=12, choices=DeliveryContactResult)
    note = models.CharField(max_length=800, blank=True)
    occurred_at = models.DateTimeField()

    class Meta:
        indexes = (models.Index(fields=("order", "occurred_at", "id")),)
        constraints = (
            models.CheckConstraint(
                condition=Q(
                    channel__in=DeliveryContactChannel.values,
                    result__in=DeliveryContactResult.values,
                ),
                name="delivery_contact_attempt_choices",
            ),
        )

    def __str__(self):
        return str(self.pk)


class DeliveryIncident(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    order = models.ForeignKey(
        "orders.Order", on_delete=models.PROTECT, related_name="delivery_incidents"
    )
    agreement = models.ForeignKey(DeliveryAgreement, on_delete=models.PROTECT)
    assignment = models.ForeignKey("orders.OrderAssignment", on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    kind = models.CharField(max_length=8, choices=DeliveryIncidentKind)
    phase = models.CharField(max_length=24, choices=DeliveryPhase)
    description = models.CharField(max_length=1000)
    occurred_at = models.DateTimeField()

    class Meta:
        indexes = (models.Index(fields=("order", "occurred_at", "id")),)
        constraints = (
            models.CheckConstraint(
                condition=Q(
                    ~Q(description=""),
                    kind__in=DeliveryIncidentKind.values,
                    phase__in=DeliveryPhase.values[1:],
                ),
                name="delivery_incident_shape",
            ),
        )

    def __str__(self):
        return str(self.pk)
