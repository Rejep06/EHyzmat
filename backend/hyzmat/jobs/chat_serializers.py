from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from .application_models import JobApplicationActorRole
from .chat_models import MAX_JOB_MESSAGE_LENGTH
from .http import JobInputSerializer

JOB_MESSAGE_KINDS = ("TEXT",)


class JobConversationSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    application_id = serializers.UUIDField(read_only=True)
    last_sequence = serializers.IntegerField(read_only=True)
    can_send = serializers.BooleanField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)


class JobConversationPageSerializer(serializers.Serializer):
    results = JobConversationSerializer(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class JobMessageCreateSerializer(JobInputSerializer):
    client_message_id = serializers.UUIDField()
    text = serializers.CharField(max_length=MAX_JOB_MESSAGE_LENGTH)


class JobMessageSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    client_message_id = serializers.SerializerMethodField()
    sequence = serializers.IntegerField(read_only=True)
    kind = serializers.ChoiceField(choices=JOB_MESSAGE_KINDS, default="TEXT", read_only=True)
    text = serializers.CharField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    is_mine = serializers.SerializerMethodField()
    sender_side = serializers.SerializerMethodField()
    delivered = serializers.SerializerMethodField()
    read = serializers.SerializerMethodField()

    @extend_schema_field(serializers.UUIDField(allow_null=True))
    def get_client_message_id(self, obj) -> str | None:
        return str(obj.client_message_id) if self.get_is_mine(obj) else None

    def get_is_mine(self, obj) -> bool:
        return obj.sender_id == self.context["actor_id"]

    @extend_schema_field(serializers.ChoiceField(choices=JobApplicationActorRole.choices))
    def get_sender_side(self, obj) -> str:
        return (
            JobApplicationActorRole.CANDIDATE
            if obj.sender_id == self.context["candidate_id"]
            else JobApplicationActorRole.EMPLOYER
        )

    def _recipient(self, obj):
        return self.context["peer" if self.get_is_mine(obj) else "own"]

    def get_delivered(self, obj) -> bool:
        recipient = self._recipient(obj)
        return recipient is not None and recipient.delivered_sequence >= obj.sequence

    def get_read(self, obj) -> bool:
        recipient = self._recipient(obj)
        return recipient is not None and recipient.read_sequence >= obj.sequence


class JobMessagePageSerializer(serializers.Serializer):
    results = JobMessageSerializer(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class JobReceiptsInputSerializer(JobInputSerializer):
    delivered_message_id = serializers.UUIDField(required=False)
    read_message_id = serializers.UUIDField(required=False)

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError("Укажите доставленное или прочитанное сообщение.")
        return attrs


class JobReceiptsSerializer(serializers.Serializer):
    delivered_sequence = serializers.IntegerField(read_only=True)
    read_sequence = serializers.IntegerField(read_only=True)
