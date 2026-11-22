from uuid import uuid4

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models import Q
from django.utils import timezone


class EventTopic(models.TextChoices):
    ORDER_PUBLISHED = "order.published", "Order published"
    ORDER_ASSIGNED = "order.assigned", "Order assigned"
    ORDER_UPDATED = "order.updated", "Order updated"
    ORDER_CANCELLED = "order.cancelled", "Order cancelled"
    DELIVERY_DELIVERED = "delivery.delivered", "Delivery handed over"
    DELIVERY_RETURNED = "delivery.returned", "Delivery returned"
    APPOINTMENT_BOOKED = "appointment.booked", "Appointment booked"
    APPOINTMENT_RESCHEDULED = "appointment.rescheduled", "Appointment rescheduled"
    APPOINTMENT_CANCELLED = "appointment.cancelled", "Appointment cancelled"
    APPOINTMENT_REMINDER = "appointment.reminder", "Appointment reminder"
    OFFER_CREATED = "offer.created", "Offer created"
    AGREEMENT_PROPOSED = "agreement.proposed", "Agreement proposed"
    AGREEMENT_ACCEPTED = "agreement.accepted", "Agreement accepted"
    MESSAGE_CREATED = "message.created", "Message created"
    VACANCY_PUBLISHED = "vacancy.published", "Vacancy published"
    VACANCY_CLOSED = "vacancy.closed", "Vacancy closed"
    JOB_APPLICATION_CREATED = "job.application.created", "Job application created"
    JOB_APPLICATION_UPDATED = "job.application.updated", "Job application updated"
    JOB_MESSAGE_CREATED = "job.message.created", "Job message created"
    CALL_UPDATED = "call.updated", "Call updated"
    COMPLAINT_UPDATED = "complaint.updated", "Complaint updated"
    RESTRICTION_UPDATED = "restriction.updated", "Restriction updated"
    REMEDIAL_UPDATED = "remedial.updated", "Remedial visit updated"
    ENTITLEMENTS_CHANGED = "entitlements.changed", "Entitlements changed"
    COVERAGE_UPDATED = "coverage.updated", "Coverage updated"


VACANCY_TOPICS = (EventTopic.VACANCY_PUBLISHED, EventTopic.VACANCY_CLOSED)
APPLICATION_TOPICS = (EventTopic.JOB_APPLICATION_CREATED, EventTopic.JOB_APPLICATION_UPDATED)
JOB_TOPICS = (*VACANCY_TOPICS, *APPLICATION_TOPICS, EventTopic.JOB_MESSAGE_CREATED)
CONVERSATION_TOPICS = (
    EventTopic.MESSAGE_CREATED,
    EventTopic.JOB_MESSAGE_CREATED,
    EventTopic.CALL_UPDATED,
)
PRIVATE_TOPICS = (
    EventTopic.COMPLAINT_UPDATED,
    EventTopic.RESTRICTION_UPDATED,
    EventTopic.ENTITLEMENTS_CHANGED,
)


class OutboxEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    topic = models.CharField(max_length=40, choices=EventTopic)
    entity_id = models.UUIDField()
    entity_version = models.PositiveIntegerField()
    order_id = models.UUIDField(null=True)
    vacancy_id = models.UUIDField(null=True)
    application_id = models.UUIDField(null=True)
    conversation_id = models.UUIDField(null=True)
    actor_id = models.UUIDField(null=True)
    correlation_id = models.UUIDField(null=True)
    recipient_ids = ArrayField(models.UUIDField(), default=list)
    occurred_at = models.DateTimeField(default=timezone.now, editable=False)
    published_at = models.DateTimeField(null=True)

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=Q(entity_version__gt=0), name="outbox_positive_entity_version"
            ),
            models.CheckConstraint(
                condition=~Q(topic=EventTopic.ENTITLEMENTS_CHANGED)
                | Q(
                    recipient_ids__len=1,
                    recipient_ids__0__isnull=False,
                    recipient_ids__0=models.F("entity_id"),
                ),
                name="outbox_entitlements_owner_only",
            ),
            models.CheckConstraint(
                condition=(
                    Q(topic__in=CONVERSATION_TOPICS, conversation_id__isnull=False)
                    | (~Q(topic__in=CONVERSATION_TOPICS) & Q(conversation_id__isnull=True))
                ),
                name="outbox_message_scope",
            ),
            models.CheckConstraint(
                condition=(
                    Q(order_id__isnull=False, vacancy_id__isnull=True, application_id__isnull=True)
                    & ~Q(topic__in=(*JOB_TOPICS, *PRIVATE_TOPICS))
                )
                | (
                    Q(order_id__isnull=True, vacancy_id__isnull=False)
                    & (
                        Q(topic__in=VACANCY_TOPICS, application_id__isnull=True)
                        | Q(
                            topic__in=(*APPLICATION_TOPICS, EventTopic.JOB_MESSAGE_CREATED),
                            application_id__isnull=False,
                        )
                    )
                )
                | Q(
                    topic__in=PRIVATE_TOPICS,
                    order_id__isnull=True,
                    vacancy_id__isnull=True,
                    application_id__isnull=True,
                ),
                name="outbox_domain_scope",
            ),
        )
        indexes = (
            models.Index(
                fields=("occurred_at", "id"),
                condition=Q(published_at__isnull=True),
                name="outbox_pending_created",
            ),
            models.Index(
                fields=("entity_id", "correlation_id", "-occurred_at", "-id"),
                condition=Q(topic=EventTopic.ENTITLEMENTS_CHANGED, correlation_id__isnull=False),
                name="outbox_entitlement_notice",
            ),
        )

    def __str__(self):
        return str(self.pk)


class EventDelivery(models.Model):
    event = models.ForeignKey(OutboxEvent, on_delete=models.PROTECT)
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("event", "recipient"), name="event_one_delivery_per_recipient"
            ),
        )
        indexes = (models.Index(fields=("recipient", "id"), name="event_recipient_cursor"),)

    def __str__(self):
        return str(self.pk)


class PushPreference(models.Model):
    device = models.OneToOneField("accounts.Device", on_delete=models.CASCADE)
    enabled = models.BooleanField(default=False)
    sms_fallback_enabled = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=Q(sms_fallback_enabled=False) | Q(enabled=True),
                name="push_fallback_requires_opt_in",
            ),
        )

    def __str__(self):
        return str(self.device_id)


class PushState(models.TextChoices):
    PENDING = "PENDING", "Pending"
    SENT = "SENT", "Sent"
    SKIPPED = "SKIPPED", "Skipped"
    FAILED = "FAILED", "Failed"


class PushDelivery(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    delivery = models.ForeignKey(EventDelivery, on_delete=models.CASCADE)
    device = models.ForeignKey("accounts.Device", on_delete=models.CASCADE)
    state = models.CharField(max_length=7, choices=PushState, default=PushState.PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("delivery", "device"), name="push_once_per_delivery_device"
            ),
            models.CheckConstraint(
                condition=Q(attempts__lte=3, state__in=PushState.values),
                name="push_valid_state_attempts",
            ),
        )
        indexes = (
            models.Index(
                fields=("next_attempt_at", "id"),
                condition=Q(state=PushState.PENDING),
                name="push_pending_attempt",
            ),
        )

    def __str__(self):
        return str(self.pk)


class PushSmsFallback(models.Model):
    delivery = models.OneToOneField(EventDelivery, on_delete=models.CASCADE)
    attempted_at = models.DateTimeField(default=timezone.now)
    sent = models.BooleanField(default=False)

    def __str__(self):
        return str(self.delivery_id)
