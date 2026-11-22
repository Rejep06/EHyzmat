from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.views import APIView

from hyzmat.access_control.access_reason import AccessPurposeSerializer, get_access_reason
from hyzmat.access_control.authentication import AdminSessionAuthentication, require_recent_mfa
from hyzmat.audit.services import record_sensitive_access
from hyzmat.core.views import ErrorEnvelopeSerializer
from hyzmat.geo.http import (
    IDEMPOTENCY_KEY,
    IF_MATCH,
    PAGE_PARAMS,
    collection_response,
    command_key,
    versioned_response,
)
from hyzmat.orders.api_http import order_version, validated
from hyzmat.orders.queries import get_visible_order

from . import providers, services
from . import serializers as dto

TAG = ["insurance"]
ADMIN_TAG = ["admin-insurance"]
READ_ERRORS = dict.fromkeys((400, 401, 403, 404, 503), ErrorEnvelopeSerializer)
WRITE_ERRORS = {**READ_ERRORS, **dict.fromkeys((409, 412, 428, 429), ErrorEnvelopeSerializer)}
ETAG = OpenApiParameter("ETag", str, OpenApiParameter.HEADER, response=[200, 201], required=True)
COMMAND_HEADERS = [IDEMPOTENCY_KEY, IF_MATCH, ETAG]
ACCESS_REASON = OpenApiParameter(
    "X-Access-Reason",
    str,
    OpenApiParameter.HEADER,
    required=True,
    description="Reason for reading the specified claim, up to 500 characters.",
)


def _private(response):
    response["Cache-Control"] = "no-store"
    return response


def _object(result, serializer, *, created=False):
    return _private(
        versioned_response(serializer(result).data, result.version, status=201 if created else 200)
    )


def _claims(queryset):
    return queryset.select_related(
        "coverage__policy__partner", "incident", "referral", "payout", "appeal"
    ).prefetch_related("decisions")


class InsuranceProducts(APIView):
    @extend_schema(
        operation_id="listAvailableInsuranceProducts",
        tags=TAG,
        parameters=PAGE_PARAMS,
        responses={200: dto.InsuranceProductPage, **READ_ERRORS},
        description="Available through the opt-in development/test adapter.",
    )
    def get(self, request):
        products = providers.adapter().get_products(timezone.now()).select_related("partner")
        return _private(collection_response(request, products, dto.ProductVersionDetail))


class InsurancePolicies(APIView):
    @extend_schema(
        operation_id="listMyInsurancePolicies",
        tags=TAG,
        parameters=PAGE_PARAMS,
        responses={200: dto.InsurancePolicyPage, **READ_ERRORS},
    )
    def get(self, request):
        policies = services.visible_policies(request.user).select_related(
            "product", "product__partner"
        )
        return _private(collection_response(request, policies, dto.InsurancePolicyDetail))

    @extend_schema(
        operation_id="requestInsurancePolicy",
        tags=TAG,
        parameters=[IDEMPOTENCY_KEY, ETAG],
        request=dto.PolicyRequest,
        responses={200: dto.InsurancePolicyDetail, 201: dto.InsurancePolicyDetail, **WRITE_ERRORS},
        description="Only the explicit synthetic adapter can issue new policies in this release.",
    )
    def post(self, request):
        policy, created = services.request_test_policy(
            request.user, command_key(request), **validated(dto.PolicyRequest, request)
        )
        return _object(policy, dto.InsurancePolicyDetail, created=created)


class InsurancePolicy(APIView):
    @extend_schema(
        operation_id="getMyInsurancePolicy",
        tags=TAG,
        parameters=[ETAG],
        responses={200: dto.InsurancePolicyDetail, **READ_ERRORS},
    )
    def get(self, request, policy_id):
        policy = get_object_or_404(
            services.visible_policies(request.user).select_related("product", "product__partner"),
            pk=policy_id,
        )
        return _object(policy, dto.InsurancePolicyDetail)


class OrderCoverage(APIView):
    @extend_schema(
        operation_id="listMyOrderCoverage",
        tags=TAG,
        parameters=PAGE_PARAMS,
        responses={200: dto.OrderCoveragePage, **READ_ERRORS},
    )
    def get(self, request, order_id):
        coverages = (
            services.visible_coverages(request.user)
            .filter(order_id=order_id)
            .select_related("policy__partner", "order")
        )
        first = coverages.first()
        order = (
            first.order
            if first
            else get_visible_order(order_id, request.user, participants_only=True)
        )
        context = services.coverage_context(order)
        response = collection_response(
            request, coverages, dto.CoverageDetail, coverage_context=context
        )
        response.data["status"] = services.coverage_overview(coverages, order, context)
        return _private(response)

    @extend_schema(
        operation_id="attachTestOrderCoverage",
        tags=TAG,
        parameters=COMMAND_HEADERS,
        request=dto.CoverageInput,
        responses={200: dto.CoverageDetail, 201: dto.CoverageDetail, **WRITE_ERRORS},
        description="Attaches a synthetic policy to agreed order terms in dev/test.",
    )
    def post(self, request, order_id):
        result, created = services.create_coverage(
            request.user,
            order_id,
            command_key(request),
            validated(dto.CoverageInput, request),
            order_version(request),
        )
        return _object(result, dto.CoverageDetail, created=created)


class ProtectionClaims(APIView):
    @extend_schema(
        operation_id="listMyProtectionClaims",
        tags=TAG,
        parameters=PAGE_PARAMS,
        responses={200: dto.InsuranceClaimPage, **READ_ERRORS},
    )
    def get(self, request):
        claims = services.visible_claims(request.user).select_related(
            "coverage__policy__partner", "incident"
        )
        return _private(collection_response(request, claims, dto.ClaimSummary))

    @extend_schema(
        operation_id="fileProtectionClaim",
        tags=TAG,
        parameters=[IDEMPOTENCY_KEY, ETAG],
        request=dto.ProtectionClaimInput,
        responses={200: dto.ClaimDetail, 201: dto.ClaimDetail, **WRITE_ERRORS},
    )
    def post(self, request):
        claim, created = services.create_claim(
            request.user, command_key(request), validated(dto.ProtectionClaimInput, request)
        )
        return _object(claim, dto.ClaimDetail, created=created)


class ProtectionClaimDetail(APIView):
    @extend_schema(
        operation_id="getMyProtectionClaim",
        tags=TAG,
        parameters=[ETAG],
        responses={200: dto.ClaimDetail, **READ_ERRORS},
    )
    def get(self, request, claim_id):
        claim = get_object_or_404(_claims(services.visible_claims(request.user)), pk=claim_id)
        return _object(claim, dto.ClaimDetail)


class ProtectionClaimAppeal(APIView):
    @extend_schema(
        operation_id="appealProtectionClaimDecision",
        tags=TAG,
        parameters=COMMAND_HEADERS,
        request=dto.ClaimAppealInput,
        responses={200: dto.ClaimDetail, **WRITE_ERRORS},
    )
    def post(self, request, claim_id):
        claim, _ = services.appeal_claim(
            request.user,
            claim_id,
            command_key(request),
            order_version(request),
            **validated(dto.ClaimAppealInput, request),
        )
        return _object(claim, dto.ClaimDetail)


class InsuranceAdmin(APIView):
    authentication_classes = (AdminSessionAuthentication,)


class AdminInsurancePartners(InsuranceAdmin):
    @extend_schema(
        operation_id="recordInsurancePartner",
        tags=ADMIN_TAG,
        parameters=[IDEMPOTENCY_KEY, ETAG],
        request=dto.PartnerInput,
        responses={200: dto.PartnerDetail, 201: dto.PartnerDetail, **WRITE_ERRORS},
    )
    def post(self, request):
        require_recent_mfa(request)
        partner, created = services.create_partner(
            request, command_key(request), validated(dto.PartnerInput, request)
        )
        return _object(partner, dto.PartnerDetail, created=created)


class AdminInsuranceProductVersions(InsuranceAdmin):
    @extend_schema(
        operation_id="approveInsuranceProductVersion",
        tags=ADMIN_TAG,
        parameters=[IDEMPOTENCY_KEY, ETAG],
        request=dto.ProductVersionInput,
        responses={200: dto.ProductVersionDetail, 201: dto.ProductVersionDetail, **WRITE_ERRORS},
    )
    def post(self, request):
        require_recent_mfa(request)
        product, created = services.create_product(
            request, command_key(request), validated(dto.ProductVersionInput, request)
        )
        return _object(product, dto.ProductVersionDetail, created=created)


class AdminPolicyConfirmations(InsuranceAdmin):
    @extend_schema(
        operation_id="confirmExternalInsurancePolicy",
        tags=ADMIN_TAG,
        parameters=[IDEMPOTENCY_KEY, ETAG],
        request=dto.PolicyImport,
        responses={200: dto.InsurancePolicyDetail, 201: dto.InsurancePolicyDetail, **WRITE_ERRORS},
        description="Records an existing policy using scanned evidence and an audited reason.",
    )
    def post(self, request):
        require_recent_mfa(request)
        policy, created = services.import_policy(
            request, command_key(request), validated(dto.PolicyImport, request)
        )
        return _object(policy, dto.InsurancePolicyDetail, created=created)


class AdminOrderCoverage(InsuranceAdmin):
    @extend_schema(
        operation_id="confirmExternalOrderCoverage",
        tags=ADMIN_TAG,
        parameters=COMMAND_HEADERS,
        request=dto.CoverageConfirmation,
        responses={200: dto.CoverageDetail, 201: dto.CoverageDetail, **WRITE_ERRORS},
    )
    def post(self, request, order_id):
        require_recent_mfa(request)
        result, created = services.create_coverage(
            request.user,
            order_id,
            command_key(request),
            validated(dto.CoverageConfirmation, request),
            order_version(request),
            request=request,
        )
        return _object(result, dto.CoverageDetail, created=created)


class AdminInsuranceClaims(InsuranceAdmin):
    @extend_schema(
        operation_id="listAdminInsuranceClaims",
        tags=ADMIN_TAG,
        parameters=PAGE_PARAMS,
        responses={200: dto.InsuranceClaimPage, **READ_ERRORS},
    )
    def get(self, request):
        claims = services.staff_claims(request.user).select_related(
            "coverage__policy__partner", "incident"
        )
        return _private(collection_response(request, claims, dto.ClaimSummary))


class AdminInsuranceClaimDetail(InsuranceAdmin):
    @extend_schema(
        operation_id="getAdminInsuranceClaim",
        tags=ADMIN_TAG,
        parameters=[ACCESS_REASON, ETAG],
        responses={200: dto.AdminClaimDetail, **READ_ERRORS},
    )
    @transaction.atomic
    def get(self, request, claim_id):
        require_recent_mfa(request)
        claim = get_object_or_404(_claims(services.staff_claims(request.user)), pk=claim_id)
        reason = get_access_reason(request)
        record_sensitive_access(
            request,
            "insurance.claim.read",
            "ProtectionClaim",
            claim.pk,
            reason=reason,
            case_id=claim.pk,
        )
        return _object(claim, dto.AdminClaimDetail)

    @extend_schema(
        operation_id="readAdminInsuranceClaimWithPurpose",
        tags=ADMIN_TAG,
        parameters=[ETAG],
        request=AccessPurposeSerializer,
        responses={200: dto.AdminClaimDetail, **READ_ERRORS},
        description="Read-only claim detail with a structured purpose and Unicode reason.",
    )
    def post(self, request, claim_id):
        return self.get(request, claim_id)


def _claim_command(request, claim_id, service, serializer):
    require_recent_mfa(request)
    claim, _ = service(
        request,
        claim_id,
        command_key(request),
        order_version(request),
        validated(serializer, request),
    )
    return _object(claim, dto.ClaimSummary)


class AdminInsuranceClaimReferral(InsuranceAdmin):
    @extend_schema(
        operation_id="recordProtectionClaimReferral",
        tags=ADMIN_TAG,
        parameters=COMMAND_HEADERS,
        request=dto.ClaimReferralInput,
        responses={200: dto.ClaimSummary, **WRITE_ERRORS},
    )
    def post(self, request, claim_id):
        return _claim_command(request, claim_id, services.refer_claim, dto.ClaimReferralInput)


class AdminInsuranceClaimDecision(InsuranceAdmin):
    @extend_schema(
        operation_id="recordProtectionClaimDecision",
        tags=ADMIN_TAG,
        parameters=COMMAND_HEADERS,
        request=dto.ClaimDecisionInput,
        responses={200: dto.ClaimSummary, **WRITE_ERRORS},
    )
    def post(self, request, claim_id):
        return _claim_command(request, claim_id, services.decide_claim, dto.ClaimDecisionInput)


class AdminInsuranceClaimPayout(InsuranceAdmin):
    @extend_schema(
        operation_id="recordExternalInsurancePayout",
        tags=ADMIN_TAG,
        parameters=COMMAND_HEADERS,
        request=dto.ClaimPayoutInput,
        responses={200: dto.ClaimSummary, **WRITE_ERRORS},
    )
    def post(self, request, claim_id):
        return _claim_command(request, claim_id, services.record_payout, dto.ClaimPayoutInput)
