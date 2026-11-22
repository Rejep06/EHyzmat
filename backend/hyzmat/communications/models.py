from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q


class Conversation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    assignment = models.OneToOneField("orders.OrderAssignment", on_delete=models.PROTECT)
    last_sequence = models.PositiveBigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return str(self.pk)


class ConversationParticipant(models.Model):
    conversation = models.ForeignKey(
        Conversation, on_delete=models.PROTECT, related_name="participants"
    )
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    delivered_sequence = models.PositiveBigIntegerField(default=0)
    read_sequence = models.PositiveBigIntegerField(default=0)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("conversation", "user"), name="chat_conversation_participant_unique"
            ),
            models.CheckConstraint(
                condition=Q(read_sequence__lte=F("delivered_sequence")),
                name="chat_read_implies_delivered",
            ),
        )

    def __str__(self):
        return f"{self.conversation_id}:{self.user_id}"


class MessageKind(models.TextChoices):
    TEXT = "TEXT", "Text"
    IMAGE = "IMAGE", "Image"


class Message(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    conversation = models.ForeignKey(
        Conversation, on_delete=models.PROTECT, related_name="messages"
    )
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    client_message_id = models.UUIDField()
    sequence = models.PositiveBigIntegerField()
    kind = models.CharField(max_length=5, choices=MessageKind)
    text = models.CharField(max_length=4000, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("conversation", "sender", "client_message_id"),
                name="chat_message_client_dedup",
            ),
            models.UniqueConstraint(
                fields=("conversation", "sequence"), name="chat_message_sequence_unique"
            ),
            models.CheckConstraint(
                condition=Q(sequence__gte=1), name="chat_message_sequence_positive"
            ),
            models.CheckConstraint(
                condition=(Q(kind=MessageKind.TEXT) & ~Q(text="")) | Q(kind=MessageKind.IMAGE),
                name="chat_message_kind_content",
            ),
        )
        indexes = (models.Index(fields=("conversation", "sender", "created_at")),)

    def __str__(self):
        return str(self.pk)


class Attachment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    client_upload_id = models.UUIDField()
    order = models.ForeignKey(
        "orders.Order", on_delete=models.PROTECT, null=True, blank=True, related_name="photos"
    )
    message = models.OneToOneField(
        Message, on_delete=models.PROTECT, null=True, blank=True, related_name="attachment"
    )
    content_type = models.CharField(max_length=32)
    size_bytes = models.PositiveIntegerField()
    digest = models.CharField(max_length=64)
    local_content = models.BinaryField()
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("owner", "client_upload_id"), name="chat_upload_client_dedup"
            ),
            models.CheckConstraint(
                condition=Q(order__isnull=True) | Q(message__isnull=True),
                name="chat_upload_one_context",
            ),
            models.CheckConstraint(
                condition=Q(size_bytes__gte=1, size_bytes__lte=5 * 1024 * 1024),
                name="chat_upload_size_bound",
            ),
            models.CheckConstraint(
                condition=Q(content_type__in=["image/jpeg", "image/png"]),
                name="chat_upload_image_mime",
            ),
        )
        indexes = (models.Index(fields=("order", "message", "expires_at")),)

    def __str__(self):
        return str(self.pk)
