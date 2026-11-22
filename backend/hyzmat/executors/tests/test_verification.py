import time
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from hyzmat.access_control.authentication import ADMIN_SESSION
from hyzmat.access_control.models import (
    Action,
    Permission,
    Restriction,
    RestrictionKind,
    Role,
    RoleGrant,
    Scope,
)
from hyzmat.audit.models import AccessLog
from hyzmat.catalog.models import (
    AssignmentMode,
    Category,
    CategoryAvailability,
    CategoryGroup,
    CategoryRequirement,
    CategoryWorkflowConfig,
    PricingModel,
    RequirementKind,
    Workflow,
)
from hyzmat.geo.models import City, Region, RegionKind

from ..models import (
    ExecutorProfile,
    Qualification,
    VerificationCase,
    VerificationCommand,
    VerificationState,
)

PROFILE_PATH = "/api/v1/executor/me"
MY_CASES = f"{PROFILE_PATH}/verification"
ADMIN_CASES = "/api/v1/admin/executor-verification"


def png_upload(*, content_type="image/png"):
    image = Image.new("RGB", (4, 4), "green")
    output = BytesIO()
    image.save(output, format="PNG")
    return SimpleUploadedFile("private-user-name.png", output.getvalue(), content_type=content_type)


class ExecutorVerificationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user = get_user_model()
        cls.owner = user.objects.create(phone="+99361123401")
        cls.other = user.objects.create(phone="+99361123402")
        cls.staff = user.objects.create(phone="+99361123403")
        cls.outsider = user.objects.create(phone="+99361123404")
        cls.region = Region.objects.create(
            code="fixture-region",
            name_ru="Test",
            name_tk="Test",
            kind=RegionKind.VELAYAT,
            is_launched=True,
            source_reference="test fixture",
        )
        cls.city = City.objects.create(
            region=cls.region,
            code="fixture-city",
            name_ru="Test",
            name_tk="Test",
            is_launched=True,
            source_reference="test fixture",
        )
        cls.group = CategoryGroup.objects.create(
            code="fixture-group",
            name_ru="Test",
            name_tk="Test",
            is_published=True,
        )
        cls.category = Category.objects.create(
            group=cls.group,
            code="fixture-home",
            name_ru="Test",
            name_tk="Test",
            workflow=Workflow.HOME_SERVICE,
            is_published=True,
        )
        cls.category.current_config = CategoryWorkflowConfig.objects.create(
            category=cls.category,
            assignment_modes=[AssignmentMode.DIRECT],
            default_assignment_mode=AssignmentMode.DIRECT,
            pricing_models=[PricingModel.NEGOTIATED],
        )
        cls.category.save(update_fields=["current_config"])
        CategoryAvailability.objects.create(
            category=cls.category, region=cls.region, is_enabled=True
        )
        cls.requirement = CategoryRequirement.objects.create(
            category=cls.category,
            code="fixture-qualification",
            kind=RequirementKind.QUALIFICATION,
            name_ru="Test",
            name_tk="Test",
        )

    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        caches = {
            **settings.CACHES,
            "default": {**settings.CACHES["default"], "KEY_PREFIX": self._testMethodName},
        }
        self.enterContext(
            self.settings(
                CACHES=caches,
                ENVIRONMENT="test",
                HYZMAT_KYC_LOCAL_STORAGE=True,
                HYZMAT_KYC_ROOT=Path(directory),
            )
        )
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        self.admin = APIClient()
        self.admin.force_authenticate(self.staff)
        profile = self.client.put(
            PROFILE_PATH,
            {
                "display_name": "Исполнитель",
                "biography": "Private phone +99361123401",
                "home_city_id": str(self.city.id),
            },
            format="json",
        )
        self.assertEqual(profile.status_code, 200, profile.content)
        self.profile_id = profile.json()["id"]

    def create_case(self, service_id=None):
        response = self.client.post(MY_CASES, {"service_id": service_id}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        return response

    def upload(self, case_id, *, requirement_id=None, file=None):
        data = {"file": file or png_upload()}
        if requirement_id:
            data["requirement_id"] = str(requirement_id)
        return self.client.post(f"{MY_CASES}/{case_id}/documents", data, format="multipart")

    def service(self):
        response = self.client.post(
            f"{PROFILE_PATH}/services",
            {
                "category_id": str(self.category.id),
                "city_id": str(self.city.id),
                "pricing_model": PricingModel.NEGOTIATED,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["id"]

    def grant(self, user, *actions, region_id=None, category_id=None):
        scope, _ = Scope.objects.get_or_create(region_id=region_id, category_id=category_id)
        grant = RoleGrant.objects.create(user=user, scope=scope, role=Role.SUPPORT, reason="test")
        grant.permissions.add(
            *(Permission.objects.get_or_create(code=action)[0] for action in actions)
        )

    @staticmethod
    def command(client, path, *, key, version, data=None):
        return client.post(
            path,
            data or {},
            format="json",
            HTTP_IDEMPOTENCY_KEY=key,
            HTTP_IF_MATCH=version,
        )

    def approve(self, case_id, document, *, key_prefix, valid_until=None):
        self.fresh_mfa(self.admin)
        submitted = self.command(
            self.client,
            f"{MY_CASES}/{case_id}/submit",
            key=f"{key_prefix}-submit",
            version=document["ETag"],
        )
        self.assertEqual(submitted.status_code, 200, submitted.content)
        started = self.command(
            self.admin,
            f"{ADMIN_CASES}/{case_id}/start",
            key=f"{key_prefix}-start",
            version=submitted["ETag"],
        )
        self.assertEqual(started.status_code, 200, started.content)
        decision_path = f"{ADMIN_CASES}/{case_id}/decision"
        payload = {
            "decision": VerificationState.APPROVED,
            "reason": "Проверено сотрудником",
            "proofs": [{"document_id": document.json()["id"], "valid_until": valid_until}],
        }
        options = {"key": f"{key_prefix}-approve", "version": started["ETag"], "data": payload}
        approved = self.command(self.admin, decision_path, **options)
        self.assertEqual(approved.status_code, 200, approved.content)
        replay = self.command(self.admin, decision_path, **options)
        self.assertEqual(replay.json(), approved.json())
        conflict = self.command(
            self.admin, decision_path, **{**options, "data": {**payload, "reason": "changed"}}
        )
        self.assertEqual(conflict.json()["error"]["code"], "IDEMPOTENCY_CONFLICT")
        return approved

    @staticmethod
    def fresh_mfa(client):
        session = client.session
        session[ADMIN_SESSION] = {"reauthenticated_at": time.time()}
        session.save()

    def test_admin_review_recovery_mfa_history_and_private_receipts(self):
        self.grant(self.staff, Action.EXECUTOR_IDENTITY_REVIEW, region_id=self.region.id)
        self.grant(self.other, Action.EXECUTOR_IDENTITY_REVIEW, region_id=self.region.id)
        secondary = APIClient()
        secondary.force_authenticate(self.other)
        self.fresh_mfa(secondary)
        case_id = self.create_case().json()["id"]
        uploaded = self.upload(case_id)
        submitted = self.command(
            self.client, f"{MY_CASES}/{case_id}/submit", key="submit", version=uploaded["ETag"]
        )
        path = f"{ADMIN_CASES}/{case_id}"
        started = self.command(self.admin, f"{path}/start", key="start", version=submitted["ETag"])
        self.assertEqual(started.status_code, 200, started.data)
        duplicate_start = self.command(
            secondary, f"{path}/start", key="second-start", version=submitted["ETag"]
        )
        self.assertEqual(duplicate_start.status_code, 412)
        detail = secondary.get(path).data
        self.assertFalse(detail["assigned_to_me"])
        self.assertIsNotNone(detail["submitted_at"])
        self.assertIsNone(detail["review_due_at"])
        self.assertFalse(detail["admission_verified"])
        self.assertEqual(detail["documents"], [])
        decisions = {action["command"]: action for action in detail["available_actions"]}
        self.assertEqual(decisions["DECIDE"]["unavailable_reason"], "NOT_ASSIGNED")
        self.assertEqual(decisions["REASSIGN"]["unavailable_reason"], "REVIEWER_ACTIVE")

        payload = {"decision": VerificationState.REJECTED, "reason": "Решение"}
        attempt = self.command(
            self.admin, f"{path}/decision", key="decide", version=started["ETag"], data=payload
        )
        self.assertEqual(attempt.data["error"]["code"], "ADMIN_REAUTH_REQUIRED")
        self.assertFalse(VerificationCommand.objects.filter(key="decide").exists())
        other_attempt = self.command(
            secondary, f"{path}/decision", key="other", version=started["ETag"], data=payload
        )
        self.assertEqual(other_attempt.data["error"]["code"], "INVALID_TRANSITION")
        claimed = self.command(
            secondary,
            f"{path}/reassign",
            key="recover",
            version=started["ETag"],
            data={"reason": "Передача после отзыва"},
        )
        self.assertEqual(claimed.status_code, 409)

        lookup = {"idempotency_key": "start"}
        self.assertEqual(self.admin.post(f"{path}/receipt", lookup, format="json").status_code, 200)
        self.assertEqual(secondary.post(f"{path}/receipt", lookup, format="json").status_code, 404)
        RoleGrant.objects.filter(user=self.staff).update(revoked_at=timezone.now())
        self.assertEqual(self.admin.post(f"{path}/receipt", lookup, format="json").status_code, 404)
        recovered = self.command(
            secondary,
            f"{path}/reassign",
            key="recover",
            version=started["ETag"],
            data={"reason": "Передача после отзыва"},
        )
        self.assertEqual(recovered.status_code, 200, recovered.data)
        self.assertTrue(secondary.get(path).data["assigned_to_me"])
        decided = self.command(
            secondary, f"{path}/decision", key="decide", version=recovered["ETag"], data=payload
        )
        replay = self.command(
            secondary, f"{path}/decision", key="decide", version=recovered["ETag"], data=payload
        )
        self.assertEqual(decided.status_code, 200, decided.data)
        self.assertEqual(decided.data, replay.data)
        receipt = secondary.post(f"{path}/receipt", {"idempotency_key": "decide"}, format="json")
        self.assertEqual(receipt.data["outcome"], "ACCEPTED")
        self.assertNotIn("reason", receipt.data)
        history = secondary.get(f"{path}/history").data["results"]
        self.assertEqual([row["command"] for row in history][-3:], ["start", "reassign", "decide"])
        self.assertEqual(history[-2]["staff_actor_id"], str(self.other.pk))
        self.assertTrue(all("reason" not in event for event in history))
        self.assertEqual(len(secondary.get(f"{ADMIN_CASES}?sort=submitted_at").data["results"]), 1)
        self.assertEqual(secondary.get(f"{ADMIN_CASES}?overdue=true").data["results"], [])

    def test_approvals_expiration_activation_and_public_projection(self):
        self.grant(
            self.staff,
            Action.EXECUTOR_IDENTITY_REVIEW,
            Action.EXECUTOR_IDENTITY_DOCUMENTS_READ,
            region_id=self.region.id,
        )
        self.grant(
            self.staff,
            Action.EXECUTOR_SERVICE_REVIEW,
            Action.EXECUTOR_SERVICE_DOCUMENTS_READ,
            region_id=self.region.id,
            category_id=self.category.id,
        )
        service_id = self.service()
        activation_path = f"{PROFILE_PATH}/services/{service_id}/activation"
        identity = self.create_case()
        identity_id = identity.json()["id"]
        identity_document = self.upload(identity_id)
        self.assertEqual(identity_document.status_code, 200, identity_document.content)
        self.approve(identity_id, identity_document, key_prefix="identity")

        service_case = self.create_case(service_id)
        service_case_id = service_case.json()["id"]
        self.assertEqual(
            self.client.get(f"{MY_CASES}/{service_case_id}").json()["requirements"][0]["id"],
            str(self.requirement.id),
        )
        denied = self.command(
            self.client,
            f"{MY_CASES}/{service_case_id}/submit",
            key="missing-file",
            version=service_case["ETag"],
        )
        self.assertEqual(denied.json()["error"]["code"], "VERIFICATION_REQUIRED")
        service_document = self.upload(service_case_id, requirement_id=self.requirement.id)
        self.assertEqual(service_document.status_code, 200, service_document.content)
        self.approve(service_case_id, service_document, key_prefix="service")
        self.assertEqual(Qualification.objects.count(), 1)

        with patch("hyzmat.catalog.services.IMPLEMENTED_WORKFLOWS", frozenset()):
            unopened = self.client.put(activation_path, {"is_active": True}, format="json")
            self.assertEqual(unopened.json()["error"]["code"], "REGION_NOT_LAUNCHED")
        with patch("hyzmat.catalog.services.IMPLEMENTED_WORKFLOWS", {Workflow.HOME_SERVICE}):
            activated = self.client.put(activation_path, {"is_active": True}, format="json")
            self.assertEqual(activated.status_code, 200, activated.content)
            self.assertTrue(activated.json()["eligible"])
            started_at = ExecutorProfile.objects.get(user=self.owner).first_service_activated_at
            self.assertIsNotNone(started_at)
            self.client.put(activation_path, {"is_active": False}, format="json")
            self.client.put(activation_path, {"is_active": True}, format="json")
            self.assertEqual(
                ExecutorProfile.objects.get(user=self.owner).first_service_activated_at,
                started_at,
            )
            available = {"service_id": service_id, "available": True}
            lease = self.client.put(f"{PROFILE_PATH}/availability", available, format="json")
            self.assertEqual(lease.status_code, 200, lease.content)
            repeated = self.client.put(f"{PROFILE_PATH}/availability", available, format="json")
            self.assertEqual(repeated.json(), lease.json())

            public = APIClient().get("/api/v1/executors", {"available": True})
            self.assertEqual(public.status_code, 200, public.content)
            profile = public.json()["results"][0]
            self.assertEqual(set(profile), {"id", "display_name", "services"})
            self.assertEqual(profile["id"], self.profile_id)
            self.assertIsNone(profile["services"][0]["rating"])
            self.assertNotIn(self.owner.phone, public.content.decode())
            capabilities = self.client.get("/api/v1/me/capabilities").json()["results"]
            by_code = {entry["code"]: entry for entry in capabilities}
            self.assertTrue(by_code["executor.standard.access"]["allowed"])
            self.assertTrue(by_code["executor.orders.accept"]["allowed"])
            self.assertEqual(
                APIClient().get("/api/v1/executors", {"min_rating": 4}).json()["results"], []
            )

            restriction = Restriction.objects.create(
                user=self.owner,
                issued_by=self.staff,
                kind=RestrictionKind.ACTION,
                action="executor.orders.accept",
                reason="test",
            )
            self.assertEqual(APIClient().get("/api/v1/executors").json()["results"], [])
            capabilities = self.client.get("/api/v1/me/capabilities").json()["results"]
            by_code = {entry["code"]: entry for entry in capabilities}
            self.assertFalse(by_code["executor.standard.access"]["allowed"])
            self.assertEqual(by_code["executor.orders.accept"]["reason"], "ACCOUNT_RESTRICTED")
            restriction.delete()
            Qualification.objects.update(valid_until=timezone.now() - timedelta(seconds=1))
            self.assertEqual(APIClient().get("/api/v1/executors").json()["results"], [])
            expired = self.client.put(activation_path, {"is_active": True}, format="json")
            self.assertEqual(expired.json()["error"]["code"], "CATEGORY_NOT_APPROVED")

    def test_legacy_vehicle_capacity_can_be_set_once_by_its_owner(self):
        created = self.client.post(
            "/api/v1/executor/me/vehicles",
            {"make": "Example", "model": "Vehicle", "color": "White"},
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        self.assertIsNone(created.json()["passenger_capacity"])
        self.assertIsNone(created.json()["luggage_capacity"])
        path = f"/api/v1/executor/me/vehicles/{created.json()['id']}/capacity"
        capacity = {"passenger_capacity": 4, "luggage_capacity": 0}
        stranger = APIClient()
        stranger.force_authenticate(self.outsider)
        self.assertEqual(stranger.put(path, capacity, format="json").status_code, 404)
        updated = self.client.put(path, capacity, format="json")
        self.assertEqual(updated.status_code, 200, updated.content)
        self.assertEqual(updated.json()["luggage_capacity"], 0)
        self.assertEqual(self.client.put(path, capacity, format="json").json(), updated.json())
        changed = self.client.put(path, {**capacity, "luggage_capacity": 2}, format="json")
        self.assertEqual(changed.status_code, 409)

    def test_file_ownership_review_scope_recent_mfa_and_audit(self):
        self.grant(self.staff, Action.EXECUTOR_IDENTITY_REVIEW, region_id=self.region.id)
        self.grant(self.outsider, Action.EXECUTOR_SERVICE_REVIEW, category_id=self.category.id)
        self.grant(self.owner, Action.EXECUTOR_IDENTITY_REVIEW, region_id=self.region.id)
        case = self.create_case().json()["id"]
        invalid = self.upload(case, file=png_upload(content_type="text/html"))
        self.assertEqual(invalid.status_code, 400)
        document = self.upload(case)
        self.assertEqual(document.status_code, 200, document.content)
        duplicate = self.upload(case)
        self.assertEqual(duplicate.json(), document.json())
        self.assertEqual(duplicate["ETag"], document["ETag"])
        document_id = document.json()["id"]
        my_file = f"{MY_CASES}/{case}/documents/{document_id}/content"
        admin_file = f"{ADMIN_CASES}/{case}/documents/{document_id}/content"
        response = self.client.get(my_file, HTTP_ACCEPT="image/png")
        self.assertEqual(
            response.status_code, 200, response.content if not response.streaming else ""
        )
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertNotIn("private-user-name", response["Content-Disposition"])
        self.assertTrue(b"".join(response.streaming_content).startswith(b"\x89PNG"))

        outsider = APIClient()
        outsider.force_authenticate(self.outsider)
        self.assertEqual(outsider.get(my_file).status_code, 404)
        self.assertEqual(self.admin.get(f"{ADMIN_CASES}/{case}").status_code, 404)

        stale = self.command(
            self.client,
            f"{MY_CASES}/{case}/submit",
            key="stale",
            version='"1"',
        )
        self.assertEqual(stale.status_code, 412)
        submitted = self.command(
            self.client,
            f"{MY_CASES}/{case}/submit",
            key="submit",
            version=document["ETag"],
        )
        self.assertEqual(submitted.status_code, 200, submitted.content)
        self.assertEqual(self.client.get(f"{ADMIN_CASES}/{case}").status_code, 404)
        self.assertEqual(outsider.get(f"{ADMIN_CASES}/{case}").status_code, 404)
        self.assertEqual(
            self.admin.post(admin_file, {"reason": "Проверка"}, format="json").status_code, 403
        )
        self.grant(self.staff, Action.EXECUTOR_IDENTITY_DOCUMENTS_READ, region_id=self.region.id)
        needs_mfa = self.admin.post(admin_file, {"reason": "Проверка"}, format="json")
        self.assertEqual(needs_mfa.json()["error"]["code"], "ADMIN_REAUTH_REQUIRED")

        session = self.admin.session
        session[ADMIN_SESSION] = {"reauthenticated_at": int(time.time())}
        session.save()
        denied_reason = self.admin.post(admin_file, {}, format="json")
        self.assertEqual(denied_reason.status_code, 400)
        read = self.admin.post(admin_file, {"reason": "Проверка"}, format="json")
        self.assertEqual(read.status_code, 200, read.content if not read.streaming else "")
        self.assertEqual(AccessLog.objects.get().reason, "Проверка")
        self.assertTrue(b"".join(read.streaming_content).startswith(b"\x89PNG"))

    def test_kyc_download_fails_closed_on_digest_mismatch(self):
        case_id = self.create_case().json()["id"]
        document = self.upload(case_id).json()
        path = settings.HYZMAT_KYC_ROOT / document["id"]
        data = path.read_bytes()
        path.write_bytes(bytes([data[0] ^ 1]) + data[1:])
        response = self.client.get(f"{MY_CASES}/{case_id}/documents/{document['id']}/content")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "PROVIDER_UNAVAILABLE")

    def test_configured_scanner_failure_does_not_publish_kyc(self):
        case_id = self.create_case().json()["id"]
        with self.settings(HYZMAT_PRIVATE_FILES_CLAMD_SOCKET=Path("/missing-private-files.sock")):
            response = self.upload(case_id)
        self.assertEqual(response.status_code, 503)
        self.assertFalse(VerificationCase.objects.get(pk=case_id).documents.exists())
        self.assertEqual(list(settings.HYZMAT_KYC_ROOT.iterdir()), [])

    def test_production_local_storage_disabled_and_fails_closed(self):
        case = self.create_case().json()["id"]
        with self.settings(ENVIRONMENT="production"):
            disabled = self.upload(case)
        self.assertEqual(disabled.status_code, 503)
        self.assertEqual(disabled.json()["error"]["code"], "PROVIDER_UNAVAILABLE")
        self.assertFalse(VerificationCase.objects.get(pk=case).documents.exists())

    def test_schedule_overlap_does_not_change_the_existing_windows(self):
        service_id = self.service()
        url = f"{PROFILE_PATH}/services/{service_id}/schedule"
        window = {"weekday": 0, "starts_at": "09:00:00", "ends_at": "10:00:00"}
        original = self.client.put(url, {"windows": [window]}, format="json")
        self.assertEqual(original.status_code, 200, original.content)
        overlap = self.client.put(
            url, {"windows": [window, {**window, "starts_at": "09:30:00"}]}, format="json"
        )
        self.assertEqual(overlap.json()["error"]["code"], "CALENDAR_CONFLICT")
        self.assertEqual(self.client.get(url).json(), original.json())
