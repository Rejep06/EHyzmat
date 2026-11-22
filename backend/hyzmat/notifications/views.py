from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.core.views import ErrorEnvelopeSerializer

from .inbox import delivery_position, read_deliveries
from .models import EventTopic, PushPreference
from .push import push_provider, set_preference, sms_fallback_available


class NotificationQuerySerializer(serializers.Serializer):
    after = serializers.UUIDField(required=False)
    limit = serializers.IntegerField(required=False, default=50, min_value=1, max_value=100)


class NotificationPayloadSerializer(serializers.Serializer):
    order_id = serializers.UUIDField(required=False)
    conversation_id = serializers.UUIDField(required=False)
    vacancy_id = serializers.UUIDField(required=False)


class NotificationEventSerializer(serializers.Serializer):
    event_id = serializers.UUIDField()
    type = serializers.ChoiceField(choices=EventTopic.choices)
    schema_version = serializers.IntegerField(min_value=1, max_value=1)
    entity_id = serializers.UUIDField()
    entity_version = serializers.IntegerField(min_value=1)
    occurred_at = serializers.DateTimeField()
    payload = NotificationPayloadSerializer()


class NotificationPageSerializer(serializers.Serializer):
    results = NotificationEventSerializer(many=True)
    next_cursor = serializers.UUIDField(allow_null=True)


class DevicePushPreferenceUpdateSerializer(serializers.Serializer):
    enabled = serializers.BooleanField()
    sms_fallback_enabled = serializers.BooleanField(default=False)

    def validate(self, attrs):
        if attrs["sms_fallback_enabled"] and not attrs["enabled"]:
            raise serializers.ValidationError(
                {"sms_fallback_enabled": "Сначала разрешите push-уведомления."}
            )
        return attrs


class DevicePushPreferenceSerializer(DevicePushPreferenceUpdateSerializer):
    test_transport_available = serializers.BooleanField()
    test_sms_fallback_available = serializers.BooleanField()


class DevicePushPreferenceView(APIView):
    @staticmethod
    def current(request):
        preference = PushPreference.objects.filter(device_id=request.auth.device_id).first()
        return Response(
            {
                "enabled": preference.enabled if preference else False,
                "sms_fallback_enabled": preference.sms_fallback_enabled if preference else False,
                "test_transport_available": push_provider() is not None,
                "test_sms_fallback_available": sms_fallback_available(),
            },
            headers={"Cache-Control": "private, no-store"},
        )

    @extend_schema(
        operation_id="devicePushPreferenceRetrieve",
        tags=["notifications"],
        summary="Read the current signed-in device's push preference",
        responses={200: DevicePushPreferenceSerializer, 401: ErrorEnvelopeSerializer},
    )
    def get(self, request):
        return self.current(request)

    @extend_schema(
        operation_id="devicePushPreferenceSet",
        tags=["notifications"],
        summary="Set the current signed-in device's push preference",
        request=DevicePushPreferenceUpdateSerializer,
        responses={
            200: DevicePushPreferenceSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
        },
    )
    def put(self, request):
        data = DevicePushPreferenceUpdateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        set_preference(request.auth.device_id, **data.validated_data)
        return self.current(request)


class NotificationListView(APIView):
    @extend_schema(
        operation_id="notificationsList",
        tags=["notifications"],
        summary="Read the authenticated participant's durable event inbox",
        description=(
            "Use the last event ID as after when reconnecting or polling again. "
            "Events are invalidation signals. Fetch the authorized resource snapshot after a gap."
        ),
        parameters=[NotificationQuerySerializer],
        responses={
            200: NotificationPageSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request):
        query = NotificationQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        position = delivery_position(request.user, query.validated_data.get("after"))
        limit = query.validated_data["limit"]
        deliveries = read_deliveries(request.user, position, limit=limit + 1)
        events = [event for _, event in deliveries[:limit]]
        return Response(
            {
                "results": events,
                "next_cursor": events[-1]["event_id"] if len(deliveries) > limit else None,
            }
        )
