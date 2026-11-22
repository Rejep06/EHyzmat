import json

from django.core.exceptions import RequestDataTooBig
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.access_control.authentication import AdminSessionAuthentication, require_recent_mfa
from hyzmat.access_control.authorization import require_permission
from hyzmat.access_control.models import Action, Role
from hyzmat.core.errors import DomainError
from hyzmat.core.views import ErrorEnvelopeSerializer
from hyzmat.geo.http import (
    IDEMPOTENCY_KEY,
    PAGE_PARAMS,
    collection_response,
    command_key,
    versioned_response,
)
from hyzmat.orders.api_http import validated

from . import serializers as dto
from . import services
from .models import PaymentEventOutcome
from .providers import MAX_WEBHOOK_BYTES, test_provider

PAYMENT_TAGS = ["payments"]
ADMIN_TAGS = ["admin payments"]
ERROR = ErrorEnvelopeSerializer
ETAG = OpenApiParameter("ETag", str, OpenApiParameter.HEADER, response=[200, 201], required=True)
SYNTHETIC = OpenApiParameter(
    "synthetic",
    bool,
    description="Include only test records, available in development/test. Defaults to false.",
)
SIGNATURE = OpenApiParameter(
    "X-Test-Payment-Signature",
    str,
    OpenApiParameter.HEADER,
    required=True,
    description="Hex HMAC-SHA256 of the ASCII delivery timestamp, a dot, and raw JSON bytes.",
)
TIMESTAMP = OpenApiParameter(
    "X-Test-Payment-Timestamp",
    str,
    OpenApiParameter.HEADER,
    required=True,
    description="Delivery Unix time in seconds, valid for five minutes.",
)


def _no_store(response):
    response["Cache-Control"] = "private, no-store"
    return response


def _parse_synthetic(request):
    value = request.query_params.get("synthetic", "false")
    if value not in {"true", "false"}:
        raise DomainError("BAD_REQUEST", "Параметр synthetic должен быть true или false.")
    return value == "true"


class PaymentIntentListView(APIView):
    @extend_schema(
        operation_id="listPaymentIntents",
        tags=PAYMENT_TAGS,
        parameters=PAGE_PARAMS,
        responses={200: dto.PaymentIntentPage, 400: ERROR, 401: ERROR},
    )
    def get(self, request):
        return _no_store(
            collection_response(
                request, services.intent_history(request.user), dto.PaymentIntentItem
            )
        )

    @extend_schema(
        operation_id="createPaymentIntent",
        tags=PAYMENT_TAGS,
        description=(
            "Create a test-only purchase intent for an approved effective plan version. "
            "No payment URL or transaction is created by the client."
        ),
        parameters=[IDEMPOTENCY_KEY, ETAG],
        request=dto.PaymentIntentCreate,
        responses={
            200: dto.PaymentIntentItem,
            201: dto.PaymentIntentItem,
            400: ERROR,
            401: ERROR,
            403: ERROR,
            404: ERROR,
            409: ERROR,
            503: ERROR,
        },
    )
    def post(self, request):
        data = validated(dto.PaymentIntentCreate, request)
        intent, created = services.create_intent(
            request.user, data["plan_version_id"], command_key(request)
        )
        return _no_store(
            versioned_response(
                dto.PaymentIntentItem(intent).data, intent.version, status=201 if created else 200
            )
        )


class PaymentIntentView(APIView):
    @extend_schema(
        operation_id="getPaymentIntent",
        tags=PAYMENT_TAGS,
        parameters=[ETAG],
        responses={200: dto.PaymentIntentItem, 401: ERROR, 404: ERROR},
    )
    def get(self, request, intent_id):
        intent = get_object_or_404(services.intent_history(request.user), pk=intent_id)
        return _no_store(versioned_response(dto.PaymentIntentItem(intent).data, intent.version))


class PaymentIntentReceiptView(APIView):
    @extend_schema(
        operation_id="getPaymentIntentReceipt",
        tags=PAYMENT_TAGS,
        responses={200: dto.PaymentReceiptItem, 401: ERROR, 404: ERROR},
    )
    def get(self, request, intent_id):
        payment = get_object_or_404(services.intent_receipts(request.user), intent_id=intent_id)
        return _no_store(Response(dto.PaymentReceiptItem(payment).data))


class PaymentIntentRefundsView(APIView):
    @extend_schema(
        operation_id="listPaymentIntentRefunds",
        tags=PAYMENT_TAGS,
        parameters=PAGE_PARAMS,
        responses={200: dto.PaymentRefundPage, 400: ERROR, 401: ERROR, 404: ERROR},
    )
    def get(self, request, intent_id):
        payment = get_object_or_404(services.intent_receipts(request.user), intent_id=intent_id)
        return _no_store(collection_response(request, payment.refunds.all(), dto.PaymentRefundItem))


def _reject_duplicate_keys(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError
    return result


def _webhook_body(request):
    media_type = request.content_type.split(";", 1)[0].strip().lower()
    if media_type != "application/json":
        raise DomainError("UNSUPPORTED_MEDIA_TYPE", "Требуется application/json.", status_code=415)
    try:
        length = int(request.META.get("CONTENT_LENGTH") or 0)
        if length < 0:
            raise ValueError
        if length > MAX_WEBHOOK_BYTES:
            raise RequestDataTooBig
        body = request.read(MAX_WEBHOOK_BYTES + 1)
        if len(body) > MAX_WEBHOOK_BYTES:
            raise RequestDataTooBig
    except ValueError:
        raise DomainError("BAD_REQUEST", "Некорректная длина запроса.") from None
    except RequestDataTooBig:
        raise DomainError(
            "PAYLOAD_TOO_LARGE", "Платёжное сообщение слишком велико.", status_code=413
        ) from None
    return body


class PaymentTestWebhookView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(
        operation_id="receiveTestPaymentWebhook",
        tags=PAYMENT_TAGS,
        description=(
            "Sandbox-only signed callback. Captures and refunds are deduplicated by provider "
            "references. A verified out-of-order refund may wait for its capture."
        ),
        parameters=[SIGNATURE, TIMESTAMP],
        request=dto.PaymentTestEvent,
        responses={
            200: dto.PaymentWebhookReceipt,
            202: dto.PaymentWebhookReceipt,
            400: ERROR,
            401: ERROR,
            404: ERROR,
            409: ERROR,
            413: ERROR,
            415: ERROR,
            503: ERROR,
        },
    )
    def post(self, request):
        provider = test_provider()
        body = _webhook_body(request)
        provider.verify_webhook(
            body,
            timestamp=request.headers.get("X-Test-Payment-Timestamp", ""),
            signature=request.headers.get("X-Test-Payment-Signature", ""),
        )
        try:
            payload = json.loads(body.decode("utf-8"), object_pairs_hook=_reject_duplicate_keys)
        except (ValueError, UnicodeError, RecursionError):
            raise DomainError("BAD_REQUEST", "Некорректное платёжное сообщение.") from None
        serializer = dto.PaymentTestEvent(data=payload)
        serializer.is_valid(raise_exception=True)
        event = services.record_webhook(provider, serializer.validated_data)
        if event.outcome == PaymentEventOutcome.REVIEW_REQUIRED:
            raise DomainError(
                event.result_code, "Платёжное сообщение требует сверки.", status_code=409
            )
        return _no_store(
            Response(
                dto.PaymentWebhookReceipt(event).data,
                status=202 if event.outcome == PaymentEventOutcome.WAITING_CAPTURE else 200,
            )
        )


class PaymentAdminView(APIView):
    authentication_classes = (AdminSessionAuthentication,)

    def require_finance(self, request):
        require_recent_mfa(request)
        require_permission(
            request.user,
            Action.PAYMENTS_READ,
            roles=(Role.FINANCE_VIEWER, Role.SUPER_ADMIN),
        )

    def require_reconciliation(self, request):
        require_recent_mfa(request)
        require_permission(request.user, Action.PAYMENTS_RECONCILE, roles=(Role.SUPER_ADMIN,))


class PaymentLedgerView(PaymentAdminView):
    @extend_schema(
        operation_id="listAdminPaymentTransactions",
        tags=ADMIN_TAGS,
        parameters=[*PAGE_PARAMS, SYNTHETIC],
        responses={200: dto.PaymentLedgerPage, 400: ERROR, 401: ERROR, 403: ERROR},
    )
    def get(self, request):
        self.require_finance(request)
        return _no_store(
            collection_response(
                request,
                services.ledger(synthetic=_parse_synthetic(request)),
                dto.PaymentLedgerItem,
            )
        )


class PaymentLedgerDetailView(PaymentAdminView):
    @extend_schema(
        operation_id="getAdminPaymentTransaction",
        tags=ADMIN_TAGS,
        parameters=[SYNTHETIC],
        responses={200: dto.PaymentLedgerItem, 400: ERROR, 401: ERROR, 403: ERROR, 404: ERROR},
    )
    def get(self, request, payment_id):
        self.require_finance(request)
        row = get_object_or_404(services.ledger(synthetic=_parse_synthetic(request)), pk=payment_id)
        return _no_store(Response(dto.PaymentLedgerItem(row).data))


class PaymentReconciliationView(PaymentAdminView):
    @extend_schema(
        operation_id="listAdminPaymentReconciliationEvents",
        tags=ADMIN_TAGS,
        parameters=[*PAGE_PARAMS, SYNTHETIC],
        responses={200: dto.PaymentReconciliationPage, 400: ERROR, 401: ERROR, 403: ERROR},
    )
    def get(self, request):
        self.require_reconciliation(request)
        return _no_store(
            collection_response(
                request,
                services.reconciliation_events(synthetic=_parse_synthetic(request)),
                dto.PaymentReconciliationItem,
            )
        )


class PaymentReconciliationDetailView(PaymentAdminView):
    @extend_schema(
        operation_id="getAdminPaymentReconciliationEvent",
        tags=ADMIN_TAGS,
        parameters=[SYNTHETIC],
        responses={
            200: dto.PaymentReconciliationItem,
            400: ERROR,
            401: ERROR,
            403: ERROR,
            404: ERROR,
        },
    )
    def get(self, request, event_id):
        self.require_reconciliation(request)
        row = get_object_or_404(
            services.reconciliation_events(synthetic=_parse_synthetic(request)), pk=event_id
        )
        return _no_store(Response(dto.PaymentReconciliationItem(row).data))
