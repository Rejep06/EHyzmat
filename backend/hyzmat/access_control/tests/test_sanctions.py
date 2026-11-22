import time
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.hashers import make_password
from django.db import transaction
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from hyzmat.access_control.authentication import ADMIN_SESSION
from hyzmat.access_control.authorization import is_restricted, restricted_actions
from hyzmat.access_control.credentials import totp_for_nonce
from hyzmat.access_control.models import (
    Action,
    AdminCredential,
    Appeal,
    Permission,
    Restriction,
    Role,
    RoleGrant,
    Sanction,
    Scope,
)
from hyzmat.accounts.models import User
from hyzmat.accounts.sessions import start_session
from hyzmat.audit.models import AccessLog, AdminAction
from hyzmat.case_evidence.models import CaseEvidence, EvidenceScan, EvidenceSource, EvidenceStatus
from hyzmat.cases.models import (
    CasePriority,
    CaseReason,
    CaseStatus,
    CaseTarget,
    Complaint,
    DisputeCase,
)
from hyzmat.geo.models import Region, RegionKind
from hyzmat.jobs.vacancies import public_vacancies
from hyzmat.jobs.vacancy_models import (
    EmployerKind,
    EmployerProfile,
    EmployerStatus,
    EmploymentType,
    Vacancy,
    VacancyStatus,
    WorkplaceMode,
)
from hyzmat.notifications.events import publish_pending
from hyzmat.notifications.models import OutboxEvent

BASE = "/api/v1"
ADMIN = f"{BASE}/admin"
RESTRICTIONS = f"{BASE}/restrictions"
PASSWORD = "Test admin passphrase for sanctions"


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class SanctionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner, cls.staff, cls.reviewer, cls.reporter, cls.target = [
            User.objects.create_user(f"+9936710050{i}") for i in range(5)
        ]
        cls.region, cls.other_region = [
            Region.objects.create(
                code=f"sanction-fixture-{i}",
                name_ru=f"Тест {i}",
                name_tk=f"Test {i}",
                kind=RegionKind.VELAYAT,
                is_launched=True,
                source_reference="test fixture",
            )
            for i in range(2)
        ]
        for actor, role, scope, permissions in (
            (
                cls.owner,
                Role.SUPER_ADMIN,
                Scope.objects.create(),
                (
                    Action.COMPLAINTS_REVIEW,
                    Action.RESTRICTIONS_MANAGE,
                    Action.RESTRICTION_APPEALS_REVIEW,
                ),
            ),
            (
                cls.staff,
                Role.MODERATOR,
                Scope.objects.create(region_id=cls.region.pk),
                (Action.COMPLAINTS_REVIEW, Action.RESTRICTIONS_MANAGE),
            ),
            (
                cls.reviewer,
                Role.MODERATOR,
                Scope.objects.get(region_id=None, category_id=None),
                (Action.RESTRICTION_APPEALS_REVIEW,),
            ),
        ):
            grant = RoleGrant.objects.create(user=actor, role=role, scope=scope, reason="fixture")
            grant.permissions.add(
                *(Permission.objects.get_or_create(code=code)[0] for code in permissions)
            )

    @staticmethod
    def api(actor):
        client = APIClient()
        client.force_authenticate(actor)
        return client

    def start_admin_session(self):
        credential = AdminCredential.objects.create(
            user=self.owner, password_hash=make_password(PASSWORD)
        )
        client = APIClient(enforce_csrf_checks=True)
        csrf = client.get(f"{ADMIN}/auth/csrf", secure=True).json()["csrf_token"]
        response = client.post(
            f"{ADMIN}/auth/login",
            {
                "phone": self.owner.phone,
                "password": PASSWORD,
                "totp": totp_for_nonce(credential.mfa_nonce).now(),
            },
            secure=True,
            format="json",
            headers={"X-CSRFToken": csrf, "Origin": "https://testserver"},
        )
        self.assertEqual(response.status_code, 200, response.data)
        return client, response.data["csrf_token"]

    def make_case(self, assigned_to, *, vacancy=None):
        now = timezone.now()
        complaint = Complaint.objects.create(
            reporter=self.reporter,
            reported_user=self.target,
            reason=CaseReason.HARASSMENT,
            description="Контакт после отказа.",
            desired_resolution="Проверить обращение.",
            target_type=CaseTarget.VACANCY if vacancy else CaseTarget.ACCOUNT,
            region_id=vacancy.region_id if vacancy else None,
            vacancy=vacancy,
            priority=CasePriority.SAFETY,
        )
        DisputeCase.objects.create(
            complaint=complaint,
            assigned_to=assigned_to,
            status=CaseStatus.IN_REVIEW,
            deadline_at=now + timedelta(days=7),
            respondent_visible_at=now,
        )
        evidence = CaseEvidence.objects.create(
            owner=self.reporter,
            complaint=complaint,
            source=EvidenceSource.IMAGE_UPLOAD,
            client_upload_id=uuid4(),
            upload_expires_at=now + timedelta(minutes=15),
            status=EvidenceStatus.FINALIZED,
            scan_result=EvidenceScan.SYNTHETIC,
            size_bytes=1,
            content_type="image/png",
            content=b"x",
            digest="f" * 64,
            finalized_at=now,
        )
        return complaint, evidence

    @staticmethod
    def post(client, path, payload, *, version=1, key=None, csrf=None):
        headers = {"Idempotency-Key": str(key or uuid4()), "If-Match": f'"{version}"'}
        if csrf:
            headers.update({"X-CSRFToken": csrf, "Origin": "https://testserver"})
        return client.post(path, payload, format="json", headers=headers, secure=bool(csrf))

    @staticmethod
    def issue_data(complaint, evidence, sanction=Sanction.TEMPORARY_ACCOUNT_RESTRICTION):
        return {
            "case_id": str(complaint.pk),
            "evidence_id": str(evidence.pk),
            "sanction": sanction,
            "expires_at": (timezone.now() + timedelta(days=7)).isoformat(),
            "reason": "Выявлено нарушение правила безопасности.",
        }

    def test_account_sanction_requires_mfa_keeps_session_and_notifies_privately(self):
        with transaction.atomic():
            token = start_session(self.target, uuid4(), timezone.now()).access_token
        mobile = APIClient()
        mobile.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        complaint, evidence = self.make_case(self.owner)
        data = self.issue_data(complaint, evidence)
        admin, csrf = self.start_admin_session()
        key = uuid4()
        path = f"{ADMIN}/restrictions"

        rejected = admin.post(path, data, format="json", secure=True)
        self.assertEqual(rejected.data["error"]["code"], "CSRF_FAILED")
        session = admin.session
        state = session[ADMIN_SESSION]
        state["reauthenticated_at"] = int(time.time()) - 10_000
        session[ADMIN_SESSION] = state
        session.save()
        stale_mfa = self.post(admin, path, data, key=key, csrf=csrf)
        self.assertEqual(stale_mfa.data["error"]["code"], "ADMIN_REAUTH_REQUIRED")
        state["reauthenticated_at"] = int(time.time())
        session[ADMIN_SESSION] = state
        session.save()

        issued = self.post(admin, path, data, key=key, csrf=csrf)
        self.assertEqual(issued.status_code, 201, issued.data)
        restriction_id = issued.data["id"]
        retry = self.post(admin, path, data, key=key, csrf=csrf)
        self.assertEqual(retry.status_code, 200, retry.data)
        self.assertEqual(retry.data["id"], restriction_id)
        collision = self.post(admin, path, {**data, "reason": "different"}, key=key, csrf=csrf)
        self.assertEqual(collision.data["error"]["code"], "IDEMPOTENCY_CONFLICT")
        duplicate = self.post(admin, path, data, csrf=csrf)
        self.assertEqual(duplicate.data["error"]["code"], "INVALID_TRANSITION")
        self.assertEqual(
            AdminAction.objects.filter(event__action="access.restriction.issue").count(), 1
        )
        self.assertEqual(
            restricted_actions(
                self.target,
                (
                    "orders.create",
                    "executor.orders.accept",
                    "chat.use",
                    "calls.use",
                    "appointments.read",
                    "appointments.cancel",
                    "delivery.proofs.submit",
                    "taxi.location.write",
                    "auth.session.use",
                ),
            ),
            {"orders.create", "executor.orders.accept", "chat.use", "calls.use"},
        )
        self.assertEqual(mobile.get(f"{RESTRICTIONS}/{restriction_id}").status_code, 200)
        case = mobile.get(f"{BASE}/complaints/{complaint.pk}")
        self.assertEqual(case.status_code, 200, case.data)
        self.assertEqual(
            self.api(self.reporter).get(f"{RESTRICTIONS}/{restriction_id}").status_code, 404
        )
        self.assertEqual(publish_pending(), 1)
        notifications = mobile.get(f"{BASE}/notifications").data["results"]
        self.assertEqual(
            [(item["type"], item["entity_id"], item["payload"]) for item in notifications],
            [("restriction.updated", restriction_id, {})],
        )
        self.assertEqual(self.api(self.reporter).get(f"{BASE}/notifications").data["results"], [])

    def test_restriction_appeal_uses_independent_reviewer_and_revokes_on_success(self):
        complaint, evidence = self.make_case(self.owner)
        with patch("hyzmat.access_control.sanction_views.require_recent_mfa"):
            issued = self.post(
                self.api(self.owner), f"{ADMIN}/restrictions", self.issue_data(complaint, evidence)
            )
            self.assertEqual(issued.status_code, 201, issued.data)
            path = f"{RESTRICTIONS}/{issued.data['id']}"
            mobile = self.api(self.target)
            key = uuid4()
            payload = {"statement": "Прошу пересмотреть действие ограничения."}
            first = self.post(mobile, path, payload, key=key)
            self.assertEqual(first.status_code, 201, first.data)
            retry = self.post(mobile, path, payload, key=key)
            self.assertEqual(retry.status_code, 200, retry.data)
            self.assertEqual(first.data["id"], retry.data["id"])
            self.assertEqual(
                self.post(mobile, path, payload).data["error"]["code"], "STALE_VERSION"
            )
            self.assertEqual(
                self.post(mobile, path, payload, version=2).data["error"]["code"],
                "INVALID_TRANSITION",
            )
            decision_url = f"{ADMIN}/restriction-appeals/{first.data['id']}"
            decision_data = {"decision": Appeal.Decision.OPEN_REVIEW, "reason": "Изучаю материалы."}
            self.assertEqual(
                self.post(self.api(self.owner), decision_url, decision_data).status_code, 404
            )
            reviewer = self.api(self.reviewer)
            queue = reviewer.get(f"{ADMIN}/restriction-appeals").data["results"]
            self.assertEqual([item["id"] for item in queue], [first.data["id"]])
            self.assertNotIn("statement", queue[0])
            self.assertEqual(reviewer.get(decision_url).status_code, 400)
            detail = reviewer.get(decision_url, headers={"X-Access-Reason": "Разбор апелляции"})
            self.assertEqual(detail.status_code, 200, detail.data)
            self.assertEqual(detail.data["evidence_id"], str(evidence.pk))
            self.assertEqual(AccessLog.objects.get().case_id, complaint.dispute.pk)
            opened = self.post(reviewer, decision_url, decision_data)
            self.assertEqual(opened.status_code, 200, opened.data)
            self.assertEqual(opened.data["status"], Appeal.Status.UNDER_REVIEW)
            finished = self.post(
                self.api(self.reviewer),
                decision_url,
                {"decision": Appeal.Decision.UPHOLD_APPEAL, "reason": "Основание пересмотрено."},
                version=2,
            )
            self.assertEqual(finished.status_code, 200, finished.data)
            self.assertEqual(finished.data["status"], Appeal.Status.UPHELD)
        self.assertIsNotNone(Restriction.objects.get(pk=issued.data["id"]).revoked_at)
        self.assertFalse(is_restricted(self.target, "chat.use"))
        self.assertEqual(
            list(
                OutboxEvent.objects.order_by("entity_version").values_list(
                    "entity_version", flat=True
                )
            ),
            [1, 2, 3, 4],
        )

    def test_jobs_scope_suppresses_vacancy_and_prohibits_privilege_escalation(self):
        now = timezone.now()
        employer = EmployerProfile.objects.create(
            owner=self.target,
            kind=EmployerKind.ORGANIZATION,
            display_name="Тест",
            region=self.region,
            status=EmployerStatus.VERIFIED,
        )
        vacancy = Vacancy.objects.create(
            employer=employer,
            region=self.region,
            title="Слесарь",
            responsibilities="Проверка оборудования",
            workplace_mode=WorkplaceMode.ONSITE,
            employment_type=EmploymentType.FULL_TIME,
            schedule="Будни",
            conditions="Официальное оформление",
            status=VacancyStatus.PUBLISHED,
            published_at=now,
            expires_at=now + timedelta(days=4),
        )
        complaint, evidence = self.make_case(self.staff, vacancy=vacancy)
        _, wrong_evidence = self.make_case(self.staff, vacancy=vacancy)
        path = f"{ADMIN}/restrictions"
        data = self.issue_data(complaint, evidence, Sanction.CATEGORY_PAUSE)
        self.assertTrue(public_vacancies().filter(pk=vacancy.pk).exists())
        with patch("hyzmat.access_control.sanction_views.require_recent_mfa"):
            unauthorized = self.post(self.api(self.reviewer), path, data)
            self.assertEqual(unauthorized.status_code, 404)
            unrelated = self.post(
                self.api(self.staff), path, {**data, "evidence_id": wrong_evidence.pk}
            )
            self.assertEqual(unrelated.status_code, 400, unrelated.data)
            global_restriction = self.post(
                self.api(self.staff),
                path,
                {**data, "sanction": Sanction.PERMANENT_RESTRICTION, "expires_at": None},
            )
            self.assertEqual(global_restriction.status_code, 403)
            issued = self.post(self.api(self.staff), path, data)
            self.assertEqual(issued.status_code, 201, issued.data)
        self.assertTrue(issued.data["jobs_scope"])
        self.assertFalse(public_vacancies().filter(pk=vacancy.pk).exists())
        self.assertTrue(is_restricted(self.target, "jobs.chat.use", region_id=self.region.pk))
        self.assertFalse(
            is_restricted(self.target, "jobs.chat.use", region_id=self.other_region.pk)
        )
        self.assertFalse(is_restricted(self.target, "chat.use", region_id=self.region.pk))
        self.assertFalse(is_restricted(self.target, "orders.create", region_id=self.region.pk))
