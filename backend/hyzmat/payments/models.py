from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

MAX_MONEY = 10**12


class PaymentIntentStatus(models.TextChoices):
    PENDING = "PENDING"
    EXPIRED = "EXPIRED"
    CONFIRMED = "CONFIRMED"
    PARTIALLY_REFUNDED = "PARTIALLY_REFUNDED"
    REFUNDED = "REFUNDED"


class PaymentEventKind(models.TextChoices):
    CAPTURED = "CAPTURED"
    REFUNDED = "REFUNDED"


class PaymentEventOutcome(models.TextChoices):
    WAITING_CAPTURE = "WAITING_CAPTURE"
    APPLIED = "APPLIED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"


class PaymentIntent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    plan_version = models.ForeignKey("billing.PlanVersion", on_delete=models.PROTECT)
    key = models.UUIDField()
    provider = models.CharField(max_length=32)
    payee = models.CharField(max_length=128)
    amount_minor = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3, default="TMT")
    is_test = models.BooleanField(default=False)
    status = models.CharField(
        max_length=18, choices=PaymentIntentStatus.choices, default=PaymentIntentStatus.PENDING
    )
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    expires_at = models.DateTimeField()

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("user", "key"), name="payments_intent_key"),
            models.CheckConstraint(
                condition=Q(
                    amount_minor__gt=0,
                    currency="TMT",
                    version__gte=1,
                    expires_at__gt=F("created_at"),
                    status__in=PaymentIntentStatus.values,
                ),
                name="payments_intent_terms",
            ),
        )
        indexes = (
            models.Index(
                fields=("expires_at", "id"),
                condition=Q(status=PaymentIntentStatus.PENDING),
                name="payments_intent_expiry",
            ),
        )

    def __str__(self):
        return str(self.pk)


class PaymentWebhookEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    intent = models.ForeignKey(PaymentIntent, on_delete=models.PROTECT)
    provider = models.CharField(max_length=32)
    external_event_id = models.CharField(max_length=128)
    external_transaction_id = models.CharField(max_length=128)
    external_refund_id = models.CharField(max_length=128, blank=True)
    kind = models.CharField(max_length=10, choices=PaymentEventKind.choices)
    amount_minor = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3)
    payee = models.CharField(max_length=128)
    fee_minor = models.PositiveBigIntegerField(default=0)
    insurance_transit_minor = models.PositiveBigIntegerField(default=0)
    fingerprint = models.CharField(max_length=64)
    occurred_at = models.DateTimeField()
    received_at = models.DateTimeField(default=timezone.now, editable=False)
    outcome = models.CharField(max_length=15, choices=PaymentEventOutcome.choices)
    result_code = models.CharField(max_length=40, blank=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("provider", "external_event_id"), name="payments_webhook_event_unique"
            ),
            models.CheckConstraint(
                condition=Q(amount_minor__gt=0, outcome__in=PaymentEventOutcome.values)
                & (
                    Q(kind=PaymentEventKind.CAPTURED, external_refund_id="")
                    | (
                        Q(
                            kind=PaymentEventKind.REFUNDED,
                            fee_minor=0,
                            insurance_transit_minor=0,
                        )
                        & ~Q(external_refund_id="")
                    )
                ),
                name="payments_webhook_shape",
            ),
            models.CheckConstraint(
                condition=(
                    (Q(outcome=PaymentEventOutcome.REVIEW_REQUIRED) & ~Q(result_code=""))
                    | (~Q(outcome=PaymentEventOutcome.REVIEW_REQUIRED) & Q(result_code=""))
                ),
                name="payments_webhook_disposition",
            ),
        )
        indexes = (
            models.Index(
                fields=("intent", "occurred_at", "id"),
                condition=Q(outcome=PaymentEventOutcome.WAITING_CAPTURE),
                name="payments_webhook_waiting",
            ),
        )

    def __str__(self):
        return str(self.pk)


class PaymentTransaction(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    intent = models.OneToOneField(
        PaymentIntent, on_delete=models.PROTECT, related_name="transaction"
    )
    event = models.OneToOneField(PaymentWebhookEvent, on_delete=models.PROTECT)
    provider = models.CharField(max_length=32)
    external_transaction_id = models.CharField(max_length=128)
    amount_minor = models.PositiveBigIntegerField()
    fee_minor = models.PositiveBigIntegerField(default=0)
    insurance_transit_minor = models.PositiveBigIntegerField(default=0)
    currency = models.CharField(max_length=3)
    confirmed_at = models.DateTimeField()
    is_test = models.BooleanField(default=False)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("provider", "external_transaction_id"),
                name="payments_external_transaction_unique",
            ),
            models.CheckConstraint(
                condition=Q(
                    currency="TMT",
                    amount_minor__gt=0,
                    amount_minor__gte=F("fee_minor") + F("insurance_transit_minor"),
                ),
                name="payments_transaction_terms",
            ),
        )
        indexes = (models.Index(fields=("is_test", "confirmed_at", "id")),)

    def __str__(self):
        return str(self.pk)


class PaymentRefund(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    payment = models.ForeignKey(
        PaymentTransaction, on_delete=models.PROTECT, related_name="refunds"
    )
    event = models.OneToOneField(PaymentWebhookEvent, on_delete=models.PROTECT)
    provider = models.CharField(max_length=32)
    external_refund_id = models.CharField(max_length=128)
    amount_minor = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3)
    confirmed_at = models.DateTimeField()
    is_test = models.BooleanField(default=False)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("provider", "external_refund_id"), name="payments_external_refund_unique"
            ),
            models.CheckConstraint(
                condition=Q(currency="TMT", amount_minor__gt=0),
                name="payments_refund_terms",
            ),
        )
        indexes = (models.Index(fields=("is_test", "confirmed_at", "id")),)

    def __str__(self):
        return str(self.pk)


class SavedCardBrand(models.TextChoices):
    VISA = "VISA"
    MASTERCARD = "MASTERCARD"
    OTHER = "OTHER"


class SavedCardDescriptor(models.Model):
    """A user-entered label without any connection to settlement or tokenization."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    key = models.UUIDField()
    brand = models.CharField(max_length=10, choices=SavedCardBrand.choices, blank=True)
    last4 = models.PositiveSmallIntegerField(null=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    deleted_at = models.DateTimeField(null=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("user", "key"), name="payments_card_descriptor_key"),
            models.CheckConstraint(
                condition=(
                    Q(
                        deleted_at__isnull=True,
                        brand__in=SavedCardBrand.values,
                        last4__isnull=False,
                        last4__gte=0,
                        last4__lte=9999,
                    )
                    | Q(
                        deleted_at__gte=F("created_at"),
                        deleted_at__isnull=False,
                        brand="",
                        last4__isnull=True,
                    )
                ),
                name="payments_card_descriptor_shape",
            ),
        )
        indexes = (
            models.Index(fields=("user", "created_at"), name="payments_card_creation_limit"),
            models.Index(
                fields=("deleted_at", "id"),
                condition=Q(deleted_at__isnull=False),
                name="payments_card_purge",
            ),
        )

    def __str__(self):
        return str(self.pk)


class HostedCheckout(models.Model):
    """Private redirect record. This is not a receipt or a payment confirmation."""

    intent = models.OneToOneField(PaymentIntent, primary_key=True, on_delete=models.PROTECT)
    session_id = models.CharField(max_length=128)
    checkout_url = models.URLField(max_length=2048)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
