import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.db import close_old_connections
from django.test import Client, TransactionTestCase, override_settings
from django.utils import timezone

from hyzmat.access_control.models import AdminCredential, Restriction, RestrictionKind
from hyzmat.accounts.models import AuthSession, OtpChallenge, PhoneChangeRequest, RefreshToken, User

PHONE = "+99365123456"
OTHER_PHONE = "+99366123456"
API = "/api/v1"


class MobileAuthenticationTests(TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        cache_config = {
            **settings.CACHES["default"],
            "KEY_PREFIX": f"auth-test-{uuid4()}",
        }
        self.enterContext(
            override_settings(
                ENVIRONMENT="test",
                HYZMAT_SMS_BACKEND="file",
                HYZMAT_SMS_DIRECTORY=self.directory,
                HYZMAT_PHONE_REGIONS=("TM",),
                CACHES={"default": cache_config},
            )
        )
        self.device = str(uuid4())
        self.idempotency_key = str(uuid4())

    def post(self, route, body, *, client=None, token=None, key=None, address=None):
        headers = {}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        if key is not None:
            headers["Idempotency-Key"] = key
        return (client or self.client).post(
            f"{API}{route}",
            body,
            content_type="application/json",
            headers=headers,
            REMOTE_ADDR=address or "127.0.0.1",
        )

    def get(self, route, token=None):
        return self.client.get(
            f"{API}{route}", headers={"Authorization": f"Bearer {token}"} if token else {}
        )

    def request_otp(self, phone=PHONE, *, key=None, device=None, address=None):
        return self.post(
            "/auth/otp/request",
            {"phone": phone, "device_id": device or self.device},
            key=key or self.idempotency_key,
            address=address,
        )

    def sms(self, challenge_id):
        return json.loads((self.directory / f"{challenge_id}.json").read_text())

    def code(self, challenge_id):
        return self.sms(challenge_id)["message"].split()[-1]

    def issued(self, phone=PHONE, *, key=None, device=None):
        response = self.request_otp(phone, key=key, device=device)
        self.assertEqual(response.status_code, 202, response.content)
        return response.json()["challenge_id"]

    def verify(self, challenge_id, code, *, device=None, client=None):
        return self.post(
            "/auth/otp/verify",
            {"challenge_id": challenge_id, "device_id": device or self.device, "code": code},
            client=client,
        )

    def sign_in(self, phone=PHONE, *, key=None, device=None):
        challenge = self.issued(phone, key=key, device=device)
        response = self.verify(challenge, self.code(challenge), device=device)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def refresh(self, tokens, *, device=None, client=None):
        return self.post(
            "/auth/token/refresh",
            {"device_id": device or self.device, "refresh_token": tokens["refresh_token"]},
            client=client,
        )

    def assert_code(self, response, status, code):
        self.assertEqual(response.status_code, status, response.content)
        self.assertEqual(response.json()["error"]["code"], code)

    def test_normalization_request_idempotency_cooldown_and_no_account_enumeration(self):
        User.objects.create_user(PHONE)
        first = self.request_otp("+993 65 123456")
        repeated = self.request_otp()
        self.assertEqual(first.status_code, 202, first.content)
        self.assertEqual(repeated.status_code, 202, repeated.content)
        self.assertEqual(first.json()["challenge_id"], repeated.json()["challenge_id"])
        self.assertEqual(set(first.json()), {"challenge_id", "expires_in", "resend_after"})
        self.assertEqual(len(list(self.directory.glob("*.json"))), 1)
        self.assertEqual(OtpChallenge.objects.count(), 1)
        self.assertEqual(OtpChallenge.objects.get().phone, PHONE)
        self.assert_code(self.request_otp(OTHER_PHONE), 409, "IDEMPOTENCY_CONFLICT")
        self.assert_code(self.request_otp(key=str(uuid4())), 429, "RATE_LIMITED")
        missing = self.request_otp(OTHER_PHONE, key=str(uuid4()))
        self.assertEqual(missing.status_code, 202, missing.content)
        self.assertEqual(set(first.json()), set(missing.json()))
        self.assertEqual(User.objects.count(), 1)

    @override_settings(HYZMAT_SMS_BACKEND="disabled")
    def test_disabled_gateway_is_explicit_and_creates_no_challenge(self):
        self.assert_code(self.request_otp(), 503, "PROVIDER_UNAVAILABLE")
        self.assertFalse(OtpChallenge.objects.exists())

    def test_phone_allowlist_and_invalid_values(self):
        for invalid in ("+1 202 555 0100", "+993", "123", PHONE + " ext 5"):
            with self.subTest(value=invalid):
                self.assertEqual(self.request_otp(invalid).status_code, 400)
        self.assertFalse(OtpChallenge.objects.exists())

    def test_expired_pending_dispatch_reports_unavailable_for_same_key(self):
        challenge = self.issued()
        OtpChallenge.objects.filter(pk=challenge).update(
            dispatched_at=None, created_at=timezone.now() - timedelta(seconds=20)
        )
        self.assert_code(self.request_otp(), 503, "PROVIDER_UNAVAILABLE")
        self.assertEqual(OtpChallenge.objects.count(), 1)
        self.assertEqual(len(list(self.directory.glob("*.json"))), 1)

    @patch("hyzmat.accounts.rate_limits.DEVICE_VERIFY_LIMIT", 2)
    def test_verification_rate_limit_counts_even_unknown_challenges(self):
        for _ in range(2):
            self.assert_code(self.verify(str(uuid4()), "123456"), 400, "OTP_INVALID_OR_EXPIRED")
        self.assert_code(self.verify(str(uuid4()), "123456"), 429, "RATE_LIMITED")

    @override_settings(HYZMAT_OTP_MAX_ATTEMPTS=2)
    def test_attempts_expiration_wrong_installation_and_one_time_use(self):
        challenge = self.issued()
        correct = self.code(challenge)
        wrong = "000000" if correct != "000000" else "000001"
        self.assert_code(
            self.verify(challenge, correct, device=str(uuid4())), 400, "OTP_INVALID_OR_EXPIRED"
        )
        self.assert_code(self.verify(challenge, wrong), 400, "OTP_INVALID_OR_EXPIRED")
        self.assert_code(self.verify(challenge, wrong), 400, "OTP_INVALID_OR_EXPIRED")
        self.assert_code(self.verify(challenge, correct), 400, "OTP_INVALID_OR_EXPIRED")
        stored = OtpChallenge.objects.get(pk=challenge)
        self.assertEqual(stored.attempts, 2)
        self.assertNotEqual(stored.code_digest, correct)
        expired = self.issued(OTHER_PHONE, key=str(uuid4()))
        OtpChallenge.objects.filter(pk=expired).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        self.assert_code(self.verify(expired, self.code(expired)), 400, "OTP_INVALID_OR_EXPIRED")
        self.assertFalse(User.objects.exists())

    def test_concurrent_otp_verification_is_one_time_on_postgresql(self):
        challenge = self.issued()
        correct = self.code(challenge)
        barrier = Barrier(2, timeout=5)

        def verify_concurrently():
            close_old_connections()
            try:
                barrier.wait()
                response = self.verify(challenge, correct, client=Client())
                return response.status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: verify_concurrently(), range(2)))

        self.assertEqual(sorted(results), [200, 400])
        self.assertEqual(AuthSession.objects.count(), 1)
        self.assertEqual(User.objects.count(), 1)
        self.assertFalse(User.objects.get().has_usable_password())

    def test_concurrent_otp_request_uses_one_challenge_and_one_sms(self):
        barrier = Barrier(2, timeout=5)

        def issue_concurrently():
            close_old_connections()
            try:
                barrier.wait()
                response = self.post(
                    "/auth/otp/request",
                    {"phone": PHONE, "device_id": self.device},
                    client=Client(),
                    key=self.idempotency_key,
                )
                return response.status_code, response.json().get("challenge_id")
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: issue_concurrently(), range(2)))

        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0][0], 202)
        self.assertEqual(OtpChallenge.objects.count(), 1)
        self.assertEqual(len(list(self.directory.glob("*.json"))), 1)

    def test_rotation_replay_revokes_only_the_affected_family(self):
        tokens = self.sign_in()
        self.assertFalse(RefreshToken.objects.filter(digest=tokens["refresh_token"]).exists())
        self.assertEqual(self.get("/me", tokens["access_token"]).status_code, 200)
        self.assert_code(self.refresh(tokens, device=str(uuid4())), 401, "AUTH_REQUIRED")
        replacement = self.refresh(tokens)
        self.assertEqual(replacement.status_code, 200, replacement.content)
        replacement = replacement.json()
        self.assertEqual(replacement["session_id"], tokens["session_id"])
        self.assertNotEqual(replacement["refresh_token"], tokens["refresh_token"])
        self.assert_code(self.get("/me", tokens["access_token"]), 401, "AUTH_REQUIRED")
        OtpChallenge.objects.update(created_at=timezone.now() - timedelta(minutes=2))
        unrelated = self.sign_in(key=str(uuid4()), device=str(uuid4()))
        self.assert_code(self.refresh(tokens), 401, "AUTH_REQUIRED")
        self.assert_code(self.get("/me", replacement["access_token"]), 401, "AUTH_REQUIRED")
        self.assertEqual(self.get("/me", unrelated["access_token"]).status_code, 200)
        family = AuthSession.objects.get(pk=tokens["session_id"]).refresh_family
        self.assertEqual(family.revoked_reason, "REFRESH_REPLAY")

    def test_concurrent_refresh_replay_revokes_the_replacement(self):
        tokens = self.sign_in()
        barrier = Barrier(2, timeout=5)

        def refresh_concurrently():
            close_old_connections()
            try:
                barrier.wait()
                response = self.refresh(tokens, client=Client())
                return response.status_code, response.json()
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: refresh_concurrently(), range(2)))

        self.assertEqual(sorted(status for status, _ in results), [200, 401])
        rotated = next(body for status, body in results if status == 200)
        self.assert_code(self.get("/me", rotated["access_token"]), 401, "AUTH_REQUIRED")

    def test_device_owner_scope_logout_and_live_account_status(self):
        first = self.sign_in()
        another = self.sign_in(OTHER_PHONE, key=str(uuid4()), device=str(uuid4()))
        my_devices = self.get("/me/devices", first["access_token"]).json()
        self.assertEqual(len(my_devices["results"]), 1)
        self.assertIsNone(my_devices["next_cursor"])
        device_id = my_devices["results"][0]["id"]
        other_auth = {"Authorization": f"Bearer {another['access_token']}"}
        self.assertEqual(
            self.client.delete(f"{API}/me/devices/{device_id}", headers=other_auth).status_code, 404
        )
        User.objects.filter(phone=OTHER_PHONE).update(status=User.Status.SUSPENDED)
        self.assert_code(self.get("/me", another["access_token"]), 401, "AUTH_REQUIRED")
        self.assertEqual(
            self.post("/auth/logout", {}, token=first["access_token"]).status_code, 204
        )
        self.assert_code(self.refresh(first), 401, "AUTH_REQUIRED")

    def test_account_restriction_disables_existing_tokens_and_staff_phone_change_is_denied(self):
        tokens = self.sign_in()
        user = User.objects.get(phone=PHONE)
        AdminCredential.objects.create(user=user, password_hash="!")
        blocked = self.post(
            "/auth/phone-change/request",
            {"phone": OTHER_PHONE},
            token=tokens["access_token"],
            key=str(uuid4()),
        )
        self.assert_code(blocked, 403, "FORBIDDEN_SCOPE")
        self.assertFalse(PhoneChangeRequest.objects.exists())
        issuer = User.objects.create_user(OTHER_PHONE)
        Restriction.objects.create(
            user=user, kind=RestrictionKind.ACCOUNT, issued_by=issuer, reason="Test restriction"
        )
        self.assert_code(self.get("/me", tokens["access_token"]), 401, "AUTH_REQUIRED")
        self.assert_code(self.refresh(tokens), 401, "AUTH_REQUIRED")

    def test_phone_change_requires_both_codes_revokes_and_notifies(self):
        tokens = self.sign_in()
        OtpChallenge.objects.update(created_at=timezone.now() - timedelta(minutes=2))
        response = self.post(
            "/auth/phone-change/request",
            {"phone": OTHER_PHONE},
            token=tokens["access_token"],
            key=str(uuid4()),
        )
        self.assertEqual(response.status_code, 202, response.content)
        change = response.json()
        current = change["current"]["challenge_id"]
        new = change["new"]["challenge_id"]
        self.assertEqual(self.sms(current)["phone"], PHONE)
        self.assertEqual(self.sms(new)["phone"], OTHER_PHONE)
        body = {"change_id": change["change_id"], "current_code": self.code(current)}
        correct = self.code(new)
        wrong = "000000" if correct != "000000" else "000001"
        wrong_response = self.post(
            "/auth/phone-change/verify",
            {**body, "new_code": wrong},
            token=tokens["access_token"],
        )
        self.assert_code(wrong_response, 400, "OTP_INVALID_OR_EXPIRED")
        self.assertTrue(User.objects.filter(phone=PHONE).exists())
        success = self.post(
            "/auth/phone-change/verify",
            {**body, "new_code": correct},
            token=tokens["access_token"],
        )
        self.assertEqual(success.status_code, 204, success.content)
        self.assertFalse(User.objects.filter(phone=PHONE).exists())
        self.assertTrue(User.objects.filter(phone=OTHER_PHONE).exists())
        self.assert_code(self.get("/me", tokens["access_token"]), 401, "AUTH_REQUIRED")
        self.assert_code(self.refresh(tokens), 401, "AUTH_REQUIRED")
        self.assertEqual(self.sms(change["change_id"])["phone"], PHONE)
        self.assertIsNotNone(PhoneChangeRequest.objects.get().notice_sent_at)
