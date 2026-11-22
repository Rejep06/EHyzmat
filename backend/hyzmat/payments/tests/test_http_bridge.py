"""Contract tests with a mocked bridge; not bank acceptance or a live payment."""
import json
from datetime import timedelta
from hashlib import sha256
from hmac import digest
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from hyzmat.accounts.models import User
from hyzmat.accounts.sessions import start_session
from hyzmat.billing.models import SubscriptionPeriod
from hyzmat.payments.models import HostedCheckout, PaymentIntent, PaymentTransaction
from hyzmat.payments.tests.test_payments import approved_plan

SECRET = "synthetic-webhook-test-secret-420671985abc"
PAYEE = "test-bridge-merchant"


@override_settings(
    ENVIRONMENT="test", HYZMAT_PAYMENT_BACKEND="http", HYZMAT_PAYMENT_HTTP_APPROVED=True,
    HYZMAT_PAYMENT_HTTP_URL="https://bridge.example.invalid/checkout",
    HYZMAT_PAYMENT_HTTP_TOKEN="synthetic-bearer-test-token-9762310458",
    HYZMAT_PAYMENT_HTTP_WEBHOOK_SECRET=SECRET,
    HYZMAT_PAYMENT_HTTP_PAYEE=PAYEE,
    HYZMAT_PAYMENT_CHECKOUT_HOSTS=("checkout.example.invalid",),
    HYZMAT_PAYMENT_RETURN_URL="https://app.example.invalid/payment-return",
)
class HttpBridgeTests(TestCase):
    def setUp(self):
        self.enterContext(override_settings(CACHES={
            "default": {**settings.CACHES["default"], "KEY_PREFIX": f"http-bridge-{uuid4()}"},
        }))
        self.user = User.objects.create_user("+99366121101")
        self.plan = approved_plan(self.user)
        token = start_session(self.user, uuid4(), timezone.now())
        self.mobile = APIClient()
        self.mobile.credentials(HTTP_AUTHORIZATION=f"Bearer {token.access_token}")
        self.key = str(uuid4())
        self.enterContext(patch("hyzmat.billing.policy.purchase_version", return_value=self.plan))

    def bridge(self, url, **kwargs):
        body = kwargs["body"]
        return {**body, "session_id": "contract-session-1", "checkout_url": "https://checkout.example.invalid/pay?id=1"}

    def checkout(self, **extra):
        return self.mobile.post("/api/v1/payments/checkout", {"plan_version_id": str(self.plan.pk), **extra},
            format="json", headers={"Idempotency-Key": self.key})

    def callback(self, intent, *, valid=True, **changes):
        body = json.dumps({"intent_id": str(intent.pk), "external_event_id": "contract-event-1",
            "external_transaction_id": "contract-transaction-1", "kind": "CAPTURED",
            "amount_minor": intent.amount_minor, "currency": "TMT", "payee": PAYEE,
            "occurred_at": intent.created_at.isoformat(), **changes}).encode()
        timestamp = str(int(timezone.now().timestamp()))
        signature = digest(SECRET.encode(), timestamp.encode() + b"." + body, sha256).hex() if valid else "0" * 64
        return APIClient().post("/api/v1/payment-webhooks/http", body, content_type="application/json",
            headers={"X-Hyzmat-Payment-Timestamp": timestamp, "X-Hyzmat-Payment-Signature": signature})

    def test_checkout_does_not_grant_paid_access(self):
        with patch("hyzmat.payments.http_bridge.request_json", side_effect=self.bridge):
            reply = self.checkout()
        self.assertEqual(reply.status_code, 201, reply.content)
        self.assertEqual(HostedCheckout.objects.count(), 1)
        self.assertFalse(PaymentTransaction.objects.exists())
        self.assertFalse(SubscriptionPeriod.objects.exists())

    def test_same_key_reuses_hosted_session_without_provider_call(self):
        with patch("hyzmat.payments.http_bridge.request_json", side_effect=self.bridge) as bridge:
            first = self.checkout(); second = self.checkout()
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(first.json(), second.json())
        bridge.assert_called_once()
        self.assertEqual(PaymentIntent.objects.count(), 1)

    def test_disabled_and_unapproved_do_not_contact_provider(self):
        with patch("hyzmat.payments.http_bridge.request_json") as bridge:
            with override_settings(HYZMAT_PAYMENT_BACKEND="disabled"):
                self.assertEqual(self.checkout().status_code, 503)
            with override_settings(HYZMAT_PAYMENT_HTTP_APPROVED=False):
                self.assertEqual(self.checkout().status_code, 503)
            bridge.assert_not_called()

    def test_client_cannot_override_price_or_callback_result(self):
        self.assertEqual(self.checkout(amount_minor=1).status_code, 400)
        self.assertEqual(self.checkout(success=True).status_code, 400)
        self.assertFalse(PaymentIntent.objects.exists())

    def test_unapproved_redirect_is_rejected(self):
        def wrong(url, **kwargs):
            return {**self.bridge(url, **kwargs), "checkout_url": "https://evil.example/pay"}
        with patch("hyzmat.payments.http_bridge.request_json", side_effect=wrong):
            self.assertEqual(self.checkout().status_code, 503)
        self.assertFalse(HostedCheckout.objects.exists())

    def test_valid_signature_and_matching_capture_grant_once(self):
        with patch("hyzmat.payments.http_bridge.request_json", side_effect=self.bridge):
            self.assertEqual(self.checkout().status_code, 201)
        intent = PaymentIntent.objects.get()
        first = self.callback(intent); second = self.callback(intent)
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(second.status_code, 200, second.content)
        self.assertEqual(PaymentTransaction.objects.count(), 1)
        self.assertEqual(SubscriptionPeriod.objects.count(), 1)

    def test_invalid_signature_never_grants_access(self):
        with patch("hyzmat.payments.http_bridge.request_json", side_effect=self.bridge):
            self.checkout()
        self.assertEqual(self.callback(PaymentIntent.objects.get(), valid=False).status_code, 401)
        self.assertFalse(PaymentTransaction.objects.exists())

    def test_mismatched_amount_is_quarantined_for_review(self):
        with patch("hyzmat.payments.http_bridge.request_json", side_effect=self.bridge):
            self.checkout()
        response = self.callback(PaymentIntent.objects.get(), amount_minor=1)
        self.assertEqual(response.status_code, 409, response.content)
        self.assertFalse(PaymentTransaction.objects.exists())

    def test_gateway_expiry_cannot_extend_payment_intent(self):
        def wrong(url, **kwargs):
            return {**self.bridge(url, **kwargs), "expires_at": (timezone.now() + timedelta(days=1)).isoformat()}
        with patch("hyzmat.payments.http_bridge.request_json", side_effect=wrong):
            self.assertEqual(self.checkout().status_code, 503)
        self.assertFalse(HostedCheckout.objects.exists())
