import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.db import close_old_connections
from django.test import Client, TransactionTestCase, override_settings
from django.utils import timezone

from hyzmat.access_control.authentication import ADMIN_SESSION
from hyzmat.access_control.credentials import totp_for_nonce
from hyzmat.access_control.models import Action, AdminCredential, Permission, Role, RoleGrant, Scope
from hyzmat.accounts.models import AuthSession, ManualOtpRequest, OtpChallenge, User
from hyzmat.accounts.security import otp_digest
from hyzmat.audit.models import AdminAction

PREFIX = "/api/v1/admin/"
MANAGER = "+99365123457"
OWNER = "+99366123457"
OPERATOR = "+99367123457"
NONAPPROVED = "+99368123457"
PASSWORD = "test passphrase for an isolated operator"


@override_settings(
    ENVIRONMENT="test",
    HYZMAT_PHONE_REGIONS=("TM",),
    HYZMAT_SMS_BACKEND="manual",
    HYZMAT_MANUAL_SMS_TEST_PHONES=(MANAGER, OWNER, OPERATOR),
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class ManualOtpTests(TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(
            override_settings(
                CACHES={
                    "default": {**settings.CACHES["default"], "KEY_PREFIX": f"manual-{uuid4()}"}
                }
            )
        )
        self.device = str(uuid4())
        self.key = str(uuid4())
        self.manager = User.objects.create_user(MANAGER)
        self.owner = User.objects.create_user(OWNER)
        self.operator = User.objects.create_user(OPERATOR)
        self.scope = Scope.objects.create()
        RoleGrant.objects.create(
            user=self.manager,
            role=Role.REGIONAL_MANAGER,
            scope=Scope.objects.create(region_id=uuid4()),
        )
        RoleGrant.objects.create(user=self.owner, role=Role.SUPER_ADMIN, scope=self.scope)
        self.operator_grant = RoleGrant.objects.create(
            user=self.operator, role=Role.SUPPORT, scope=self.scope
        )
        self.permission = Permission.objects.create(code=Action.MANUAL_OTP_HANDOFF)
        self.operator_grant.permissions.add(self.permission)
        self.credential = AdminCredential.objects.create(
            user=self.operator, password_hash=make_password(PASSWORD)
        )

    def login_admin(self):
        client = Client(enforce_csrf_checks=True)
        csrf = client.get(PREFIX + "auth/csrf", secure=True).json()["csrf_token"]
        headers = {"Origin": "https://testserver", "X-CSRFToken": csrf}
        response = client.post(
            PREFIX + "auth/login",
            {
                "phone": OPERATOR,
                "password": PASSWORD,
                "totp": totp_for_nonce(self.credential.mfa_nonce).now(),
            },
            content_type="application/json",
            secure=True,
            headers=headers,
        )
        self.assertEqual(response.status_code, 200, response.content)
        headers["X-CSRFToken"] = response.json()["csrf_token"]
        return client, headers

    def issue(self, phone=MANAGER, *, key=None):
        return self.client.post(
            "/api/v1/auth/otp/request",
            {"device_id": self.device, "phone": phone},
            headers={"Idempotency-Key": key or self.key},
            content_type="application/json",
        )

    def verify(self, challenge, code, *, device=None):
        return self.client.post(
            "/api/v1/auth/otp/verify",
            {"device_id": device or self.device, "challenge_id": challenge, "code": code},
            content_type="application/json",
        )

    def handoff(self, admin, headers, challenge, *, phone=MANAGER, reference=None):
        return admin.post(
            f"{PREFIX}otp/manual-requests/{challenge}/handoff",
            {
                "phone": phone,
                "reason": "PILOT_SIGN_IN",
                "verification_reference": str(reference or uuid4()),
            },
            content_type="application/json",
            secure=True,
            headers=headers,
        )

    def test_manager_mobile_code_is_released_once_without_possession_assertion(self):
        first = self.issue()
        self.assertEqual(first.status_code, 202, first.content)
        challenge = first.json()["challenge_id"]
        self.assertEqual(self.issue().json()["challenge_id"], challenge)
        self.assertEqual(set(first.json()), {"challenge_id", "expires_in", "resend_after"})
        obj = OtpChallenge.objects.get(pk=challenge)
        self.assertEqual(obj.code_digest, "")
        self.assertIsNone(obj.dispatched_at)
        self.assertEqual(self.verify(challenge, "123456").status_code, 400)

        admin, headers = self.login_admin()
        self.assertEqual(self.handoff(admin, {}, challenge).status_code, 403)
        self.assertEqual(self.handoff(admin, headers, challenge, phone=OWNER).status_code, 404)
        reference = uuid4()
        with self.assertLogs("hyzmat.core.middleware", level="INFO") as logs:
            release = self.handoff(admin, headers, challenge, reference=reference)
        self.assertEqual(release.status_code, 200, release.content)
        self.assertIn("no-store", release["Cache-Control"])
        code = release.json()["code"]
        self.assertRegex(code, r"^[0-9]{6}$")
        self.assertNotIn(code, "\n".join(logs.output))
        self.assertNotIn(MANAGER, "\n".join(logs.output))
        replay = self.handoff(admin, headers, challenge, reference=reference)
        self.assertEqual(replay.status_code, 409, replay.content)
        self.assertEqual(set(replay.json()), {"error"})
        obj.refresh_from_db()
        row = ManualOtpRequest.objects.get(challenge=obj)
        self.assertEqual(obj.code_digest, otp_digest(obj.pk, code))
        self.assertEqual((row.operator, row.recipient), (self.operator, self.manager))
        audit = AdminAction.objects.get(event__action=Action.MANUAL_OTP_HANDOFF)
        self.assertEqual(
            (audit.event.actor, audit.event.target_id, audit.reason),
            (self.operator, obj.pk, "PILOT_SIGN_IN"),
        )

        self.assertEqual(self.verify(challenge, code, device=str(uuid4())).status_code, 400)
        authenticated = self.verify(challenge, code)
        self.assertEqual(authenticated.status_code, 200, authenticated.content)
        self.assertEqual(AuthSession.objects.get().device.user, self.manager)
        self.manager.refresh_from_db()
        self.assertIsNone(self.manager.phone_verified_at)
        self.assertEqual(self.verify(challenge, code).status_code, 400)

    def test_allowlisting_protected_roles_and_fresh_mfa_are_enforced(self):
        self.assertEqual(self.issue(OWNER).status_code, 503)
        self.assertEqual(self.issue(OPERATOR).status_code, 503)
        self.assertEqual(self.issue(NONAPPROVED).status_code, 503)
        self.assertEqual(OtpChallenge.objects.count(), 0)
        challenge = self.issue().json()["challenge_id"]
        admin, headers = self.login_admin()

        session = admin.session
        state = session[ADMIN_SESSION]
        state["reauthenticated_at"] = int(time.time()) - settings.ADMIN_RECENT_MFA_SECONDS - 2
        session[ADMIN_SESSION] = state
        session.save()
        denied = self.handoff(admin, headers, challenge)
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.json()["error"]["code"], "ADMIN_REAUTH_REQUIRED")
        self.operator_grant.permissions.remove(self.permission)
        denied = self.handoff(admin, headers, challenge)
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.json()["error"]["code"], "FORBIDDEN_SCOPE")
        self.assertIsNone(ManualOtpRequest.objects.get().released_at)

    def test_otp_rejects_allowlist_environment_or_role_changes_after_handoff(self):
        challenge = self.issue().json()["challenge_id"]
        admin, headers = self.login_admin()
        result = self.handoff(admin, headers, challenge)
        self.assertEqual(result.status_code, 200, result.content)
        code = result.json()["code"]
        with override_settings(ENVIRONMENT="production"):
            self.assertEqual(self.verify(challenge, code).status_code, 400)
        with override_settings(HYZMAT_MANUAL_SMS_TEST_PHONES=(OWNER,)):
            self.assertEqual(self.verify(challenge, code).status_code, 400)
        additional = RoleGrant.objects.create(
            user=self.manager, role=Role.FINANCE_VIEWER, scope=self.scope
        )
        self.assertEqual(self.verify(challenge, code).status_code, 400)
        additional.revoked_at = timezone.now()
        additional.save(update_fields=["revoked_at"])
        ManualOtpRequest.objects.filter(pk=challenge).delete()
        self.assertEqual(self.verify(challenge, code).status_code, 400)
        self.assertEqual(AuthSession.objects.count(), 0)

    @override_settings(HYZMAT_OTP_TTL_SECONDS=3600)
    def test_transfer_budget_reference_and_expiry_are_enforced(self):
        first = self.issue()
        challenge = first.json()["challenge_id"]
        self.assertLessEqual(first.json()["expires_in"], 300)
        admin, headers = self.login_admin()
        reference = uuid4()
        self.assertEqual(
            self.handoff(admin, headers, challenge, reference=reference).status_code, 200
        )
        OtpChallenge.objects.filter(pk=challenge).update(
            created_at=timezone.now() - timedelta(seconds=settings.HYZMAT_OTP_RESEND_SECONDS + 1)
        )

        second = self.issue(key=str(uuid4()))
        self.assertEqual(second.status_code, 202, second.content)
        new_challenge = second.json()["challenge_id"]
        self.assertEqual(
            self.handoff(admin, headers, new_challenge, reference=reference).status_code, 409
        )
        with patch("hyzmat.accounts.manual_otp.HANDOFF_PER_HOUR", 1):
            self.assertEqual(self.handoff(admin, headers, new_challenge).status_code, 429)

        OtpChallenge.objects.filter(pk=new_challenge).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        self.assertEqual(self.handoff(admin, headers, new_challenge).status_code, 409)
        self.assertEqual(ManualOtpRequest.objects.filter(released_at__isnull=False).count(), 1)

    def test_two_staff_requests_only_reveal_one_code(self):
        challenge = self.issue().json()["challenge_id"]
        admin, headers = self.login_admin()
        barrier = Barrier(2)

        def send():
            close_old_connections()
            try:
                client = Client(enforce_csrf_checks=True)
                client.cookies.update(admin.cookies)
                barrier.wait(timeout=5)
                return self.handoff(client, headers, challenge).status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: send(), range(2)))
        self.assertEqual(sorted(results), [200, 409])
        self.assertEqual(
            AdminAction.objects.filter(event__action=Action.MANUAL_OTP_HANDOFF).count(), 1
        )
