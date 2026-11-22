import json
from dataclasses import asdict
from hashlib import sha256

from django.conf import settings
from django.utils.http import parse_etags
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.catalog import services as catalog_services
from hyzmat.catalog.models import Workflow

from .capabilities import CAPABILITY_CODES, Reason, availability, decisions_for, feature_flags
from .views import ErrorEnvelopeSerializer

APP_TYPES = ("client", "executor", "admin")


class AppConfigQuery(serializers.Serializer):
    client_type = serializers.ChoiceField(choices=APP_TYPES, default="client")
    client_version = serializers.RegexField(
        regex=r"^[0-9A-Za-z][0-9A-Za-z.+_-]{0,63}$",
        required=False,
    )


class PublicFeatureFlagsSerializer(serializers.Serializer):
    platform_subscription_sales_enabled = serializers.BooleanField()
    executor_paid_access_enforced = serializers.BooleanField()
    client_pro_catalog_enabled = serializers.BooleanField()
    executor_pro_catalog_enabled = serializers.BooleanField()
    insurance_new_enrollment_enabled = serializers.BooleanField()
    paid_priority_matching_enabled = serializers.BooleanField()
    appointment_booking_enabled = serializers.BooleanField()
    job_board_enabled = serializers.BooleanField()
    job_new_postings_enabled = serializers.BooleanField()
    job_paid_postings_enforced = serializers.BooleanField()
    job_paid_promotions_enabled = serializers.BooleanField()
    audio_calls_enabled = serializers.BooleanField()


class FeatureAvailabilitySerializer(serializers.Serializer):
    mobile_otp = serializers.BooleanField()
    manual_mobile_otp = serializers.BooleanField()
    saved_card_descriptors = serializers.BooleanField()
    public_catalog = serializers.BooleanField()
    executor_profiles = serializers.BooleanField()
    orders = serializers.BooleanField()
    taxi_tracking = serializers.BooleanField()
    order_photos = serializers.BooleanField()
    appointments = serializers.BooleanField()
    job_board = serializers.BooleanField()
    job_cv_uploads = serializers.BooleanField()
    chat = serializers.BooleanField()
    event_stream = serializers.BooleanField()
    audio_calls = serializers.BooleanField()
    complaints = serializers.BooleanField()
    case_evidence_uploads = serializers.BooleanField()
    reviews = serializers.BooleanField()
    test_push = serializers.BooleanField()


class AppConfigSerializer(serializers.Serializer):
    api_version = serializers.IntegerField()
    config_version = serializers.CharField()
    client_type = serializers.ChoiceField(choices=APP_TYPES)
    min_supported_version = serializers.CharField(allow_null=True)
    upgrade_required = serializers.BooleanField()
    supported_locales = serializers.ListField(child=serializers.ChoiceField(choices=("ru", "tk")))
    default_time_zone = serializers.CharField()
    capability_codes = serializers.ListField(
        child=serializers.ChoiceField(choices=CAPABILITY_CODES)
    )
    order_workflows = serializers.ListField(child=serializers.ChoiceField(choices=Workflow.choices))
    feature_flags = PublicFeatureFlagsSerializer()
    features = FeatureAvailabilitySerializer()


class CapabilityScopeSerializer(serializers.Serializer):
    region_id = serializers.UUIDField(required=False, allow_null=True)
    category_id = serializers.UUIDField(required=False, allow_null=True)


class CapabilityDecisionSerializer(serializers.Serializer):
    code = serializers.ChoiceField(choices=CAPABILITY_CODES)
    allowed = serializers.BooleanField()
    reason = serializers.ChoiceField(choices=[reason.value for reason in Reason], allow_null=True)


class CapabilitiesSerializer(serializers.Serializer):
    scope = CapabilityScopeSerializer()
    results = CapabilityDecisionSerializer(many=True)


def fingerprint(data: dict) -> str:
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    return sha256(canonical).hexdigest()


class AppConfigView(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()

    @extend_schema(
        operation_id="appConfigRetrieve",
        tags=["configuration"],
        summary="Read public capability and compatibility configuration",
        parameters=[
            AppConfigQuery,
            OpenApiParameter(
                "If-None-Match",
                str,
                OpenApiParameter.HEADER,
                description="An ETag from a previous response for the same representation.",
            ),
            OpenApiParameter(
                "ETag",
                str,
                OpenApiParameter.HEADER,
                response=[200, 304],
                required=True,
            ),
        ],
        responses={200: AppConfigSerializer, 304: None, 400: ErrorEnvelopeSerializer},
    )
    def get(self, request):
        query = AppConfigQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        features = availability()
        public = {
            "api_version": 1,
            "supported_locales": ["ru", "tk"],
            "default_time_zone": settings.BUSINESS_TIME_ZONE,
            "capability_codes": list(CAPABILITY_CODES),
            "order_workflows": sorted(catalog_services.IMPLEMENTED_WORKFLOWS),
            "feature_flags": feature_flags(audio_calls_available=features["audio_calls"]),
            "features": features,
        }
        body = {
            **public,
            "config_version": fingerprint(public)[:16],
            "client_type": query.validated_data["client_type"],
            "min_supported_version": None,
            "upgrade_required": False,
        }
        tag = f'"{fingerprint(body)}"'
        candidates = parse_etags(request.headers.get("If-None-Match", ""))
        unchanged = "*" in candidates or any(x.removeprefix("W/") == tag for x in candidates)
        headers = {"ETag": f"W/{tag}", "Cache-Control": "private, no-cache"}
        return (
            Response(status=304, headers=headers) if unchanged else Response(body, headers=headers)
        )


class CapabilitiesView(APIView):
    @extend_schema(
        operation_id="accountCapabilitiesRetrieve",
        tags=["accounts"],
        summary="Evaluate current capabilities and reasons for the authenticated account",
        parameters=[CapabilityScopeSerializer],
        responses={
            200: CapabilitiesSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request):
        query = CapabilityScopeSerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        scope = {
            "region_id": query.validated_data.get("region_id"),
            "category_id": query.validated_data.get("category_id"),
        }
        return Response(
            {
                "scope": scope,
                "results": [asdict(decision) for decision in decisions_for(request.user, **scope)],
            }
        )
