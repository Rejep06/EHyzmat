import time
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.core.management import CommandError, call_command
from django.db import connections
from django.test import Client, TestCase, TransactionTestCase, override_settings

from hyzmat.access_control.authentication import ADMIN_SESSION
from hyzmat.access_control.credentials import TOTP_INTERVAL, authenticate_credential, totp_for_nonce
from hyzmat.access_control.models import (
    OWNER_BOOTSTRAP_ACTIONS,
    AdminCredential,
    Permission,
    Role,
    RoleGrant,
    Scope,
)
from hyzmat.audit.models import AdminAction, AuditEvent
from hyzmat.core.errors import DomainError

OWNER_PHONE = "+99366123456"
STAFF_PHONE = "+99367123456"
PASSWORD = "test admin passphrase requiring change"
PREFIX = "/api/v1/admin/"


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class AdminAuthenticationTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(OWNER_PHONE)
        self.staff = get_user_model().objects.create_user(STAFF_PHONE)
        self.credential = AdminCredential.objects.create(
            user=self.user, password_hash=make_password(PASSWORD)
        )
        scope = Scope.objects.create()
        grant = RoleGrant.objects.create(user=self.user, role=Role.SUPER_ADMIN, scope=scope)
        grant.permissions.add(
            *(Permission.objects.create(code=code) for code in OWNER_BOOTSTRAP_ACTIONS)
        )
        self.client = Client(enforce_csrf_checks=True)

    def start_session(self, body=None):
        csrf = self.client.get(PREFIX + "auth/csrf", secure=True).json()["csrf_token"]
        response = self.client.post(
            PREFIX + "auth/login",
            body or self.login_body(),
            content_type="application/json",
            secure=True,
            headers={"Origin": "https://testserver", "X-CSRFToken": csrf},
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["roles"], [Role.SUPER_ADMIN])
        cookie = response.cookies[settings.SESSION_COOKIE_NAME]
        self.assertTrue(cookie["httponly"])
        self.assertTrue(cookie["secure"])
        self.assertEqual(cookie["samesite"], "Strict")
        return response.json()["csrf_token"]

    def login_body(self):
        return {
            "phone": OWNER_PHONE,
            "password": PASSWORD,
            "totp": totp_for_nonce(self.credential.mfa_nonce).now(),
        }

    def test_login_requires_csrf_and_totp_is_single_use(self):
        body = self.login_body()
        response = self.client.post(
            PREFIX + "auth/login", body, content_type="application/json", secure=True
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["error"]["code"], "CSRF_FAILED")
        self.start_session(body)
        response = self.client.get(PREFIX + "auth/me", secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("phone", response.json())

        other = Client(enforce_csrf_checks=True)
        csrf = other.get(PREFIX + "auth/csrf", secure=True).json()["csrf_token"]
        response = other.post(
            PREFIX + "auth/login",
            body,
            content_type="application/json",
            secure=True,
            headers={"Origin": "https://testserver", "X-CSRFToken": csrf},
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["code"], "ADMIN_LOGIN_INVALID")
        self.assertEqual(AuditEvent.objects.filter(action="admin.auth.login").count(), 1)

    def test_idle_and_mfa_recovery_revoke_sessions(self):
        self.start_session()
        session = self.client.session
        state = session[ADMIN_SESSION]
        state["last_seen_at"] = int(time.time()) - settings.ADMIN_IDLE_TIMEOUT_SECONDS
        session[ADMIN_SESSION] = state
        session.save()
        response = self.client.get(PREFIX + "auth/me", secure=True)
        self.assertEqual(response.status_code, 401)

        session = self.client.session
        state["last_seen_at"] = int(time.time())
        session[ADMIN_SESSION] = state
        session.save()
        self.credential.generation += 1
        self.credential.save(update_fields=["generation"])
        self.assertEqual(self.client.get(PREFIX + "auth/me", secure=True).status_code, 401)

    def test_grant_retries_and_scope_mismatch(self):
        csrf = self.start_session()
        headers = {
            "Origin": "https://testserver",
            "X-CSRFToken": csrf,
            "Idempotency-Key": str(uuid4()),
        }
        body = {
            "user_id": str(self.staff.id),
            "role": Role.SUPPORT,
            "reason": "Review support cases",
            "permissions": ["executor.identity.review"],
        }
        url = PREFIX + "grants"
        first = self.client.post(
            url, body, content_type="application/json", secure=True, headers=headers
        )
        self.assertEqual(first.status_code, 201, first.content)
        replay = self.client.post(
            url, body, content_type="application/json", secure=True, headers=headers
        )
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(first.json(), replay.json())
        mismatch = self.client.post(
            url,
            {**body, "reason": "Other reason"},
            content_type="application/json",
            secure=True,
            headers=headers,
        )
        self.assertEqual(mismatch.status_code, 409)
        self.assertEqual(mismatch.json()["error"]["code"], "IDEMPOTENCY_CONFLICT")
        self.assertEqual(AdminAction.objects.filter(event__action="access.grant.create").count(), 1)
        revoke = self.client.post(
            url + f"/{first.json()['id']}/revoke",
            {"reason": "End of assignment"},
            content_type="application/json",
            secure=True,
            headers=headers,
        )
        self.assertEqual(revoke.status_code, 200, revoke.content)
        self.assertIsNotNone(revoke.json()["revoked_at"])
        response = self.client.get(url, secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["results"]), 2)

    def test_recent_mfa_is_required_for_grant_changes(self):
        csrf = self.start_session()
        session = self.client.session
        state = session[ADMIN_SESSION]
        state["reauthenticated_at"] = int(time.time()) - 1000
        session[ADMIN_SESSION] = state
        session.save()
        response = self.client.post(
            PREFIX + "grants",
            {},
            content_type="application/json",
            secure=True,
            headers={
                "Origin": "https://testserver",
                "X-CSRFToken": csrf,
                "Idempotency-Key": str(uuid4()),
            },
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["error"]["code"], "ADMIN_REAUTH_REQUIRED")

    def test_reauthentication_rotates_csrf_and_logout_revokes_session(self):
        csrf = self.start_session()
        headers = {"Origin": "https://testserver", "X-CSRFToken": csrf}
        credential = AdminCredential.objects.get(user=self.user)
        code = totp_for_nonce(credential.mfa_nonce).generate_otp(credential.last_totp_step + 1)
        response = self.client.post(
            PREFIX + "auth/reauthenticate",
            {"password": PASSWORD, "totp": code},
            content_type="application/json",
            secure=True,
            headers=headers,
        )
        self.assertEqual(response.status_code, 200, response.content)
        denied = self.client.generic("POST", PREFIX + "auth/logout", secure=True, headers=headers)
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.json()["error"]["code"], "CSRF_FAILED")
        headers["X-CSRFToken"] = response.json()["csrf_token"]
        self.assertEqual(
            self.client.generic(
                "POST", PREFIX + "auth/logout", secure=True, headers=headers
            ).status_code,
            204,
        )
        self.assertEqual(self.client.get(PREFIX + "auth/me", secure=True).status_code, 401)


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class AdminBootstrapTests(TestCase):
    @patch("sys.stdin.isatty", return_value=True)
    @patch("sys.stdout.isatty", return_value=True)
    @patch(
        "hyzmat.access_control.management.commands.configure_admin_access.matching_totp_step",
        return_value=1,
    )
    @patch("builtins.input", return_value="Initial operator")
    @patch("hyzmat.access_control.management.commands.configure_admin_access.getpass")
    def test_bootstrap_only_once_and_recovery_is_audited(self, prompts, *_):
        output = StringIO()
        prompts.side_effect = [OWNER_PHONE, PASSWORD, PASSWORD, "000000"]
        call_command("configure_admin_access", "bootstrap", stdout=output)
        owner = get_user_model().objects.get(phone=OWNER_PHONE)
        grant = RoleGrant.objects.get(role=Role.SUPER_ADMIN)
        self.assertEqual(grant.user_id, owner.id)
        self.assertNotIn(PASSWORD, output.getvalue())
        self.assertTrue(
            AdminAction.objects.filter(event__action="admin.credential.bootstrap").exists()
        )
        self.assertEqual(AdminCredential.objects.get(user=owner).generation, 1)

        prompts.side_effect = [STAFF_PHONE]
        with self.assertRaisesMessage(CommandError, "owner is already provisioned"):
            call_command("configure_admin_access", "bootstrap", stdout=StringIO())

        prompts.side_effect = [OWNER_PHONE, PASSWORD, PASSWORD, "000000"]
        call_command("configure_admin_access", "recover", stdout=StringIO())
        self.assertEqual(AdminCredential.objects.get(user=owner).generation, 2)
        self.assertTrue(
            AdminAction.objects.filter(event__action="admin.credential.recover").exists()
        )


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class ConcurrentAdminMfaTests(TransactionTestCase):
    def test_concurrent_use_of_one_totp_only_authenticates_once(self):
        user = get_user_model().objects.create_user(OWNER_PHONE)
        credential = AdminCredential.objects.create(
            user=user, password_hash=make_password(PASSWORD)
        )
        RoleGrant.objects.create(user=user, role=Role.SUPER_ADMIN, scope=Scope.objects.create())
        step = int(time.time()) // TOTP_INTERVAL
        code = totp_for_nonce(credential.mfa_nonce).generate_otp(step)
        started = Barrier(2)

        def verify():
            try:
                started.wait(timeout=5)
                authenticate_credential(phone=OWNER_PHONE, password=PASSWORD, code=code)
            except DomainError as exc:
                return exc.error_code
            finally:
                connections.close_all()
            return "authenticated"

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(verify)
            second = pool.submit(verify)
            results = [first.result(timeout=10), second.result(timeout=10)]
        self.assertCountEqual(results, ["authenticated", "ADMIN_LOGIN_INVALID"])
