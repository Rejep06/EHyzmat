from drf_spectacular.utils import OpenApiExample, OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .errors import error_payload
from .health import dependencies_ready


class HealthStatusSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=["ok"], read_only=True)


class ErrorDetailsSerializer(serializers.Serializer):
    code = serializers.CharField(read_only=True)
    message = serializers.CharField(read_only=True)
    fields = serializers.DictField(read_only=True)
    request_id = serializers.UUIDField(read_only=True)
    retryable = serializers.BooleanField(read_only=True)


class ErrorEnvelopeSerializer(serializers.Serializer):
    error = ErrorDetailsSerializer(read_only=True)


def health_headers(response_statuses: list[str]) -> list[OpenApiParameter]:
    return [
        OpenApiParameter(
            "X-Request-ID",
            type={"type": "string", "format": "uuid"},
            location=OpenApiParameter.HEADER,
            response=response_statuses,
            required=True,
            description="Server-generated correlation ID.",
        ),
        OpenApiParameter(
            "Cache-Control",
            type={"type": "string", "const": "no-store"},
            location=OpenApiParameter.HEADER,
            response=response_statuses,
            required=True,
        ),
    ]


class HealthView(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()


class LivenessView(HealthView):
    @extend_schema(
        operation_id="healthLive",
        tags=["health"],
        summary="Check whether the API process responds",
        parameters=health_headers(["200", "400", "406"]),
        responses={
            200: HealthStatusSerializer,
            400: ErrorEnvelopeSerializer,
            406: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request):
        return Response({"status": "ok"})


class ReadinessView(HealthView):
    @extend_schema(
        operation_id="healthReady",
        tags=["health"],
        summary="Check PostgreSQL, required migrations and Redis",
        parameters=health_headers(["200", "400", "406", "503"]),
        responses={
            200: HealthStatusSerializer,
            400: ErrorEnvelopeSerializer,
            406: ErrorEnvelopeSerializer,
            503: ErrorEnvelopeSerializer,
        },
        examples=[
            OpenApiExample(
                "Dependency unavailable",
                value={
                    "error": {
                        "code": "SERVICE_UNAVAILABLE",
                        "message": "Сервис временно недоступен.",
                        "fields": {},
                        "request_id": "4b86b7d3-86ab-48b3-af3c-66fc6f6f9484",
                        "retryable": True,
                    },
                },
                response_only=True,
                status_codes=["503"],
            )
        ],
    )
    def get(self, request):
        if dependencies_ready(request.request_id):
            return Response({"status": "ok"})
        return Response(
            error_payload(
                request,
                "SERVICE_UNAVAILABLE",
                "Сервис временно недоступен.",
                retryable=True,
            ),
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
