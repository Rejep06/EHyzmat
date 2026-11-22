"""Optional contract adapter for an operator-selected bank/payment gateway.

This is NOT a connection to a particular bank. Checkout never grants access;
only an authenticated, reconciled server callback can confirm a payment.
"""
import json
import re

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from redis.exceptions import RedisError

from hyzmat.accounts.rate_limits import INCREMENT_WITH_TTL, _counter_store, rate_limited
from hyzmat.accounts.security import digest
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.core.errors import DomainError
from hyzmat.geo.http import command_key
from hyzmat.integrations.http_json import UpstreamError, request_json
from hyzmat.integrations.payment_contract import checkout_url
from hyzmat.orders.api_http import validated

from . import services
from .models import HostedCheckout, PaymentEventOutcome, PaymentIntentStatus
from .providers import TestPaymentProvider, live_payments_available, unavailable
from .serializers import PaymentIntentCreate, PaymentTestEvent, PaymentWebhookReceipt
from .views import _no_store, _reject_duplicate_keys, _webhook_body


class HttpPaymentProvider(TestPaymentProvider):
    code = "HTTP"
    is_test = False


def http_provider():
    if not live_payments_available():
        raise unavailable()
    return HttpPaymentProvider(
        key=settings.HYZMAT_PAYMENT_HTTP_WEBHOOK_SECRET,
        payee=settings.HYZMAT_PAYMENT_HTTP_PAYEE,
    )


def hosted_checkout(actor, plan_id, key):
    provider = http_provider()
    cache = settings.CACHES["default"]
    counter = f"{cache.get('KEY_PREFIX', 'hyzmat')}:checkout:{digest('checkout', str(actor.pk))}"
    try:
        attempts = _counter_store(cache["LOCATION"]).eval(INCREMENT_WITH_TTL, 1, counter, 60)
    except (RedisError, OSError):
        raise unavailable() from None
    if attempts > 20:
        raise rate_limited()
    intent, _ = services.create_intent(actor, plan_id, key, provider=provider)
    if intent.status != PaymentIntentStatus.PENDING or intent.expires_at <= timezone.now():
        raise DomainError("PAYMENT_INTENT_CLOSED", "Платёжная попытка завершена или истекла.", status_code=409)
    saved = HostedCheckout.objects.filter(intent=intent).first()
    if saved is not None:
        if saved.expires_at <= timezone.now():
            raise DomainError("PAYMENT_INTENT_CLOSED", "Платёжная ссылка истекла.", status_code=409)
        try:
            checkout_url(saved.checkout_url, settings.HYZMAT_PAYMENT_CHECKOUT_HOSTS)
        except ValueError:
            raise unavailable() from None
        return intent, saved
    # No database lock is held during network I/O. Provider must deduplicate by intent UUID.
    try:
        reply = request_json(
            settings.HYZMAT_PAYMENT_HTTP_URL,
            timeout=8, max_bytes=8192,
            headers={"Authorization": f"Bearer {settings.HYZMAT_PAYMENT_HTTP_TOKEN}",
                     "Idempotency-Key": str(intent.pk)},
            body={"intent_id": str(intent.pk), "amount_minor": intent.amount_minor,
                  "currency": intent.currency, "payee": intent.payee,
                  "expires_at": intent.expires_at.isoformat(),
                  "return_url": settings.HYZMAT_PAYMENT_RETURN_URL},
        )
        if (not isinstance(reply, dict) or reply.get("intent_id") != str(intent.pk)
                or type(reply.get("amount_minor")) is not int
                or reply["amount_minor"] != intent.amount_minor
                or reply.get("currency") != intent.currency
                or reply.get("payee") != intent.payee
                or not isinstance(reply.get("session_id"), str)
                or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", reply["session_id"])):
            raise ValueError("Invalid gateway response")
        url = checkout_url(reply.get("checkout_url"), settings.HYZMAT_PAYMENT_CHECKOUT_HOSTS)
        # Never accept a gateway expiry extending the immutable intent window.
        from django.utils.dateparse import parse_datetime
        expiry = parse_datetime(reply.get("expires_at", ""))
        if expiry is None or timezone.is_naive(expiry) or not timezone.now() < expiry <= intent.expires_at:
            raise ValueError("Invalid gateway expiry")
    except (UpstreamError, ValueError, TypeError, KeyError):
        raise unavailable() from None
    with transaction.atomic():
        saved, created = HostedCheckout.objects.get_or_create(
            intent=intent,
            defaults={"session_id": reply["session_id"], "checkout_url": url, "expires_at": expiry},
        )
        if not created and (saved.session_id, saved.checkout_url) != (reply["session_id"], url):
            raise DomainError("PAYMENT_GATEWAY_CONFLICT", "Шлюз вернул разные сессии для одного платежа.", status_code=409)
    return intent, saved


@extend_schema(exclude=True)
class HostedCheckoutView(APIView):
    def post(self, request):
        data = validated(PaymentIntentCreate, request)
        intent, checkout = hosted_checkout(request.user, data["plan_version_id"], command_key(request))
        return _no_store(Response({"intent_id": intent.pk, "checkout_url": checkout.checkout_url,
            "expires_at": checkout.expires_at, "amount_minor": intent.amount_minor,
            "currency": intent.currency, "status": intent.status}, status=201))


@extend_schema(exclude=True)
class HttpPaymentWebhookView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    def post(self, request):
        provider = http_provider()
        body = _webhook_body(request)
        provider.verify_webhook(body,
            timestamp=request.headers.get("X-Hyzmat-Payment-Timestamp", ""),
            signature=request.headers.get("X-Hyzmat-Payment-Signature", ""))
        try:
            payload = json.loads(body.decode("utf-8"), object_pairs_hook=_reject_duplicate_keys)
        except (ValueError, UnicodeError, RecursionError):
            raise DomainError("BAD_REQUEST", "Некорректный JSON.") from None
        dto = PaymentTestEvent(data=payload)
        dto.is_valid(raise_exception=True)
        if dto.validated_data["insurance_transit_minor"]:
            raise DomainError("BAD_REQUEST", "Этот канал не принимает страховые платежи.")
        event = services.record_webhook(provider, dto.validated_data)
        if event.outcome == PaymentEventOutcome.REVIEW_REQUIRED:
            raise DomainError(event.result_code, "Платёжное сообщение требует сверки.", status_code=409)
        status = 202 if event.outcome == PaymentEventOutcome.WAITING_CAPTURE else 200
        return _no_store(Response(PaymentWebhookReceipt(event).data, status=status))
