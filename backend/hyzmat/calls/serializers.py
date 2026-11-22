from rest_framework import serializers

from .models import CallAction, CallEndReason, CallStatus
from .services import actions_for


class CallInviteSerializer(serializers.Serializer):
    conversation_id = serializers.UUIDField()


class CallActionInputSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=CallAction)


class CallSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    conversation_id = serializers.UUIDField(read_only=True)
    caller_id = serializers.UUIDField(read_only=True)
    callee_id = serializers.UUIDField(read_only=True)
    status = serializers.ChoiceField(choices=CallStatus, read_only=True)
    reason = serializers.ChoiceField(choices=CallEndReason, allow_blank=True, read_only=True)
    version = serializers.IntegerField(min_value=1, read_only=True)
    available_actions = serializers.ListField(
        child=serializers.ChoiceField(choices=CallAction), read_only=True
    )
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)
    deadline_at = serializers.DateTimeField(read_only=True)
    ended_at = serializers.DateTimeField(allow_null=True, read_only=True)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["available_actions"] = actions_for(
            instance, self.context["user"], self.context["device_id"]
        )
        return data


class CallPageSerializer(serializers.Serializer):
    results = CallSerializer(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class CallIceServerSerializer(serializers.Serializer):
    urls = serializers.ListField(child=serializers.CharField(), read_only=True)
    username = serializers.CharField(read_only=True)
    credential = serializers.CharField(read_only=True)


class CallRelaySerializer(serializers.Serializer):
    ice_servers = CallIceServerSerializer(many=True, read_only=True)
    ice_transport_policy = serializers.ChoiceField(choices=["relay"], read_only=True)
    expires_at = serializers.DateTimeField(read_only=True)
