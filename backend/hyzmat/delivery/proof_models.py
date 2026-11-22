from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q


class ProofStage(models.TextChoices):
    PICKUP = "PICKUP"
    HANDOVER = "HANDOVER"
    RETURN = "RETURN"


class ProofMethod(models.TextChoices):
    CODE = "CODE"
    ALTERNATIVE = "ALTERNATIVE"


class AlternativeReason(models.TextChoices):
    NO_CODE = "NO_CODE"
    NO_NETWORK = "NO_NETWORK"
    NO_PHONE = "NO_PHONE"
    OTHER = "OTHER"


class AlternativeStatus(models.TextChoices):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    STALE = "STALE"


class DeliveryProofRecord(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    assignment = models.ForeignKey("orders.OrderAssignment", on_delete=models.PROTECT)
    stage = models.CharField(max_length=8, choices=ProofStage)

    class Meta:
        abstract = True

    def __str__(self):
        return str(self.pk)


class DeliveryProofChallenge(DeliveryProofRecord):
    agreement = models.ForeignKey("delivery.DeliveryAgreement", on_delete=models.PROTECT)
    code_digest = models.CharField(max_length=64)
    issued_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    invalidated_at = models.DateTimeField(null=True, blank=True)
    consumed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("assignment", "stage"),
                condition=Q(invalidated_at__isnull=True, consumed_at__isnull=True),
                name="delivery_one_live_proof_code",
            ),
            models.CheckConstraint(
                condition=(
                    Q(stage__in=ProofStage.values, expires_at__gt=F("issued_at"))
                    & (Q(invalidated_at__isnull=True) | Q(consumed_at__isnull=True))
                    & (
                        Q(consumed_at__isnull=True)
                        | Q(consumed_at__gte=F("issued_at"), consumed_at__lt=F("expires_at"))
                    )
                ),
                name="delivery_proof_code_state",
            ),
        )
        indexes = (
            models.Index(
                fields=("assignment", "stage", "-issued_at"), name="delivery_proof_issued_idx"
            ),
        )


class DeliveryProofAttempt(DeliveryProofRecord):
    key_digest = models.CharField(max_length=64)
    submitted_at = models.DateTimeField()

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("assignment", "stage", "key_digest"), name="delivery_failed_proof_key"
            ),
            models.CheckConstraint(
                condition=Q(stage__in=ProofStage.values), name="delivery_failed_proof_stage"
            ),
        )
        indexes = (
            models.Index(
                fields=("assignment", "stage", "submitted_at"), name="delivery_proof_attempts_idx"
            ),
        )


class DeliveryProofAlternative(DeliveryProofRecord):
    agreement = models.ForeignKey("delivery.DeliveryAgreement", on_delete=models.PROTECT)
    reason = models.CharField(max_length=10, choices=AlternativeReason)
    evidence = models.CharField(max_length=2000)
    status = models.CharField(
        max_length=8, choices=AlternativeStatus, default=AlternativeStatus.PENDING
    )
    requested_at = models.DateTimeField()
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    review_note = models.CharField(max_length=1000, blank=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("assignment", "stage"),
                condition=Q(status=AlternativeStatus.PENDING),
                name="delivery_one_pending_alt_proof",
            ),
            models.CheckConstraint(
                condition=Q(stage__in=ProofStage.values, reason__in=AlternativeReason.values)
                & ~Q(evidence="")
                & (
                    Q(
                        status=AlternativeStatus.PENDING,
                        reviewed_at__isnull=True,
                        reviewed_by__isnull=True,
                        review_note="",
                    )
                    | Q(
                        status=AlternativeStatus.STALE,
                        reviewed_at__isnull=False,
                        reviewed_by__isnull=True,
                        review_note="",
                    )
                    | (
                        Q(
                            status__in=(AlternativeStatus.APPROVED, AlternativeStatus.REJECTED),
                            reviewed_at__isnull=False,
                            reviewed_by__isnull=False,
                        )
                        & ~Q(review_note="")
                    )
                ),
                name="delivery_alternative_proof_state",
            ),
        )

    @property
    def agreement_version(self):
        return self.agreement.version


class DeliveryProof(DeliveryProofRecord):
    agreement = models.ForeignKey("delivery.DeliveryAgreement", on_delete=models.PROTECT)
    method = models.CharField(max_length=11, choices=ProofMethod)
    challenge = models.OneToOneField(
        DeliveryProofChallenge, on_delete=models.PROTECT, null=True, blank=True
    )
    alternative = models.OneToOneField(
        DeliveryProofAlternative, on_delete=models.PROTECT, null=True, blank=True
    )
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    confirmed_at = models.DateTimeField()

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("assignment", "stage"), name="delivery_one_confirmed_proof"
            ),
            models.UniqueConstraint(
                fields=("assignment",),
                condition=Q(stage__in=(ProofStage.HANDOVER, ProofStage.RETURN)),
                name="delivery_one_terminal_proof",
            ),
            models.CheckConstraint(
                condition=Q(stage__in=ProofStage.values)
                & (
                    Q(method=ProofMethod.CODE, challenge__isnull=False, alternative__isnull=True)
                    | Q(
                        method=ProofMethod.ALTERNATIVE,
                        challenge__isnull=True,
                        alternative__isnull=False,
                    )
                ),
                name="delivery_confirmed_proof_method",
            ),
        )

    @property
    def agreement_version(self):
        return self.agreement.version
