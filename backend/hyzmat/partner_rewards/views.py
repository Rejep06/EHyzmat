from django.db.models import Exists, OuterRef
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.access_control.authentication import AdminSessionAuthentication, require_recent_mfa
from hyzmat.core.views import ErrorEnvelopeSerializer
from hyzmat.geo.http import (
    IDEMPOTENCY_KEY,
    IF_MATCH,
    PAGE_PARAMS,
    collection_response,
    command_key,
    versioned_response,
)
from hyzmat.orders.api_http import ORDER_VERSION, order_version, validated

from . import serializers as dto
from . import services
from .models import ReportedServicePayment, SettlementLine, SettlementStatement
from .reports import financial_report

TAGS = ("finance and rewards",)
READ_ERRORS = {code: ErrorEnvelopeSerializer for code in (400, 401, 403, 404)}
WRITE_ERRORS = {**READ_ERRORS, **{code: ErrorEnvelopeSerializer for code in (409, 412, 428, 429)}}
ETAG = OpenApiParameter("ETag", str, OpenApiParameter.HEADER, response=[200, 201], required=True)


def _query(request, serializer):
    form = serializer(data=request.query_params)
    form.is_valid(raise_exception=True)
    return form.validated_data


def _synthetic(request):
    enabled = _query(request, dto.SyntheticRewardQuery)["synthetic_only"]
    services.allow_test_reporting(enabled)
    return enabled


class StaffFinance(APIView):
    authentication_classes = (AdminSessionAuthentication,)

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        require_recent_mfa(request)


class FinancialReportView(StaffFinance):
    @extend_schema(
        operation_id="getFinanceReport",
        tags=TAGS,
        parameters=[dto.FinanceReportQuery],
        responses={200: dto.FinanceReportDetail, **READ_ERRORS},
        description=(
            "Report for a bounded half-open period. Scoped reports contain direct service "
            "activity only. Global platform aggregates exclude synthetic rows by default. "
            "Service amounts and executor reports are unverified and independent of platform cash."
        ),
    )
    def get(self, request):
        report = financial_report(request.user, **_query(request, dto.FinanceReportQuery))
        return Response(
            dto.FinanceReportDetail(report).data, headers={"Cache-Control": "private, no-store"}
        )


class RewardRulesView(StaffFinance):
    @extend_schema(
        operation_id="listRewardAllocationRules",
        tags=TAGS,
        parameters=PAGE_PARAMS,
        responses={200: dto.RewardRulePage, **READ_ERRORS},
    )
    def get(self, request):
        services.require_owner(request.user, services.RULES_MANAGE)
        return collection_response(request, services.rule_rows(), dto.RewardRuleDetail)

    @extend_schema(
        operation_id="createRewardAllocationRule",
        tags=TAGS,
        parameters=[IDEMPOTENCY_KEY, ETAG],
        request=dto.RewardRuleInput,
        responses={200: dto.RewardRuleDetail, 201: dto.RewardRuleDetail, **WRITE_ERRORS},
        description=(
            "Draft a future-effective net subscription allocation with explicit weights and rates."
        ),
    )
    def post(self, request):
        pk, created = services.create_rule(
            request, command_key(request), **validated(dto.RewardRuleInput, request)
        )
        row = services.rule_rows().get(pk=pk)
        return versioned_response(
            dto.RewardRuleDetail(row).data, row.version, status=201 if created else 200
        )


class RewardRuleView(StaffFinance):
    @extend_schema(
        operation_id="getRewardAllocationRule",
        tags=TAGS,
        parameters=[ETAG],
        responses={200: dto.RewardRuleDetail, **READ_ERRORS},
    )
    def get(self, request, rule_id):
        services.require_owner(request.user, services.RULES_MANAGE)
        row = get_object_or_404(services.rule_rows(), pk=rule_id)
        return versioned_response(dto.RewardRuleDetail(row).data, row.version)


class RewardRuleApprovalView(StaffFinance):
    @extend_schema(
        operation_id="approveRewardAllocationRule",
        tags=TAGS,
        parameters=[IDEMPOTENCY_KEY, IF_MATCH, ETAG],
        request=dto.RewardReasonInput,
        responses={200: dto.RewardRuleDetail, **WRITE_ERRORS},
        description="Approve the specified draft version before its effective timestamp.",
    )
    def post(self, request, rule_id):
        pk, _ = services.approve_rule(
            request, rule_id, command_key(request), **validated(dto.RewardReasonInput, request)
        )
        row = services.rule_rows().get(pk=pk)
        return versioned_response(dto.RewardRuleDetail(row).data, row.version)


class RewardCalculationPreviewView(StaffFinance):
    @extend_schema(
        operation_id="previewRewardCalculation",
        tags=TAGS,
        parameters=[dto.RewardCalculationQuery],
        responses={200: dto.RewardCalculationPreview, **READ_ERRORS, 409: ErrorEnvelopeSerializer},
        description=(
            "Calculate explicit allocation and reward deltas for an immutable receipt or refund."
        ),
    )
    def get(self, request):
        result = services.preview(request, **_query(request, dto.RewardCalculationQuery))
        return Response(dto.RewardCalculationPreview(result).data)


class RewardCalculationsView(StaffFinance):
    @extend_schema(
        operation_id="listRewardCalculations",
        tags=TAGS,
        parameters=[*PAGE_PARAMS, dto.SyntheticRewardQuery],
        responses={200: dto.RewardCalculationPage, **READ_ERRORS},
    )
    def get(self, request):
        services.require_owner(request.user, services.ACCRUALS_MANAGE)
        return collection_response(
            request,
            services.calculation_rows().filter(is_test=_synthetic(request)),
            dto.RewardCalculationDetail,
        )

    @extend_schema(
        operation_id="postRewardCalculation",
        tags=TAGS,
        parameters=[IDEMPOTENCY_KEY],
        request=dto.RewardCalculationInput,
        responses={
            200: dto.RewardCalculationDetail,
            201: dto.RewardCalculationDetail,
            **WRITE_ERRORS,
        },
        description="Record a receipt allocation or a confirmed refund adjustment once.",
    )
    def post(self, request):
        pk, created = services.post_calculation(
            request, command_key(request), **validated(dto.RewardCalculationInput, request)
        )
        return Response(
            dto.RewardCalculationDetail(services.calculation_rows().get(pk=pk)).data,
            status=201 if created else 200,
        )


class RewardAccrualsView(StaffFinance):
    @extend_schema(
        operation_id="listCategoryManagerAccruals",
        tags=TAGS,
        parameters=[*PAGE_PARAMS, dto.RewardAccrualQuery],
        responses={200: dto.RewardAccrualPage, **READ_ERRORS},
        description="Authorized category accruals. Category managers see their own accruals.",
    )
    def get(self, request):
        query = _query(request, dto.RewardAccrualQuery)
        services.allow_test_reporting(query["synthetic_only"])
        rows = services.accrual_rows(request.user, is_test=query["synthetic_only"])
        if category_id := query.get("category_id"):
            rows = rows.filter(allocation__category_id=category_id)
        rows = rows.annotate(
            settled=Exists(SettlementLine.objects.filter(accrual_id=OuterRef("pk")))
        )
        return collection_response(request, rows, dto.RewardAccrualDetail)


class RewardSettlementsView(StaffFinance):
    @extend_schema(
        operation_id="listRecordedRewardSettlements",
        tags=TAGS,
        parameters=[*PAGE_PARAMS, dto.SyntheticRewardQuery],
        responses={200: dto.RewardSettlementPage, **READ_ERRORS},
    )
    def get(self, request):
        services.require_owner(request.user, services.SETTLEMENTS_MANAGE)
        return collection_response(
            request,
            SettlementStatement.objects.filter(is_test=_synthetic(request)),
            dto.RewardSettlementDetail,
        )

    @extend_schema(
        operation_id="recordExternalRewardSettlement",
        tags=TAGS,
        parameters=[IDEMPOTENCY_KEY],
        request=dto.RewardSettlementInput,
        responses={
            200: dto.RewardSettlementDetail,
            201: dto.RewardSettlementDetail,
            **WRITE_ERRORS,
        },
        description=(
            "Record evidence of a completed external settlement. No transfer is initiated."
        ),
    )
    def post(self, request):
        pk, created = services.record_settlement(
            request, command_key(request), **validated(dto.RewardSettlementInput, request)
        )
        return Response(
            dto.RewardSettlementDetail(SettlementStatement.objects.get(pk=pk)).data,
            status=201 if created else 200,
        )


class ServicePaymentReportView(APIView):
    @extend_schema(
        operation_id="reportDirectServicePayment",
        tags=["orders"],
        parameters=[IDEMPOTENCY_KEY, ORDER_VERSION],
        request=dto.ServicePaymentReportInput,
        responses={
            200: dto.ServicePaymentReportDetail,
            201: dto.ServicePaymentReportDetail,
            **WRITE_ERRORS,
        },
        description=(
            "The final service executor reports direct payment after completion. "
            "This assertion is separate from a platform receipt and does not change order state."
        ),
    )
    def post(self, request, order_id):
        payload = validated(dto.ServicePaymentReportInput, request)
        pk, created = services.service_payment(
            request,
            order_id,
            command_key(request),
            payload["amount_minor"],
            order_version(request),
        )
        row = ReportedServicePayment.objects.get(pk=pk)
        return Response(dto.ServicePaymentReportDetail(row).data, status=201 if created else 200)
