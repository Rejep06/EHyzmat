from collections.abc import Mapping
from types import SimpleNamespace

from django.db import transaction
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.access_control.authentication import AdminSessionAuthentication, require_recent_mfa
from hyzmat.access_control.authorization import scoped_queryset
from hyzmat.access_control.models import Action
from hyzmat.audit.services import record_admin_action
from hyzmat.catalog.models import Category, Workflow
from hyzmat.catalog.serializers import CategoryFilter
from hyzmat.catalog.services import available_categories
from hyzmat.core.views import ErrorEnvelopeSerializer
from hyzmat.geo.http import (
    IDEMPOTENCY_KEY,
    IF_MATCH,
    PAGE_PARAMS,
    collection_response,
    command_key,
    localized_name,
    versioned_response,
)

from .policy import approve_delivery_policy, create_delivery_policy, effective_delivery_policies
from .policy_models import MAX_DECLARED_VALUE_MINOR, MAX_LIMIT_INTEGER

CONTACT_USAGE = SimpleNamespace(
    name_ru="Телефон получателя используется для связи по доставке и подтверждения вручения.",
    name_tk=(
        "Alyjynyň telefon belgisi eltip bermek boýunça habarlaşmak "
        "we gowşurylyşy tassyklamak üçin ulanylýar."
    ),
)
ERRORS = {code: ErrorEnvelopeSerializer for code in (400, 401, 403, 404)}
WRITE_ERRORS = {**ERRORS, 409: ErrorEnvelopeSerializer, 412: ErrorEnvelopeSerializer}
ETAG = OpenApiParameter(
    "ETag",
    str,
    OpenApiParameter.HEADER,
    response=[200, 201],
    description="Quoted category version after the command.",
)


class PolicyInputSerializer(serializers.Serializer):
    def to_internal_value(self, data):
        if isinstance(data, Mapping) and data.keys() - self.fields.keys():
            raise serializers.ValidationError("Переданы неизвестные поля политики.")
        return super().to_internal_value(data)


class DeliveryPolicyLimitsSerializer(PolicyInputSerializer):
    allowed_content_codes = serializers.ListField(
        child=serializers.SlugField(max_length=64), min_length=1, max_length=100
    )
    prohibited_content_codes = serializers.ListField(
        child=serializers.SlugField(max_length=64), max_length=100
    )
    max_weight_grams = serializers.IntegerField(min_value=1, max_value=MAX_LIMIT_INTEGER)
    max_length_cm = serializers.IntegerField(min_value=1, max_value=MAX_LIMIT_INTEGER)
    max_width_cm = serializers.IntegerField(min_value=1, max_value=MAX_LIMIT_INTEGER)
    max_height_cm = serializers.IntegerField(min_value=1, max_value=MAX_LIMIT_INTEGER)
    max_declared_value_minor = serializers.IntegerField(
        min_value=0, max_value=MAX_DECLARED_VALUE_MINOR
    )


class DeliveryPolicyInputSerializer(DeliveryPolicyLimitsSerializer):
    legal_reference = serializers.CharField(max_length=500)
    development_only = serializers.BooleanField()

    def validate(self, data):
        allowed = data["allowed_content_codes"]
        prohibited = data["prohibited_content_codes"]
        if len(set(allowed)) != len(allowed) or len(set(prohibited)) != len(prohibited):
            raise serializers.ValidationError("В списках не должно быть повторяющихся кодов.")
        if set(allowed).intersection(prohibited):
            raise serializers.ValidationError("Код может быть только в одном списке.")
        return data


class DeliveryPolicyApprovalInputSerializer(PolicyInputSerializer):
    reason = serializers.CharField(max_length=500)


class PublicDeliveryPolicySerializer(DeliveryPolicyLimitsSerializer):
    version = serializers.IntegerField()
    recipient_contact_usage = serializers.SerializerMethodField()

    def get_recipient_contact_usage(self, obj) -> str:
        return localized_name(CONTACT_USAGE, self.context["request"])


class AdminDeliveryPolicySerializer(DeliveryPolicyLimitsSerializer):
    id = serializers.UUIDField(read_only=True)
    category_id = serializers.UUIDField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    development_only = serializers.BooleanField(read_only=True)
    legal_reference = serializers.CharField(read_only=True)
    created_by_id = serializers.UUIDField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    approved_by_id = serializers.UUIDField(read_only=True, allow_null=True)
    approved_at = serializers.DateTimeField(read_only=True, allow_null=True)
    approval_reason = serializers.CharField(read_only=True)
    retired_at = serializers.DateTimeField(read_only=True, allow_null=True)


class AdminDeliveryPolicyPageSerializer(serializers.Serializer):
    results = AdminDeliveryPolicySerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class DeliveryPolicyCommandReceiptSerializer(serializers.Serializer):
    policy_id = serializers.UUIDField()
    policy_version = serializers.IntegerField()
    category_version = serializers.IntegerField()
    replayed = serializers.BooleanField()


def _category_for(request, category_id):
    managed = scoped_queryset(
        Category.objects.filter(workflow=Workflow.DELIVERY),
        request.user,
        Action.CATALOG_CATEGORIES_MANAGE,
        category_field="pk",
    )
    return get_object_or_404(managed, pk=category_id)


def _receipt(policy, category_version, replayed, *, status):
    payload = {
        "policy_id": policy.pk,
        "policy_version": policy.version,
        "category_version": category_version,
        "replayed": replayed,
    }
    return versioned_response(
        DeliveryPolicyCommandReceiptSerializer(payload).data, category_version, status=status
    )


class PublicDeliveryPolicyView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(
        operation_id="getPublicDeliveryPolicy",
        tags=["catalog"],
        parameters=[
            CategoryFilter,
            OpenApiParameter("Accept-Language", str, OpenApiParameter.HEADER),
        ],
        responses={
            200: PublicDeliveryPolicySerializer,
            400: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request, category_id):
        filters = CategoryFilter(data=request.query_params)
        filters.is_valid(raise_exception=True)
        categories = available_categories(**filters.validated_data).filter(
            workflow=Workflow.DELIVERY
        )
        policies = effective_delivery_policies(category_id).filter(category__in=categories)
        policy = get_object_or_404(policies)
        return Response(PublicDeliveryPolicySerializer(policy, context={"request": request}).data)


class AdminDeliveryPolicyCollectionView(APIView):
    authentication_classes = (AdminSessionAuthentication,)

    @extend_schema(
        operation_id="adminListDeliveryPolicies",
        tags=["admin-catalog"],
        parameters=PAGE_PARAMS,
        responses={200: AdminDeliveryPolicyPageSerializer, **ERRORS},
    )
    def get(self, request, category_id):
        category = _category_for(request, category_id)
        return collection_response(
            request, category.delivery_policies.all(), AdminDeliveryPolicySerializer
        )

    @extend_schema(
        operation_id="adminCreateDeliveryPolicy",
        tags=["admin-catalog"],
        parameters=[IF_MATCH, IDEMPOTENCY_KEY, ETAG],
        request=DeliveryPolicyInputSerializer,
        responses={201: DeliveryPolicyCommandReceiptSerializer, **WRITE_ERRORS},
    )
    @transaction.atomic
    def post(self, request, category_id):
        category = _category_for(request, category_id)
        require_recent_mfa(request)
        serializer = DeliveryPolicyInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        policy, version, replayed = create_delivery_policy(
            category,
            actor=request.user,
            key=command_key(request),
            request_version=request.headers.get("If-Match"),
            values=serializer.validated_data,
        )
        if not replayed:
            record_admin_action(
                request, "delivery.policies.create", "delivery.deliverypolicy", policy.pk
            )
        return _receipt(policy, version, replayed, status=201)


class AdminDeliveryPolicyApprovalView(APIView):
    authentication_classes = (AdminSessionAuthentication,)

    @extend_schema(
        operation_id="adminApproveDeliveryPolicy",
        tags=["admin-catalog"],
        parameters=[IF_MATCH, IDEMPOTENCY_KEY, ETAG],
        request=DeliveryPolicyApprovalInputSerializer,
        responses={200: DeliveryPolicyCommandReceiptSerializer, **WRITE_ERRORS},
    )
    @transaction.atomic
    def post(self, request, category_id, policy_id):
        category = _category_for(request, category_id)
        require_recent_mfa(request)
        serializer = DeliveryPolicyApprovalInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        reason = serializer.validated_data["reason"]
        policy, version, replayed = approve_delivery_policy(
            category,
            policy_id,
            actor=request.user,
            key=command_key(request),
            request_version=request.headers.get("If-Match"),
            reason=reason,
        )
        if not replayed:
            record_admin_action(
                request, "delivery.policies.approve", "delivery.deliverypolicy", policy.pk, reason
            )
        return _receipt(policy, version, replayed, status=200)
