"""Scoped, purpose-audited projections of immutable payment history."""

from django.conf import settings
from django.db import transaction
from django.db.models import F, OuterRef, Subquery
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from hyzmat.access_control.access_reason import AccessPurposeSerializer, get_access_reason
from hyzmat.access_control.admin_scope import ADMIN_PAGE_PARAMETERS, paginate_admin
from hyzmat.audit.services import record_sensitive_access
from hyzmat.core.errors import DomainError
from hyzmat.geo.http import versioned_response

from .models import PaymentIntent, PaymentIntentStatus, PaymentRefund, PaymentTransaction
from .views import ADMIN_TAGS, ERROR, ETAG, SYNTHETIC, PaymentAdminView, _parse_synthetic

READ_ERRORS = dict.fromkeys((400, 401, 403, 404), ERROR)
REASON = OpenApiParameter(
    "X-Access-Reason",
    str,
    OpenApiParameter.HEADER,
    required=True,
    description="Audited purpose, ASCII, 1–500 characters. Do not include payment details.",
)


class AdminIntentRecord(serializers.Serializer):
    id = serializers.UUIDField()
    plan_version_id = serializers.UUIDField()
    status = serializers.ChoiceField(choices=PaymentIntentStatus.choices)
    version = serializers.IntegerField()
    is_test = serializers.BooleanField()
    currency = serializers.CharField()
    amount_minor = serializers.DecimalField(max_digits=19, decimal_places=0)
    transaction_id = serializers.UUIDField(allow_null=True)
    created_at = serializers.DateTimeField()
    expires_at = serializers.DateTimeField()


class AdminIntentRecordsPage(serializers.Serializer):
    results = AdminIntentRecord(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class AdminRefundRecord(serializers.Serializer):
    id = serializers.UUIDField()
    payment_id = serializers.UUIDField()
    intent_id = serializers.UUIDField(source="payment.intent_id")
    reconciliation_event_id = serializers.UUIDField(source="event_id")
    is_test = serializers.BooleanField()
    currency = serializers.CharField()
    amount_minor = serializers.DecimalField(max_digits=19, decimal_places=0)
    confirmed_at = serializers.DateTimeField()


class AdminRefundRecordsPage(serializers.Serializer):
    results = AdminRefundRecord(many=True)
    next_cursor = serializers.CharField(allow_null=True)


def _mode_rows(queryset, synthetic):
    if synthetic and settings.ENVIRONMENT not in {"development", "test"}:
        return queryset.none()
    return queryset.filter(is_test=synthetic)


def _intents(synthetic):
    transaction = PaymentTransaction.objects.filter(
        intent_id=OuterRef("pk"), is_test=synthetic, event__intent_id=OuterRef("pk")
    )
    return _mode_rows(PaymentIntent.objects.all(), synthetic).annotate(
        transaction_id=Subquery(transaction.values("pk")[:1])
    )


def _payment(payment_id, synthetic):
    # Keep payment and intent stores mode-consistent even for imported histories.
    queryset = _mode_rows(PaymentTransaction.objects.all(), synthetic).filter(
        intent__is_test=synthetic, event__intent_id=F("intent_id")
    )
    return get_object_or_404(queryset, pk=payment_id)


def _refunds(payment, synthetic):
    return (
        _mode_rows(PaymentRefund.objects.all(), synthetic)
        .filter(payment=payment, event__intent_id=payment.intent_id)
        .select_related("payment")
    )


def _audit(request, reason, target_type, target_id):
    record_sensitive_access(
        request,
        "payments.records.read",
        target_type,
        target_id,
        reason=reason,
        case_id=target_id,
    )


def _private(response):
    response["Cache-Control"] = "private, no-store"
    return response


class AdminPaymentRecords(PaymentAdminView):
    def access(self, request):
        self.require_finance(request)
        reason = get_access_reason(request)
        if request.method == "GET" and (not reason.isascii() or not reason.isprintable()):
            raise DomainError("BAD_REQUEST", "Укажите основание доступа до 500 символов ASCII.")
        return reason, _parse_synthetic(request)


class AdminPaymentIntentList(AdminPaymentRecords):
    @extend_schema(
        operation_id="listAdminPaymentIntents",
        tags=ADMIN_TAGS,
        parameters=[*ADMIN_PAGE_PARAMETERS, SYNTHETIC, REASON],
        responses={200: AdminIntentRecordsPage, **READ_ERRORS},
    )
    @transaction.atomic
    def get(self, request):
        reason, synthetic = self.access(request)
        rows, cursor = paginate_admin(request, _intents(synthetic))
        response = Response(
            {"results": AdminIntentRecord(rows, many=True).data, "next_cursor": cursor}
        )
        _audit(request, reason, "PaymentIntentsQuery", request.user.pk)
        return _private(response)


class AdminPaymentIntentDetail(AdminPaymentRecords):
    @extend_schema(
        operation_id="getAdminPaymentIntent",
        tags=ADMIN_TAGS,
        parameters=[SYNTHETIC, REASON, ETAG],
        responses={200: AdminIntentRecord, **READ_ERRORS},
    )
    @transaction.atomic
    def get(self, request, intent_id):
        reason, synthetic = self.access(request)
        row = get_object_or_404(_intents(synthetic), pk=intent_id)
        _audit(request, reason, "PaymentIntent", row.pk)
        return _private(versioned_response(AdminIntentRecord(row).data, row.version))

    @extend_schema(
        operation_id="readAdminPaymentIntentWithPurpose",
        tags=ADMIN_TAGS,
        parameters=[SYNTHETIC, ETAG],
        request=AccessPurposeSerializer,
        responses={200: AdminIntentRecord, **READ_ERRORS},
    )
    def post(self, request, intent_id):
        return self.get(request, intent_id)


class AdminPaymentTransactionIntent(AdminPaymentRecords):
    @extend_schema(
        operation_id="getAdminPaymentTransactionIntent",
        tags=ADMIN_TAGS,
        parameters=[SYNTHETIC, REASON, ETAG],
        responses={200: AdminIntentRecord, **READ_ERRORS},
    )
    @transaction.atomic
    def get(self, request, payment_id):
        reason, synthetic = self.access(request)
        payment = _payment(payment_id, synthetic)
        row = get_object_or_404(_intents(synthetic), pk=payment.intent_id)
        _audit(request, reason, "PaymentIntent", row.pk)
        return _private(versioned_response(AdminIntentRecord(row).data, row.version))


class AdminPaymentRefundList(AdminPaymentRecords):
    @extend_schema(
        operation_id="listAdminPaymentRefunds",
        tags=ADMIN_TAGS,
        parameters=[*ADMIN_PAGE_PARAMETERS, SYNTHETIC, REASON],
        responses={200: AdminRefundRecordsPage, **READ_ERRORS},
    )
    @transaction.atomic
    def get(self, request, payment_id):
        reason, synthetic = self.access(request)
        payment = _payment(payment_id, synthetic)
        rows, cursor = paginate_admin(
            request, _refunds(payment, synthetic), ordering=("-confirmed_at", "-id")
        )
        response = Response(
            {"results": AdminRefundRecord(rows, many=True).data, "next_cursor": cursor}
        )
        _audit(request, reason, "PaymentTransaction", payment.pk)
        return _private(response)


class AdminPaymentRefundDetail(AdminPaymentRecords):
    @extend_schema(
        operation_id="getAdminPaymentRefund",
        tags=ADMIN_TAGS,
        parameters=[SYNTHETIC, REASON],
        responses={200: AdminRefundRecord, **READ_ERRORS},
    )
    @transaction.atomic
    def get(self, request, payment_id, refund_id):
        reason, synthetic = self.access(request)
        payment = _payment(payment_id, synthetic)
        row = get_object_or_404(_refunds(payment, synthetic), pk=refund_id)
        _audit(request, reason, "PaymentRefund", row.pk)
        return _private(Response(AdminRefundRecord(row).data))
