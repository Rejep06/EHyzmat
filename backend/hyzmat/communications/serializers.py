from rest_framework import serializers

from .models import Attachment, MessageKind


class ConversationSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    order_id = serializers.UUIDField(source="assignment.order_id", read_only=True)
    assignment_id = serializers.UUIDField(read_only=True)
    last_sequence = serializers.IntegerField(read_only=True)
    can_send = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField(read_only=True)

    def get_can_send(self, obj) -> bool:
        return obj.assignment.released_at is None


class ConversationPageSerializer(serializers.Serializer):
    results = ConversationSerializer(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class AttachmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Attachment
        fields = ("id", "content_type", "size_bytes", "created_at")
        read_only_fields = fields


class AttachmentUploadSerializer(serializers.Serializer):
    client_upload_id = serializers.UUIDField()
    file = serializers.FileField()


class MessageCreateSerializer(serializers.Serializer):
    client_message_id = serializers.UUIDField()
    text = serializers.CharField(max_length=4000, allow_blank=True, required=False, default="")
    attachment_id = serializers.UUIDField(required=False, allow_null=True)

    def validate(self, attrs):
        if not attrs["text"] and not attrs.get("attachment_id"):
            raise serializers.ValidationError("Укажите текст сообщения или фотографию.")
        return attrs


class MessageSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    client_message_id = serializers.UUIDField(read_only=True)
    sender_id = serializers.UUIDField(read_only=True)
    sequence = serializers.IntegerField(read_only=True)
    kind = serializers.ChoiceField(choices=MessageKind.choices, read_only=True)
    text = serializers.CharField(allow_blank=True, read_only=True)
    attachment = AttachmentSerializer(read_only=True, allow_null=True)
    created_at = serializers.DateTimeField(read_only=True)
    delivered = serializers.SerializerMethodField()
    read = serializers.SerializerMethodField()

    def _recipient(self, obj):
        return self.context["peer" if obj.sender_id == self.context["actor_id"] else "own"]

    def get_delivered(self, obj) -> bool:
        recipient = self._recipient(obj)
        return recipient is not None and recipient.delivered_sequence >= obj.sequence

    def get_read(self, obj) -> bool:
        recipient = self._recipient(obj)
        return recipient is not None and recipient.read_sequence >= obj.sequence


class MessagePageSerializer(serializers.Serializer):
    results = MessageSerializer(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class ReceiptsInputSerializer(serializers.Serializer):
    delivered_message_id = serializers.UUIDField(required=False)
    read_message_id = serializers.UUIDField(required=False)

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError("Укажите доставленное или прочитанное сообщение.")
        return attrs


class ReceiptsSerializer(serializers.Serializer):
    delivered_sequence = serializers.IntegerField(read_only=True)
    read_sequence = serializers.IntegerField(read_only=True)
