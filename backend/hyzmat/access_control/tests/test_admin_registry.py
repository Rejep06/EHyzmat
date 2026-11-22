from datetime import timedelta
from itertools import pairwise
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.hashers import make_password
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from hyzmat.accounts.models import User
from hyzmat.audit.models import AdminAction, AuditEvent
from hyzmat.catalog.models import Category, CategoryGroup, PricingModel, Workflow
from hyzmat.executors.models import (
    ExecutorProfile,
    ExecutorService,
    VerificationCase,
    VerificationKind,
    VerificationState,
)
from hyzmat.geo.models import City, Region, RegionKind

from ..admin_scope import access_revision
from ..credentials import totp_for_nonce
from ..models import (
    Action,
    AdminCredential,
    GrantCommand,
    Permission,
    Restriction,
    Role,
    RoleGrant,
    Scope,
)

ADMIN = "/api/v1/admin"
PASSWORD = "registry testing passphrase only"


def staff_grant(user, *actions, role=Role.SUPPORT, region_id=None, category_id=None, **dates):
    scope, _ = Scope.objects.get_or_create(region_id=region_id, category_id=category_id)
    grant = RoleGrant.objects.create(user=user, scope=scope, role=role, **dates)
    grant.permissions.add(*(Permission.objects.get_or_create(code=action)[0] for action in actions))
    return grant


def category(group, code, workflow):
    return Category.objects.create(
        group=group, code=code, name_ru=code, name_tk=code, workflow=workflow
    )


def city(code):
    region = Region.objects.create(code=code, name_ru=code, name_tk=code, kind=RegionKind.VELAYAT)
    return City.objects.create(region=region, code=code, name_ru=code, name_tk=code)


def service(profile, work, place):
    return ExecutorService.objects.create(
        profile=profile, category=work, city=place, pricing_model=PricingModel.FIXED
    )


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class AdminRegistryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user("+99361123461")
        cls.owner = User.objects.create_user("+99361123462")
        cls.credential = AdminCredential.objects.create(
            user=cls.admin, password_hash=make_password(PASSWORD)
        )
        cls.owner_credential = AdminCredential.objects.create(
            user=cls.owner, password_hash=make_password(PASSWORD)
        )
        staff_grant(cls.owner, Action.GRANTS_MANAGE, role=Role.SUPER_ADMIN)
        cls.a, cls.b = city("fixture-a"), city("fixture-b")
        group = CategoryGroup.objects.create(code="fixture", name_ru="Test", name_tk="Test")
        cls.taxi = category(group, "fixture-taxi", Workflow.TAXI)
        cls.delivery = category(group, "fixture-delivery", Workflow.DELIVERY)
        actions = (Action.USERS_REGISTRY_READ, Action.EXECUTORS_REGISTRY_READ)
        cls.grant_a = staff_grant(
            cls.admin, *actions, region_id=cls.a.region_id, category_id=cls.taxi.pk
        )
        cls.grant_b = staff_grant(
            cls.admin, *actions, region_id=cls.b.region_id, category_id=cls.delivery.pk
        )
        cls.first = ExecutorProfile.objects.create(
            user=User.objects.create_user("+99361123463"), display_name="Test A", home_city=cls.a
        )
        cls.second = ExecutorProfile.objects.create(
            user=User.objects.create_user("+99361123464"), display_name="Test B", home_city=cls.b
        )
        cls.cross = ExecutorProfile.objects.create(
            user=User.objects.create_user("+99361123465"), display_name="Hidden", home_city=cls.a
        )
        cls.first_service = service(cls.first, cls.taxi, cls.a)
        cls.second_service = service(cls.second, cls.delivery, cls.b)
        service(cls.first, cls.delivery, cls.a)
        service(cls.cross, cls.delivery, cls.a)
        for state in (VerificationState.REJECTED, VerificationState.SUBMITTED):
            cls.case = VerificationCase.objects.create(
                profile=cls.first,
                service=cls.first_service,
                region=cls.a.region,
                category=cls.taxi,
                kind=VerificationKind.CATEGORY,
                state=state,
            )

    def login(self, credential):
        client = Client(enforce_csrf_checks=True)
        csrf = client.get(f"{ADMIN}/auth/csrf", secure=True).json()["csrf_token"]
        response = client.post(
            f"{ADMIN}/auth/login",
            {
                "phone": credential.user.phone,
                "password": PASSWORD,
                "totp": totp_for_nonce(credential.mfa_nonce).now(),
            },
            content_type="application/json",
            secure=True,
            headers={"Origin": "https://testserver", "X-CSRFToken": csrf},
        )
        self.assertEqual(response.status_code, 200, response.content)
        return client, {
            "Origin": "https://testserver",
            "X-CSRFToken": response.json()["csrf_token"],
            "Idempotency-Key": str(uuid4()),
        }

    def test_snapshot_has_only_own_exact_rules_and_revokes_etag_and_direct_routes(self):
        client, _ = self.login(self.credential)
        url = f"{ADMIN}/me/effective-access"
        old = client.get(url, secure=True)
        self.assertEqual(old.status_code, 200, old.content)
        self.assertEqual(
            {rule["grant_id"] for rule in old.json()["rules"]},
            {str(self.grant_a.pk), str(self.grant_b.pk)},
        )
        marker = {"If-None-Match": old.headers["ETag"]}
        self.assertEqual(client.get(url, secure=True, headers=marker).status_code, 304)
        self.assertEqual(client.get(f"{ADMIN}/grants", secure=True).status_code, 403)
        probe = client.get(
            f"{url}/check",
            {
                "action": Action.EXECUTORS_REGISTRY_READ,
                "region_id": self.a.region_id,
                "category_id": self.delivery.pk,
            },
            secure=True,
        )
        self.assertFalse(probe.json()["allowed"])
        legacy = client.get(f"{ADMIN}/auth/me", secure=True).json()
        owner, headers = self.login(self.owner_credential)
        self.assertEqual(
            owner.post(
                f"{ADMIN}/grants/{self.grant_a.pk}/revoke",
                {"reason": "Revoke regional service access"},
                content_type="application/json",
                secure=True,
                headers=headers,
            ).status_code,
            200,
        )
        new = client.get(url, secure=True, headers=marker)
        self.assertEqual(new.status_code, 200)
        self.assertNotEqual(new.json()["access_revision"], old.json()["access_revision"])
        self.assertEqual(client.get(f"{ADMIN}/auth/me", secure=True).json(), legacy)
        self.assertEqual(
            client.get(f"{ADMIN}/executors/{self.first.pk}", secure=True).status_code, 404
        )

    def test_revision_changes_at_grant_and_restriction_time_boundaries(self):
        before = timezone.now()
        grant_time = before + timedelta(minutes=5)
        staff_grant(
            self.admin,
            Action.USERS_REGISTRY_READ,
            starts_at=grant_time,
            expires_at=grant_time + timedelta(minutes=10),
        )
        Restriction.objects.create(
            user=self.admin,
            issued_by=self.owner,
            kind="SERVICE_AREA",
            scope=self.grant_a.scope,
            starts_at=before + timedelta(minutes=10),
            expires_at=before + timedelta(minutes=20),
        )
        revisions = []
        for minutes in (0, 5, 10, 15, 20):
            with patch(
                "hyzmat.access_control.admin_scope.timezone.now",
                return_value=before + timedelta(minutes=minutes),
            ):
                revisions.append(access_revision(self.admin))
        for first, second in pairwise(revisions):
            self.assertNotEqual(first, second)

    def test_registry_deduplicates_profiles_and_limits_nested_relationships(self):
        client, _ = self.login(self.credential)
        response = client.get(f"{ADMIN}/executors", secure=True)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertCountEqual(
            [row["id"] for row in response.json()["results"]],
            [str(self.first.pk), str(self.second.pk)],
        )
        self.assertEqual(
            client.get(f"{ADMIN}/executors/{self.cross.pk}", secure=True).status_code, 404
        )
        self.assertEqual(
            client.get(f"{ADMIN}/executors/{self.cross.pk}/services", secure=True).status_code,
            404,
        )
        url = f"{ADMIN}/executors/{self.first.pk}/services"
        entries = client.get(url, secure=True)
        self.assertEqual(entries.status_code, 200, entries.content)
        self.assertEqual(len(entries.json()["results"]), 1)
        row = entries.json()["results"][0]
        self.assertEqual(row["id"], str(self.first_service.pk))
        self.assertFalse(row["currently_eligible"])
        self.assertIsNone(row["latest_review_id"])
        review, _ = Permission.objects.get_or_create(code=Action.EXECUTOR_SERVICE_REVIEW)
        self.grant_a.permissions.add(review)
        reviewed = client.get(url, secure=True).json()["results"][0]
        self.assertEqual(reviewed["latest_review_id"], str(self.case.pk))
        self.assertEqual(reviewed["latest_review_state"], VerificationState.SUBMITTED)

    def test_user_list_is_minimized_and_category_filters_match_exact_pairs(self):
        client, _ = self.login(self.credential)
        users = client.get(f"{ADMIN}/users", secure=True)
        self.assertEqual(users.status_code, 200, users.content)
        rows = users.json()["results"]
        self.assertCountEqual(
            [row["id"] for row in rows], [str(self.first.user_id), str(self.second.user_id)]
        )
        self.assertEqual(set(rows[0]), {"id", "status", "locale", "created_at"})
        self.assertEqual(
            client.get(f"{ADMIN}/users/{self.cross.user_id}", secure=True).status_code, 404
        )
        crossed = client.get(
            f"{ADMIN}/users",
            {"region_id": self.a.region_id, "category_id": self.delivery.pk},
            secure=True,
        )
        self.assertEqual(crossed.json()["results"], [])

    def test_cursor_uses_tie_breaker_and_is_bound_to_filter_actor_and_access_revision(self):
        client, _ = self.login(self.credential)
        ExecutorProfile.objects.filter(pk=self.first.pk).update(created_at=self.second.created_at)
        url = f"{ADMIN}/executors"
        page = client.get(url, {"limit": 1}, secure=True).json()
        cursor = page["next_cursor"]
        self.assertIsNotNone(cursor)
        next_page = client.get(url, {"limit": 1, "cursor": cursor}, secure=True).json()
        self.assertNotEqual(next_page["results"], page["results"])
        self.assertIsNone(next_page["next_cursor"])
        params = {"limit": 1, "cursor": cursor}
        self.assertEqual(
            client.get(url, {**params, "display_name": "Test"}, secure=True).status_code, 400
        )
        self.assertEqual(client.get(f"{ADMIN}/users", params, secure=True).status_code, 400)
        self.grant_a.revoked_at = timezone.now()
        self.grant_a.save(update_fields=["revoked_at"])
        self.assertEqual(client.get(url, params, secure=True).status_code, 400)

    def test_regional_profile_before_service_is_visible_only_with_registry_permission(self):
        client, _ = self.login(self.credential)
        draft = ExecutorProfile.objects.create(
            user=User.objects.create_user("+99361123466"), display_name="Draft", home_city=self.a
        )
        url = f"{ADMIN}/executors/{draft.pk}"
        self.assertEqual(client.get(url, secure=True).status_code, 404)
        staff_grant(self.admin, Action.EXECUTORS_REGISTRY_READ, region_id=self.a.region_id)
        self.assertEqual(client.get(url, secure=True).json()["identity_status"], "UNVERIFIED")
        owner, _ = self.login(self.owner_credential)
        self.assertEqual(owner.get(url, secure=True).status_code, 403)

    def test_self_grant_commands_rejected_with_real_csrf_and_mfa(self):
        client, headers = self.login(self.owner_credential)
        command = {
            "user_id": str(self.owner.pk),
            "role": Role.SUPPORT,
            "reason": "Old access cleanup",
            "permissions": [Action.USERS_REGISTRY_READ],
        }
        response = client.post(
            f"{ADMIN}/grants",
            command,
            content_type="application/json",
            secure=True,
            headers=headers,
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["error"]["code"], "SELF_GRANT_FORBIDDEN")
        old_grant = staff_grant(self.owner, Action.USERS_REGISTRY_READ)
        response = client.post(
            f"{ADMIN}/grants/{old_grant.pk}/revoke",
            {"reason": "Old access cleanup"},
            content_type="application/json",
            secure=True,
            headers=headers,
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["error"]["code"], "SELF_GRANT_FORBIDDEN")
        self.assertFalse(GrantCommand.objects.filter(actor=self.owner).exists())
        self.assertFalse(AdminAction.objects.filter(event__actor=self.owner).exists())
        denied_events = AuditEvent.objects.filter(actor=self.owner, action__endswith=".self_denied")
        self.assertCountEqual(
            denied_events.values_list("action", flat=True),
            ["access.grant.create.self_denied", "access.grant.revoke.self_denied"],
        )
