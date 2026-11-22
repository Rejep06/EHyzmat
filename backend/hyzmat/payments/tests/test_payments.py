import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from hashlib import sha256
from hmac import digest
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.db import IntegrityError, close_old_connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from hyzmat.access_control.credentials import totp_for_nonce
from hyzmat.access_control.models import Action, AdminCredential, Permission, Role, RoleGrant, Scope
from hyzmat.accounts.models import User
from hyzmat.accounts.sessions import start_session
from hyzmat.audit.models import AccessLog
from hyzmat.billing.models import Plan, PlanCode, PlanVersion, PlanVersionStatus, SubscriptionPeriod
from hyzmat.notifications.models import OutboxEvent
from hyzmat.payments import services
from hyzmat.payments.models import (
    PaymentEventOutcome,
    PaymentIntent,
    PaymentRefund,
    PaymentTransaction,
    PaymentWebhookEvent,
)

API = "/api/v1"
INTENTS = f"{API}/payment-intents"
CALLBACK = f"{API}/payment-webhooks/test"
ADMIN = f"{API}/admin"
SECRET = "hYzMaT-only-test-payment-HMAC-642307921"
PAYEE = "sandbox-account-only"
TEST_SETTINGS = {
    "ENVIRONMENT": "test",
    "HYZMAT_PAYMENT_BACKEND": "test",
    "HYZMAT_PAYMENT_TEST_SECRET": SECRET,
    "HYZMAT_PAYMENT_TEST_PAYEE": PAYEE,
}


def approved_plan(approver, code=PlanCode.EXECUTOR_STANDARD):
    plan, _ = Plan.objects.get_or_create(code=code)
    effective = timezone.now() - timedelta(hours=1)
    return PlanVersion.objects.create(
        plan=plan,
        price_minor=2200,
        duration_days=30,
        status=PlanVersionStatus.APPROVED,
        effective_at=effective,
        approved_at=effective,
        approved_by=approver,
    )


def payload(intent, external_transaction_id=None, **changes):
    return {
        "intent_id": str(intent.pk),
        "external_event_id": str(uuid4()),
        "external_transaction_id": external_transaction_id or str(uuid4()),
        "kind": "CAPTURED",
        "amount_minor": intent.amount_minor,
        "currency": "TMT",
        "payee": PAYEE,
        "occurred_at": timezone.now().isoformat(),
        **changes,
    }


def post_webhook(event, *, key=SECRET, delay=0, body=None):
    body = body if body is not None else json.dumps(event).encode()
    timestamp = str(int(timezone.now().timestamp()) - delay)
    signature = digest(key.encode(), timestamp.encode() + b"." + body, sha256).hex()
    return APIClient().post(
        CALLBACK,
        body,
        content_type="application/json; charset=utf-8",
        headers={"X-Test-Payment-Timestamp": timestamp, "X-Test-Payment-Signature": signature},
    )


@override_settings(
    **TEST_SETTINGS,
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class PaymentsApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.actor, cls.stranger, cls.finance, cls.scoped_staff = [
            User.objects.create_user(f"+9936612110{i}") for i in range(4)
        ]
        cls.plan = approved_plan(cls.actor)
        cls.other_plan = approved_plan(cls.actor, PlanCode.EXECUTOR_PRO)
        cls.password = "synthetic finance fixture password"
        global_scope, _ = Scope.objects.get_or_create(region_id=None, category_id=None)
        finance = RoleGrant.objects.create(
            user=cls.finance, role=Role.FINANCE_VIEWER, scope=global_scope, reason="test fixture"
        )
        finance.permissions.add(Permission.objects.get_or_create(code=Action.PAYMENTS_READ)[0])
        scoped = RoleGrant.objects.create(
            user=cls.scoped_staff, role=Role.SUPPORT, scope=global_scope, reason="test fixture"
        )
        scoped.permissions.add(Permission.objects.get_or_create(code=Action.PAYMENTS_READ)[0])
        for user in (cls.finance, cls.scoped_staff):
            AdminCredential.objects.create(user=user, password_hash=make_password(cls.password))

    def setUp(self):
        tokens = start_session(self.actor, uuid4(), timezone.now())
        self.mobile = APIClient()
        self.mobile.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens.access_token}")

    def create(self, *, plan=None, key=None, **changes):
        return self.mobile.post(
            INTENTS,
            {"plan_version_id": str((plan or self.plan).pk), **changes},
            format="json",
            headers={"Idempotency-Key": str(key or uuid4())},
        )

    def intent(self):
        response = self.create()
        self.assertEqual(response.status_code, 201, response.data)
        return PaymentIntent.objects.get(pk=response.data["id"])

    def assert_error(self, response, status_code, code):
        self.assertEqual(response.status_code, status_code, response.data)
        self.assertEqual(response.data["error"]["code"], code)

    def test_disabled_production_and_client_report_never_activate_purchase(self):
        self.assert_error(self.create(success=True), 400, "BAD_REQUEST")
        with self.settings(HYZMAT_PAYMENT_BACKEND="disabled"):
            self.assert_error(self.create(), 503, "PROVIDER_UNAVAILABLE")
            self.assert_error(post_webhook({}), 503, "PROVIDER_UNAVAILABLE")
        with self.settings(ENVIRONMENT="production"):
            self.assert_error(self.create(), 503, "PROVIDER_UNAVAILABLE")
            self.assert_error(post_webhook({}), 503, "PROVIDER_UNAVAILABLE")
        self.assertFalse(PaymentIntent.objects.exists())
        self.assertFalse(SubscriptionPeriod.objects.exists())

    def test_plan_snapshot_replay_private_and_valid_receipt_only(self):
        key = uuid4()
        created = self.create(key=key)
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data["status"], "PENDING")
        self.assertEqual(created.data["amount_minor"], 2200)
        self.assertIs(created.data["is_test"], True)
        self.assertNotIn("payee", created.data)
        self.assertEqual(self.create(key=key).data["id"], created.data["id"])
        self.assert_error(self.create(plan=self.other_plan, key=key), 409, "IDEMPOTENCY_CONFLICT")
        self.assertFalse(SubscriptionPeriod.objects.exists())

        intent = PaymentIntent.objects.get(pk=created.data["id"])
        event = payload(intent, fee_minor=110, insurance_transit_minor=50)
        for response in (
            post_webhook(event, key="wrong synthetic key"),
            post_webhook(event, delay=301),
        ):
            self.assert_error(response, 401, "PAYMENT_SIGNATURE_INVALID")
        self.assert_error(post_webhook(event, body=b"x" * 8193), 413, "PAYLOAD_TOO_LARGE")
        self.assertFalse(PaymentWebhookEvent.objects.exists())
        self.assertEqual(post_webhook(event).status_code, 200)
        self.assertEqual(post_webhook(event).status_code, 200)
        duplicate = {**event, "external_event_id": str(uuid4())}
        self.assertEqual(post_webhook(duplicate).status_code, 200)
        self.assert_error(post_webhook({**event, "amount_minor": 1}), 409, "IDEMPOTENCY_CONFLICT")
        payment = PaymentTransaction.objects.get()
        period = SubscriptionPeriod.objects.get(payment_reference=payment.pk)
        self.assertTrue(period.is_test)
        self.assertEqual(period.ends_at - period.starts_at, timedelta(days=30))
        self.assertEqual(OutboxEvent.objects.filter(topic="entitlements.changed").count(), 1)
        receipt_url = f"{INTENTS}/{intent.pk}/receipt"
        receipt = self.mobile.get(receipt_url)
        self.assertEqual(receipt.status_code, 200, receipt.data)
        self.assertEqual(receipt.data["refunded_minor"], 0)
        self.assertNotIn("fee_minor", receipt.data)
        outsider = APIClient()
        outsider.force_authenticate(self.stranger)
        self.assertEqual(outsider.get(receipt_url).status_code, 404)
        with self.settings(ENVIRONMENT="production"):
            self.assertEqual(self.mobile.get(receipt_url).status_code, 404)
            self.assertFalse(services.ledger(synthetic=True).exists())

    def test_signed_mismatches_are_reviewable_and_do_not_credit_access(self):
        intent = self.intent()
        for change in (
            {"amount_minor": intent.amount_minor - 1},
            {"currency": "USD"},
            {"payee": "other-merchant"},
            {"fee_minor": intent.amount_minor, "insurance_transit_minor": 1},
        ):
            response = post_webhook(payload(intent, **change))
            self.assert_error(response, 409, "PAYMENT_DETAILS_MISMATCH")
        self.assert_error(post_webhook(payload(intent, amount_minor="2200")), 400, "BAD_REQUEST")
        self.assertFalse(PaymentTransaction.objects.exists())
        self.assertFalse(SubscriptionPeriod.objects.exists())
        self.assertEqual(
            PaymentWebhookEvent.objects.filter(outcome=PaymentEventOutcome.REVIEW_REQUIRED).count(),
            4,
        )

    def test_refund_before_capture_partial_full_and_immutable_ledger(self):
        intent = self.intent()
        captured = payload(intent)
        partial = {
            **captured,
            "kind": "REFUNDED",
            "amount_minor": 800,
            "external_event_id": str(uuid4()),
            "external_refund_id": str(uuid4()),
        }
        self.assertEqual(post_webhook(partial).status_code, 202)
        self.assertFalse(PaymentRefund.objects.exists())
        self.assertEqual(post_webhook(captured).status_code, 200)
        self.assertEqual(post_webhook(partial).status_code, 200)
        self.assertIsNone(SubscriptionPeriod.objects.get().revoked_at)
        full = {
            **partial,
            "external_event_id": str(uuid4()),
            "external_refund_id": str(uuid4()),
            "amount_minor": 1400,
        }
        self.assertEqual(post_webhook(full).status_code, 200)
        self.assertEqual(post_webhook(full).status_code, 200)
        excess = {
            **partial,
            "external_event_id": str(uuid4()),
            "external_refund_id": str(uuid4()),
            "amount_minor": 1,
        }
        self.assert_error(post_webhook(excess), 409, "PAYMENT_DETAILS_MISMATCH")
        self.assertIsNotNone(SubscriptionPeriod.objects.get().revoked_at)
        self.assertEqual(SubscriptionPeriod.objects.count(), 1)
        self.assertEqual(self.mobile.get(f"{INTENTS}/{intent.pk}").data["status"], "REFUNDED")
        self.assertEqual(
            self.mobile.get(f"{INTENTS}/{intent.pk}/receipt").data["refunded_minor"], 2200
        )
        self.assertEqual(len(self.mobile.get(f"{INTENTS}/{intent.pk}/refunds").data["results"]), 2)
        self.assertEqual(services.reconcile_pending(), 0)
        with self.assertRaises(IntegrityError), transaction.atomic():
            PaymentTransaction.objects.update(amount_minor=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            PaymentRefund.objects.all().delete()

    def test_expired_intent_can_reconcile_on_time_historical_capture(self):
        then = timezone.now() - timedelta(minutes=20)
        with patch("hyzmat.payments.services.timezone.now", return_value=then):
            intent = self.intent()
        self.assertEqual(services.reconcile_pending(), 1)
        self.assertEqual(services.reconcile_pending(), 0)
        intent.refresh_from_db()
        self.assertEqual(intent.status, "EXPIRED")
        late_capture = payload(intent, occurred_at=intent.expires_at.isoformat())
        self.assert_error(post_webhook(late_capture), 409, "PAYMENT_DETAILS_MISMATCH")
        timely_capture = payload(intent, occurred_at=(then + timedelta(minutes=5)).isoformat())
        self.assertEqual(post_webhook(timely_capture).status_code, 200)
        self.assertGreater(SubscriptionPeriod.objects.get().starts_at, intent.expires_at)

    def admin_session(self, user):
        client = APIClient(enforce_csrf_checks=True)
        csrf = client.get(f"{ADMIN}/auth/csrf", secure=True).data["csrf_token"]
        credential = AdminCredential.objects.get(user=user)
        response = client.post(
            f"{ADMIN}/auth/login",
            {
                "phone": user.phone,
                "password": self.password,
                "totp": totp_for_nonce(credential.mfa_nonce).now(),
            },
            secure=True,
            format="json",
            headers={"X-CSRFToken": csrf, "Origin": "https://testserver"},
        )
        self.assertEqual(response.status_code, 200, response.data)
        return client

    def test_finance_authorization_and_synthetic_scope_are_separate(self):
        intent = self.intent()
        self.assertEqual(post_webhook(payload(intent)).status_code, 200)
        path = f"{ADMIN}/payment-transactions"
        denied = self.admin_session(self.scoped_staff).get(f"{path}?synthetic=true", secure=True)
        self.assert_error(denied, 403, "FORBIDDEN_SCOPE")
        finance = self.admin_session(self.finance)
        self.assertEqual(finance.get(path, secure=True).data["results"], [])
        isolated = finance.get(f"{path}?synthetic=true", secure=True)
        self.assertEqual(isolated.status_code, 200, isolated.data)
        self.assertEqual(isolated.data["results"][0]["amount_minor"], 2200)
        self.assert_error(
            finance.get(f"{ADMIN}/payment-reconciliation", secure=True), 403, "FORBIDDEN_SCOPE"
        )

    def test_admin_reads_audited_intent_and_refund_projections(self):
        intent = self.intent()
        finance = self.admin_session(self.finance)
        headers = {"X-Access-Reason": "Audit synthetic payment reconciliation"}
        path = f"{ADMIN}/payment-intents/{intent.pk}"
        self.assert_error(finance.get(f"{path}?synthetic=true", secure=True), 400, "BAD_REQUEST")
        self.assert_error(finance.get(path, secure=True, headers=headers), 404, "NOT_FOUND")
        before = finance.get(f"{path}?synthetic=true", secure=True, headers=headers)
        self.assertEqual(before.status_code, 200, before.content)
        self.assertIsNone(before.data["transaction_id"])
        self.assertEqual(before.data["amount_minor"], "2200")
        self.assertEqual(before.headers["ETag"], '"1"')
        self.assertNotIn("payee", before.data)
        reason = "Geleşigi barlamak — сверка намерения"
        localized = finance.post(
            f"{path}?synthetic=true",
            {"purpose": "COMPLIANCE_REVIEW", "reason": reason},
            secure=True,
            format="json",
            headers={
                "X-CSRFToken": finance.get(f"{ADMIN}/auth/csrf", secure=True).data["csrf_token"],
                "Origin": "https://testserver",
            },
        )
        self.assertEqual(localized.status_code, 200, localized.content)
        self.assertTrue(AccessLog.objects.filter(reason=reason).exists())
        capture = payload(intent)
        self.assertEqual(post_webhook(capture).status_code, 200)
        refund_event = {
            **capture,
            "kind": "REFUNDED",
            "amount_minor": 600,
            "external_event_id": str(uuid4()),
            "external_refund_id": str(uuid4()),
        }
        self.assertEqual(post_webhook(refund_event).status_code, 200)
        refund = PaymentRefund.objects.get()
        transaction_path = f"{ADMIN}/payment-transactions/{refund.payment_id}"
        linked = finance.get(
            f"{transaction_path}/intent?synthetic=true", secure=True, headers=headers
        )
        self.assertEqual(linked.status_code, 200, linked.content)
        self.assertEqual(linked.data["status"], "PARTIALLY_REFUNDED")
        self.assertEqual(linked.data["transaction_id"], str(refund.payment_id))
        refund_path = f"{transaction_path}/refunds"
        refunds = finance.get(f"{refund_path}?synthetic=true", secure=True, headers=headers)
        self.assertEqual(refunds.status_code, 200, refunds.content)
        listed = refunds.data["results"][0]
        self.assertEqual(listed["id"], str(refund.pk))
        self.assertEqual(listed["amount_minor"], "600")
        self.assertNotIn("external_refund_id", listed)
        self.assertNotIn("event_payload", listed)
        other_intent = self.intent()
        self.assertEqual(post_webhook(payload(other_intent)).status_code, 200)
        other_payment = PaymentTransaction.objects.get(intent=other_intent)
        malformed = (
            f"{ADMIN}/payment-transactions/{other_payment.pk}/refunds/{refund.pk}?synthetic=true"
        )
        self.assertEqual(finance.get(malformed, secure=True, headers=headers).status_code, 404)
        self.assertEqual(
            AccessLog.objects.filter(
                event__actor=self.finance, event__action="payments.records.read"
            ).count(),
            4,
        )
        with self.settings(
            ENVIRONMENT="production", ADMIN_MFA_KEY=settings.ADMIN_MFA_KEY or settings.SECRET_KEY
        ):
            self.assertEqual(
                finance.get(f"{path}?synthetic=true", secure=True, headers=headers).status_code, 404
            )


@override_settings(**TEST_SETTINGS)
class PaymentConcurrencyTests(TransactionTestCase):
    def test_global_provider_reference_race_credits_only_one_account(self):
        first, second = [User.objects.create_user(f"+9936612160{i}") for i in range(2)]
        plan = approved_plan(first)
        intents = [services.create_intent(actor, plan.pk, uuid4())[0] for actor in (first, second)]
        shared_external_id = str(uuid4())
        events = [payload(intent, shared_external_id) for intent in intents]
        gate = Barrier(2)

        def submit(event):
            close_old_connections()
            try:
                gate.wait(timeout=5)
                return post_webhook(event).status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = sorted(pool.map(submit, events))
        self.assertEqual(statuses, [200, 409])
        self.assertEqual(PaymentTransaction.objects.count(), 1)
        self.assertEqual(SubscriptionPeriod.objects.count(), 1)
