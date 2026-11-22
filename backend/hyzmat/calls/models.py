from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q


class CallStatus(models.TextChoices):
    INVITE = "INVITE"
    RINGING = "RINGING"
    ACCEPTED = "ACCEPTED"
    CONNECTED = "CONNECTED"
    ENDED = "ENDED"
    MISSED = "MISSED"
    FAILED = "FAILED"


LIVE_CALLS = (CallStatus.INVITE, CallStatus.RINGING, CallStatus.ACCEPTED, CallStatus.CONNECTED)
SIGNALING_CALLS = (CallStatus.ACCEPTED, CallStatus.CONNECTED)


class CallEndReason(models.TextChoices):
    ENDED_BY_PARTICIPANT = "ENDED_BY_PARTICIPANT"
    DECLINED = "DECLINED"
    INVITE_TIMEOUT = "INVITE_TIMEOUT"
    MEDIA_UNAVAILABLE = "MEDIA_UNAVAILABLE"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    PARTICIPANT_UNAVAILABLE = "PARTICIPANT_UNAVAILABLE"
    DURATION_LIMIT = "DURATION_LIMIT"


class CallAction(models.TextChoices):
    RING = "RING"
    ACCEPT = "ACCEPT"
    DECLINE = "DECLINE"
    MEDIA_CONNECTED = "MEDIA_CONNECTED"
    MEDIA_FAILED = "MEDIA_FAILED"
    END = "END"


class Call(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    conversation = models.ForeignKey("communications.Conversation", on_delete=models.PROTECT)
    caller = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    callee = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    caller_device_id = models.UUIDField()
    callee_device_id = models.UUIDField(null=True, blank=True)
    invite_key = models.UUIDField()
    status = models.CharField(max_length=9, choices=CallStatus, default=CallStatus.INVITE)
    version = models.PositiveIntegerField(default=1)
    reason = models.CharField(max_length=24, choices=CallEndReason, blank=True)
    caller_connected = models.BooleanField(default=False)
    callee_connected = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    deadline_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = (
            models.Index(fields=("caller", "-created_at")),
            models.Index(fields=("callee", "-created_at")),
            models.Index(
                fields=("deadline_at", "id"),
                condition=Q(status__in=LIVE_CALLS),
                name="calls_due_idx",
            ),
        )
        constraints = (
            models.UniqueConstraint(
                fields=("caller", "invite_key"), name="calls_invite_key_unique"
            ),
            models.UniqueConstraint(
                fields=("conversation",),
                condition=Q(status__in=LIVE_CALLS),
                name="calls_live_conversation_unique",
            ),
            models.CheckConstraint(condition=~Q(caller=F("callee")), name="calls_distinct_users"),
            models.CheckConstraint(condition=Q(version__gte=1), name="calls_positive_version"),
            models.CheckConstraint(
                condition=(
                    Q(status__in=LIVE_CALLS, ended_at__isnull=True, reason="")
                    | Q(
                        status__in=(CallStatus.ENDED, CallStatus.MISSED, CallStatus.FAILED),
                        ended_at__isnull=False,
                        reason__in=CallEndReason.values,
                    )
                ),
                name="calls_terminal_reason",
            ),
            models.CheckConstraint(
                condition=~Q(status__in=SIGNALING_CALLS) | Q(callee_device_id__isnull=False),
                name="calls_accepted_device",
            ),
            models.CheckConstraint(
                condition=~Q(status=CallStatus.CONNECTED)
                | Q(caller_connected=True, callee_connected=True),
                name="calls_connected_reports",
            ),
        )

    def __str__(self):
        return str(self.pk)


class CallCommand(models.Model):
    call = models.ForeignKey(Call, on_delete=models.CASCADE)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    device_id = models.UUIDField()
    key = models.UUIDField()
    action = models.CharField(max_length=16, choices=CallAction)
    expected_version = models.PositiveIntegerField()

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("call", "actor", "key"), name="calls_command_key_unique"
            ),
        )

    def __str__(self):
        return str(self.pk)


class SignalKind(models.TextChoices):
    OFFER = "offer"
    ANSWER = "answer"
    CANDIDATE = "candidate"


class CallSignal(models.Model):
    call = models.ForeignKey(Call, on_delete=models.CASCADE, related_name="signals")
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    client_signal_id = models.UUIDField()
    sequence = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=9, choices=SignalKind)
    payload = models.JSONField()
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("call", "sequence"), name="calls_signal_sequence_unique"
            ),
            models.UniqueConstraint(
                fields=("call", "sender", "client_signal_id"), name="calls_signal_client_key_unique"
            ),
        )

    def __str__(self):
        return str(self.pk)
