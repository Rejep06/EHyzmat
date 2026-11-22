"""Run on a disposable PostGIS/Redis database; no SMS is sent by these tests."""
from datetime import timedelta
from uuid import uuid4

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.test import Client, TransactionTestCase, override_settings
from django.utils import timezone

from hyzmat.access_control.credentials import totp_for_nonce
from hyzmat.access_control.models import Action, AdminCredential, Permission, Role, RoleGrant, Scope
from hyzmat.accounts.models import ManualOtpRequest, OtpChallenge, User
from hyzmat.audit.models import AdminAction


@override_settings(
    ENVIRONMENT="test", HYZMAT_PHONE_REGIONS=("TM",),
    HYZMAT_SMS_BACKEND="manual_operator", HYZMAT_MANUAL_SMS_ACK_RISK=True,
    HYZMAT_MANUAL_SMS_PER_HOUR=120,
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class OperatorSmsTests(TransactionTestCase):
    phone = "+99365123457"
    password = "isolated operator test passphrase"
    queue_url = "/api/v1/admin/operations/sms"

    def setUp(self):
        self.enterContext(override_settings(CACHES={
            "default": {**settings.CACHES["default"], "KEY_PREFIX": f"operator-sms-{uuid4()}"},
        }))
        self.operator = User.objects.create_user("+99367123457")
        self.grant = RoleGrant.objects.create(user=self.operator, role=Role.SUPPORT, scope=Scope.objects.create())
        permission, _ = Permission.objects.get_or_create(code=Action.MANUAL_OTP_HANDOFF)
        self.grant.permissions.add(permission)
        self.credential = AdminCredential.objects.create(user=self.operator, password_hash=make_password(self.password))
        self.device = str(uuid4())
        self.key = str(uuid4())

    def issue(self, phone=None, key=None):
        return self.client.post("/api/v1/auth/otp/request",
            {"device_id": self.device, "phone": phone or self.phone}, content_type="application/json",
            headers={"Idempotency-Key": key or self.key})

    def login(self):
        client = Client(enforce_csrf_checks=True)
        csrf = client.get("/api/v1/admin/auth/csrf", secure=True).json()["csrf_token"]
        headers = {"Origin": "https://testserver", "X-CSRFToken": csrf}
        response = client.post("/api/v1/admin/auth/login", {
            "phone": self.operator.phone, "password": self.password,
            "totp": totp_for_nonce(self.credential.mfa_nonce).now(),
        }, secure=True, content_type="application/json", headers=headers)
        self.assertEqual(response.status_code, 200, response.content)
        headers["X-CSRFToken"] = response.json()["csrf_token"]
        return client, headers

    def reveal(self, client, headers, pk, confirmed=True):
        return client.post(f"{self.queue_url}/{pk}/reveal", {"phone_confirmed": confirmed},
            secure=True, headers=headers, content_type="application/json")

    def test_new_customer_waits_for_operator_and_verifies_only_correct_code(self):
        response = self.issue()
        self.assertEqual(response.status_code, 202, response.content)
        pk = response.json()["challenge_id"]
        self.assertEqual(self.issue().json()["challenge_id"], pk)
        challenge = OtpChallenge.objects.get(pk=pk)
        self.assertEqual(challenge.code_digest, "")
        self.assertIsNone(User.objects.get(phone=self.phone).phone_verified_at)
        admin, headers = self.login()
        pending = admin.get(self.queue_url, secure=True)
        self.assertEqual(pending.status_code, 200, pending.content)
        self.assertEqual(pending.json()["results"][0]["state"], "WAITING")
        self.assertNotIn("code", pending.json()["results"][0])
        revealed = self.reveal(admin, headers, pk)
        self.assertEqual(revealed.status_code, 200, revealed.content)
        code = revealed.json()["code"]
        challenge.refresh_from_db()
        self.assertNotEqual(challenge.code_digest, code)
        verified = self.client.post("/api/v1/auth/otp/verify", {
            "device_id": self.device, "challenge_id": pk, "code": code,
        }, content_type="application/json")
        self.assertEqual(verified.status_code, 200, verified.content)
        self.assertIsNotNone(User.objects.get(phone=self.phone).phone_verified_at)

    def test_staff_phone_cannot_use_operator_login(self):
        self.assertEqual(self.issue(self.operator.phone).status_code, 503)
        self.assertFalse(ManualOtpRequest.objects.exists())

    def test_unauthenticated_queue_is_denied(self):
        self.assertIn(self.client.get(self.queue_url).status_code, (401, 403))

    def test_explicit_permission_is_required(self):
        admin, headers = self.login()
        self.grant.permissions.clear()
        self.assertIn(admin.get(self.queue_url, secure=True).status_code, (401, 403))

    def test_reveal_requires_csrf_and_phone_confirmation(self):
        pk = self.issue().json()["challenge_id"]
        admin, headers = self.login()
        self.assertEqual(self.reveal(admin, {}, pk).status_code, 403)
        self.assertEqual(self.reveal(admin, headers, pk, False).status_code, 400)
        self.assertIsNone(ManualOtpRequest.objects.get(pk=pk).released_at)

    def test_one_time_reveal_and_idempotent_sent_marker(self):
        pk = self.issue().json()["challenge_id"]
        admin, headers = self.login()
        self.assertEqual(self.reveal(admin, headers, pk).status_code, 200)
        self.assertEqual(self.reveal(admin, headers, pk).status_code, 409)
        path = f"{self.queue_url}/{pk}/sent"
        first = admin.post(path, {}, content_type="application/json", headers=headers, secure=True)
        second = admin.post(path, {}, content_type="application/json", headers=headers, secure=True)
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(first.json(), second.json())
        self.assertIsNone(OtpChallenge.objects.get(pk=pk).consumed_at)

    def test_expired_request_not_listed_or_revealed(self):
        pk = self.issue().json()["challenge_id"]
        OtpChallenge.objects.filter(pk=pk).update(expires_at=timezone.now() - timedelta(seconds=1))
        admin, headers = self.login()
        self.assertEqual(admin.get(self.queue_url, secure=True).json()["results"], [])
        self.assertEqual(self.reveal(admin, headers, pk).status_code, 409)

    def test_disabled_mode_does_not_allow_queue(self):
        admin, _ = self.login()
        with override_settings(HYZMAT_SMS_BACKEND="disabled"):
            self.assertEqual(admin.get(self.queue_url, secure=True).status_code, 503)

    def test_account_promoted_to_staff_cannot_receive_preexisting_code(self):
        pk = self.issue().json()["challenge_id"]
        customer = User.objects.get(phone=self.phone)
        RoleGrant.objects.create(user=customer, role=Role.CATEGORY_MANAGER, scope=self.grant.scope)
        admin, headers = self.login()
        self.assertEqual(self.reveal(admin, headers, pk).status_code, 404)

    def test_legacy_handoff_endpoint_is_not_production_operator_api(self):
        pk = self.issue().json()["challenge_id"]
        admin, headers = self.login()
        response = admin.post(f"/api/v1/admin/otp/manual-requests/{pk}/handoff", {
            "phone": self.phone, "reason": "LEGACY_PILOT", "verification_reference": str(uuid4()),
        }, content_type="application/json", headers=headers, secure=True)
        self.assertEqual(response.status_code, 503, response.content)

    def test_queue_and_reveal_are_no_store(self):
        pk = self.issue().json()["challenge_id"]
        admin, headers = self.login()
        self.assertIn("no-store", admin.get(self.queue_url, secure=True)["Cache-Control"])
        reply = self.reveal(admin, headers, pk)
        self.assertIn("no-store", reply["Cache-Control"])
        self.assertFalse(AdminAction.objects.filter(reason__contains=reply.json()["code"]).exists())

    @override_settings(HYZMAT_MANUAL_SMS_PER_HOUR=1)
    def test_operator_limit_is_not_disabled(self):
        pk = self.issue().json()["challenge_id"]
        admin, headers = self.login()
        self.assertEqual(self.reveal(admin, headers, pk).status_code, 200)
        pk2 = self.issue("+99366123457", str(uuid4())).json()["challenge_id"]
        self.assertEqual(self.reveal(admin, headers, pk2).status_code, 429)
