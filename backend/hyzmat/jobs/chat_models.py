from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q

MAX_JOB_MESSAGE_LENGTH = 4000


class JobConversation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    application = models.OneToOneField(
        "jobs.JobApplication", on_delete=models.PROTECT, related_name="job_conversation"
    )
    last_sequence = models.PositiveBigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return str(self.pk)


class JobConversationParticipant(models.Model):
    conversation = models.ForeignKey(
        JobConversation, on_delete=models.PROTECT, related_name="participants"
    )
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    delivered_sequence = models.PositiveBigIntegerField(default=0)
    read_sequence = models.PositiveBigIntegerField(default=0)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("conversation", "user"), name="jobs_chat_unique_participant"
            ),
            models.CheckConstraint(
                condition=Q(read_sequence__lte=F("delivered_sequence")),
                name="jobs_chat_read_implies_delivered",
            ),
        )

    def __str__(self):
        return f"{self.conversation_id}:{self.user_id}"


class JobMessage(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    conversation = models.ForeignKey(
        JobConversation, on_delete=models.PROTECT, related_name="messages"
    )
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    client_message_id = models.UUIDField()
    sequence = models.PositiveBigIntegerField()
    text = models.CharField(max_length=MAX_JOB_MESSAGE_LENGTH)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("conversation", "sender", "client_message_id"),
                name="jobs_chat_message_client_dedup",
            ),
            models.UniqueConstraint(
                fields=("conversation", "sequence"), name="jobs_chat_message_sequence"
            ),
            models.CheckConstraint(
                condition=Q(sequence__gte=1) & ~Q(text=""), name="jobs_chat_message_content"
            ),
        )
        indexes = (models.Index(fields=("conversation", "sender", "created_at")),)

    def __str__(self):
        return str(self.pk)
