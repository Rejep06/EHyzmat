import csv
import time
from datetime import timedelta
from hashlib import sha256
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from hyzmat.access_control.authentication import ADMIN_SESSION
from hyzmat.access_control.credentials import totp_for_nonce
from hyzmat.access_control.models import Action, AdminCredential, Permission, Role, RoleGrant, Scope
from hyzmat.audit.models import AccessLog, AdminAction, AuditEvent
from hyzmat.geo.models import Region, RegionKind
from hyzmat.integrations.private_files import write_private_file
from hyzmat.jobs.application_models import JobApplication, JobApplicationStatus
from hyzmat.jobs.moderation import open_vacancy_case, prepare_application_exports
from hyzmat.jobs.moderation_models import (
    ApplicationExport,
    ApplicationExportStatus,
    JobModerationDecision,
    VacancyModerationState,
    VacancyReport,
    VacancyReportStatus,
)
from hyzmat.jobs.resume_models import CandidateResume, CandidateResumeVersion, ResumeFile
from hyzmat.jobs.vacancy_models import (
    EmployerKind,
    EmployerProfile,
    EmployerStatus,
    EmploymentType,
    Vacancy,
    VacancyRevision,
    VacancyStatus,
    WorkplaceMode,
)
from hyzmat.notifications.models import OutboxEvent
from hyzmat.orders.models import Order

PREFIX = "/api/v1"


class JobsModerationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user = get_user_model()
        cls.employer_user = user.objects.create_user("+99365111001")
        other_employer_user = user.objects.create_user("+99365111002")
        cls.reviewer = user.objects.create_user("+99365111003")
        cls.candidate = user.objects.create_user("+99365111004")
        cls.outsider = user.objects.create_user("+99365111005")
        cls.region = Region.objects.create(
            code="job-moderation-one",
            name_ru="Первый",
            name_tk="Bir",
            kind=RegionKind.VELAYAT,
            is_launched=True,
            source_reference="fixture",
        )
        cls.other_region = Region.objects.create(
            code="job-moderation-two",
            name_ru="Второй",
            name_tk="Iki",
            kind=RegionKind.VELAYAT,
            is_launched=True,
            source_reference="fixture",
        )
        cls.employer = EmployerProfile.objects.create(
            owner=cls.employer_user,
            kind=EmployerKind.ORGANIZATION,
            display_name="Мастерская",
            region=cls.region,
            status=EmployerStatus.PENDING_REVIEW,
        )
        cls.other_employer = EmployerProfile.objects.create(
            owner=other_employer_user,
            kind=EmployerKind.ORGANIZATION,
            display_name="Другой",
            region=cls.other_region,
            status=EmployerStatus.VERIFIED,
        )
        cls.vacancy, cls.revision = cls.make_vacancy(cls.employer, VacancyStatus.PENDING_REVIEW)
        cls.other_vacancy, cls.other_revision = cls.make_vacancy(
            cls.other_employer, VacancyStatus.PUBLISHED
        )
        cls.grant = RoleGrant.objects.create(
            user=cls.reviewer,
            scope=Scope.objects.create(region_id=cls.region.pk),
            role=Role.MODERATOR,
            reason="jobs scope fixture",
        )
        cls.grant.permissions.add(
            *[
                Permission.objects.get_or_create(code=action)[0]
                for action in (
                    Action.JOB_VACANCIES_MODERATE,
                    Action.JOB_APPLICATIONS_READ,
                    Action.JOB_APPLICATIONS_EXPORT,
                )
            ]
        )
        resume = CandidateResume.objects.create(candidate=cls.candidate)
        cls.resume_version = CandidateResumeVersion.objects.create(
            resume=resume,
            version=1,
            summary="Секретное резюме 123",
            skills=["Проверка"],
        )

    @classmethod
    def make_vacancy(cls, employer, status):
        now = timezone.now()
        vacancy = Vacancy.objects.create(
            employer=employer,
            region=employer.region,
            title="Слесарь",
            responsibilities="Ремонт оборудования",
            required_skills=["Диагностика"],
            workplace_mode=WorkplaceMode.REMOTE,
            employment_type=EmploymentType.FULL_TIME,
            schedule="Рабочие дни",
            conditions="Условия в объявлении",
            expires_at=now + timedelta(days=7),
            status=status,
            published_at=now if status == VacancyStatus.PUBLISHED else None,
        )
        revision = VacancyRevision.objects.create(
            vacancy=vacancy,
            revision=1,
            snapshot={"title": vacancy.title},
            created_by=employer.owner,
        )
        if status == VacancyStatus.PENDING_REVIEW:
            open_vacancy_case(vacancy)
        return vacancy, revision

    def setUp(self):
        self.admin = self.api(self.reviewer)
        self.owner = self.api(self.employer_user)

    @staticmethod
    def api(user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def post(self, client, path, payload, *, key=None, version=None):
        headers = {"Idempotency-Key": str(key or uuid4())}
        if version is not None:
            headers["If-Match"] = f'"{version}"'
        return client.post(PREFIX + path, payload, format="json", headers=headers)

    def decide(self, target, pk, decision, version, *, key=None):
        return self.post(
            self.admin,
            f"/admin/jobs/{target}/{pk}/decision",
            {"decision": decision, "reason": "Проверка модератором"},
            version=version,
            key=key,
        )

    def make_application(self, vacancy, revision):
        return JobApplication.objects.create(
            vacancy=vacancy,
            vacancy_revision=revision,
            candidate=self.candidate,
            resume_version=self.resume_version,
            cover_letter="Приватное сопроводительное письмо",
        )

    def test_decisions_require_recent_mfa(self):
        response = self.decide("employers", self.employer.pk, "VERIFY", 1)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["error"]["code"], "ADMIN_REAUTH_REQUIRED")
        self.assertFalse(JobModerationDecision.objects.exists())

    def test_admin_moderation_details_and_versions_are_scoped(self):
        employer_url = f"{PREFIX}/admin/jobs/employers/{self.employer.pk}"
        employer = self.admin.get(employer_url)
        self.assertEqual(employer.status_code, 200, employer.content)
        self.assertEqual(employer["ETag"], '"1"')
        self.assertNotIn("owner_id", employer.json())
        self.assertEqual(self.admin.get(employer_url + "/moderation").json()["results"], [])
        prefix = f"{PREFIX}/admin/jobs/vacancies"
        url = f"{prefix}/{self.vacancy.pk}"
        vacancy = self.admin.get(url)
        self.assertEqual(vacancy.status_code, 200, vacancy.content)
        self.assertEqual(vacancy.json()["current_revision"]["revision"], 1)
        self.assertEqual(vacancy.json()["current_revision"]["review_state"], "PENDING")
        self.assertEqual(vacancy.json()["available_interventions"], [])
        self.assertEqual(self.admin.get(f"{prefix}/{self.other_vacancy.pk}").status_code, 404)
        self.assertEqual(
            self.admin.get(f"{prefix}/{self.other_vacancy.pk}/revisions").status_code, 404
        )
        self.assertEqual(
            self.admin.get(f"{PREFIX}/admin/jobs/employers/{self.other_employer.pk}").status_code,
            404,
        )
        self.assertEqual(self.api(self.outsider).get(url).status_code, 403)
        with patch("hyzmat.jobs.admin_views.require_recent_mfa"):
            employer_review = self.decide("employers", self.employer.pk, "VERIFY", 1)
        self.assertEqual(employer_review.status_code, 200, employer_review.content)
        self.assertEqual(
            self.admin.get(employer_url + "/moderation").json()["results"][0]["action"], "VERIFY"
        )
        history = self.admin.get(url + "/revisions")
        self.assertEqual(history.status_code, 200, history.content)
        self.assertEqual(history.json()["results"][0]["content"]["title"], "Слесарь")

    @patch("hyzmat.jobs.admin_views.require_recent_mfa")
    def test_admin_intervention_is_scoped_versioned_and_idempotent(self, _recent_mfa):
        self.assertEqual(self.decide("employers", self.employer.pk, "VERIFY", 1).status_code, 200)
        self.assertEqual(self.decide("vacancies", self.vacancy.pk, "PUBLISH", 1).status_code, 200)
        path = f"/admin/jobs/vacancies/{self.vacancy.pk}/intervention"
        payload = {"decision": "PAUSE", "reason": "Открыта проверка объявления"}
        self.assertEqual(self.post(self.admin, path, payload, version=2).status_code, 403)
        self.grant.permissions.add(
            Permission.objects.get_or_create(code=Action.JOB_VACANCIES_INTERVENE)[0]
        )
        foreign_path = f"/admin/jobs/vacancies/{self.other_vacancy.pk}/intervention"
        self.assertEqual(self.post(self.admin, foreign_path, payload, version=1).status_code, 404)
        before = self.admin.get(f"{PREFIX}/admin/jobs/vacancies/{self.vacancy.pk}")
        self.assertEqual(before.json()["available_interventions"], ["PAUSE", "CLOSE"])
        self.assertEqual(self.post(self.admin, path, payload, version=1).status_code, 412)
        key = uuid4()
        paused = self.post(self.admin, path, payload, version=2, key=key)
        self.assertEqual(paused.status_code, 200, paused.content)
        self.assertEqual(paused["ETag"], '"3"')
        replay = self.post(self.admin, path, payload, version=2, key=key)
        self.assertTrue(replay.json()["replayed"])
        self.assertEqual(JobModerationDecision.objects.filter(action="PAUSE").count(), 1)
        cannot_resume = self.post(
            self.owner, f"/jobs/vacancies/{self.vacancy.pk}/resume", {}, version=3
        )
        self.assertEqual(cannot_resume.status_code, 409)
        closed = self.post(self.admin, path, {**payload, "decision": "CLOSE"}, version=3)
        self.assertEqual(closed.status_code, 200, closed.content)
        self.vacancy.refresh_from_db()
        self.assertEqual(self.vacancy.status, VacancyStatus.CLOSED)
        self.assertEqual(self.vacancy.revision, self.revision.revision)
        self.assertEqual(self.vacancy.revisions.get().snapshot, self.revision.snapshot)

    @override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
    def test_admin_resume_access_requires_csrf_mfa_purpose_and_explicit_scoped_grant(self):
        password = "fixture admin key for CV review"
        credential = AdminCredential.objects.create(
            user=self.reviewer, password_hash=make_password(password)
        )
        client = APIClient(enforce_csrf_checks=True)
        auth_url = f"{PREFIX}/admin/auth"
        csrf = client.get(auth_url + "/csrf", secure=True).json()["csrf_token"]
        authenticated = client.post(
            auth_url + "/login",
            {
                "phone": self.reviewer.phone,
                "password": password,
                "totp": totp_for_nonce(credential.mfa_nonce).now(),
            },
            format="json",
            secure=True,
            headers={"Origin": "https://testserver", "X-CSRFToken": csrf},
        )
        self.assertEqual(authenticated.status_code, 200, authenticated.content)
        headers = {
            "Origin": "https://testserver",
            "X-CSRFToken": authenticated.json()["csrf_token"],
        }
        permitted = {"purpose": "CASE_REVIEW", "reason": "Проверка обращения кандидата"}
        path = f"{PREFIX}/admin/jobs/applications"
        other = self.make_application(self.other_vacancy, self.other_revision)

        with TemporaryDirectory() as temp:
            root = Path(temp) / "private"
            content = b"Synthetic confidential CV"
            file = ResumeFile.objects.create(
                candidate=self.candidate,
                size_bytes=len(content),
                digest=sha256(content).hexdigest(),
            )
            write_private_file(root, file.pk, content)
            resume = self.resume_version.resume
            resume.version = 2
            resume.save(update_fields=["version"])
            snapshot = resume.revisions.create(
                version=2, summary="Закрытый текст", skills=["Проверка"], file=file
            )
            application = JobApplication.objects.create(
                vacancy=self.vacancy,
                vacancy_revision=self.revision,
                candidate=self.candidate,
                resume_version=snapshot,
            )
            url = f"{path}/{application.pk}/resume"
            query = client.post(
                f"{path}/query?region_id={self.region.pk}",
                permitted,
                format="json",
                secure=True,
                headers=headers,
            )
            self.assertEqual(query.status_code, 200, query.content)
            self.assertEqual(
                [item["id"] for item in query.json()["results"]], [str(application.pk)]
            )
            self.assertNotIn("summary", query.json()["results"][0])
            self.assertEqual(
                AdminAction.objects.get(event__action="jobs.applications.read").reason,
                permitted["reason"],
            )
            no_grant = client.post(url, permitted, format="json", secure=True, headers=headers)
            self.assertEqual(no_grant.status_code, 403, no_grant.content)
            resume_permission = Permission.objects.get_or_create(
                code=Action.JOB_APPLICATIONS_RESUME_READ
            )[0]
            self.grant.permissions.add(resume_permission)
            self.assertEqual(
                client.post(url, permitted, format="json", secure=True).json()["error"]["code"],
                "CSRF_FAILED",
            )
            invalid_purpose = client.post(
                url, {"reason": permitted["reason"]}, format="json", secure=True, headers=headers
            )
            self.assertEqual(invalid_purpose.status_code, 400, invalid_purpose.content)
            foreign = client.post(
                f"{path}/{other.pk}/resume", permitted, format="json", secure=True, headers=headers
            )
            self.assertEqual(foreign.status_code, 404, foreign.content)
            session = client.session
            state = session[ADMIN_SESSION]
            state["reauthenticated_at"] = int(time.time()) - 1000
            session[ADMIN_SESSION] = state
            session.save()
            expired = client.post(url, permitted, format="json", secure=True, headers=headers)
            self.assertEqual(expired.json()["error"]["code"], "ADMIN_REAUTH_REQUIRED")
            state["reauthenticated_at"] = int(time.time())
            session[ADMIN_SESSION] = state
            session.save()
            response = client.post(url, permitted, format="json", secure=True, headers=headers)
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(response.json()["revision"], 2)
            self.assertEqual(response.json()["summary"], "Закрытый текст")
            self.assertEqual(response["Cache-Control"], "no-store")
            self.assertNotIn("candidate_id", response.json())
            flags = {
                "HYZMAT_JOBS_CV_LOCAL_STORAGE": True,
                "HYZMAT_JOBS_CV_ROOT": root,
                "HYZMAT_PRIVATE_FILES_CLAMD_LOOPBACK_PORT": None,
            }
            file_url = url + "/file"
            with override_settings(**flags, HYZMAT_PRIVATE_FILES_CLAMD_SOCKET=root / "absent"):
                denied = client.post(
                    file_url, permitted, format="json", secure=True, headers=headers
                )
                self.assertEqual(denied.status_code, 503, denied.content)
            with override_settings(**flags, HYZMAT_PRIVATE_FILES_CLAMD_SOCKET=None):
                download = client.post(
                    file_url, permitted, format="json", secure=True, headers=headers
                )
                self.assertEqual(download.status_code, 200)
                self.assertEqual(b"".join(download.streaming_content), content)
            self.assertEqual(AccessLog.objects.filter(case_id=application.pk).count(), 2)
            self.assertFalse(
                AccessLog.objects.filter(
                    case_id=application.pk, reason__contains="Закрытый"
                ).exists()
            )
            JobApplication.objects.filter(pk=application.pk).update(
                status=JobApplicationStatus.WITHDRAWN
            )
            self.assertEqual(
                client.post(
                    url, permitted, format="json", secure=True, headers=headers
                ).status_code,
                404,
            )
            self.grant.permissions.remove(resume_permission)
            self.assertEqual(
                client.post(
                    file_url, permitted, format="json", secure=True, headers=headers
                ).status_code,
                403,
            )

    @patch("hyzmat.jobs.admin_views.require_recent_mfa")
    def test_review_requires_employer_verification_and_seals_decisions(self, _recent_mfa):
        response = self.decide("vacancies", self.vacancy.pk, "PUBLISH", 1)
        self.assertEqual(response.status_code, 403, response.content)
        self.assertEqual(response.json()["error"]["code"], "EMPLOYER_VERIFICATION_REQUIRED")
        foreign = self.decide("employers", self.other_employer.pk, "SUSPEND", 1)
        self.assertEqual(foreign.status_code, 404, foreign.content)
        verified = self.decide("employers", self.employer.pk, "VERIFY", 1)
        self.assertEqual(verified.status_code, 200, verified.content)
        key = uuid4()
        requested = self.decide("vacancies", self.vacancy.pk, "NEEDS_INFORMATION", 1, key=key)
        self.assertEqual(requested.status_code, 200, requested.content)
        self.assertEqual(requested["ETag"], '"2"')
        replay = self.decide("vacancies", self.vacancy.pk, "NEEDS_INFORMATION", 1, key=key)
        self.assertTrue(replay.json()["replayed"])
        self.assertEqual(JobModerationDecision.objects.count(), 2)
        self.vacancy.refresh_from_db()
        self.assertEqual(self.vacancy.status, VacancyStatus.PENDING_REVIEW)
        self.assertEqual(
            self.revision.moderation_case.state, VacancyModerationState.NEEDS_INFORMATION
        )
        owner_history = self.owner.get(f"{PREFIX}/jobs/vacancies/{self.vacancy.pk}/moderation")
        self.assertEqual(owner_history.json()["results"][0]["reason"], "Проверка модератором")
        self.assertEqual(self.decide("vacancies", self.vacancy.pk, "PUBLISH", 2).status_code, 409)
        resubmitted = self.post(
            self.owner, f"/jobs/vacancies/{self.vacancy.pk}/submit", {}, version=2
        )
        self.assertEqual(resubmitted.status_code, 200, resubmitted.content)
        published = self.decide("vacancies", self.vacancy.pk, "PUBLISH", 3)
        self.assertEqual(published.status_code, 200, published.content)
        self.assertEqual(
            APIClient().get(f"{PREFIX}/jobs/vacancies/{self.vacancy.pk}").status_code, 200
        )
        self.assertEqual(OutboxEvent.objects.filter(topic="vacancy.published").count(), 1)
        self.assertFalse(Order.objects.exists())
        with self.assertRaises(IntegrityError), transaction.atomic():
            JobModerationDecision.objects.all().update(reason="Переписанная история")

    @patch("hyzmat.jobs.admin_views.require_recent_mfa")
    def test_reports_survive_hiding_and_upheld_revision_cannot_resume(self, _recent_mfa):
        self.assertEqual(self.decide("employers", self.employer.pk, "VERIFY", 1).status_code, 200)
        self.assertEqual(self.decide("vacancies", self.vacancy.pk, "PUBLISH", 1).status_code, 200)
        self.make_application(self.vacancy, self.revision)
        client = self.api(self.candidate)
        report_path = f"/jobs/vacancies/{self.vacancy.pk}/reports"
        filed = self.post(client, report_path, {"category": "FRAUD", "reason": "Нужна проверка"})
        self.assertEqual(filed.status_code, 201, filed.content)
        report_id = filed.json()["object_id"]
        decided = self.decide("vacancy-reports", report_id, "UPHOLD", 1)
        self.assertEqual(decided.status_code, 200, decided.content)
        self.vacancy.refresh_from_db()
        self.assertEqual(self.vacancy.status, VacancyStatus.PAUSED)
        self.assertEqual(VacancyReport.objects.get(pk=report_id).status, VacancyReportStatus.UPHELD)
        cannot_resume = self.post(
            self.owner, f"/jobs/vacancies/{self.vacancy.pk}/resume", {}, version=3
        )
        self.assertEqual(cannot_resume.status_code, 409, cannot_resume.content)
        followup = {"category": "PAYMENT_DEMAND", "reason": "Доступ к истории отклика"}
        self.assertEqual(self.post(client, report_path, followup).status_code, 201)
        self.assertEqual(self.post(self.api(self.outsider), report_path, followup).status_code, 404)
        with self.assertRaises(IntegrityError), transaction.atomic():
            VacancyReport.objects.filter(pk=report_id).update(reason="Переписанная жалоба")

    @patch("hyzmat.jobs.admin_views.require_recent_mfa")
    def test_export_scoped_at_enqueue_prepare_and_download(self, _recent_mfa):
        application = self.make_application(self.vacancy, self.revision)
        other = self.make_application(self.other_vacancy, self.other_revision)
        path = "/admin/jobs/applications/export"
        now = timezone.now()
        payload = {
            "region_id": str(self.region.pk),
            "created_from": (now - timedelta(days=1)).isoformat(),
            "created_before": (now + timedelta(days=1)).isoformat(),
            "reason": "Проверка очереди",
        }
        foreign = self.post(self.admin, path, {**payload, "region_id": str(self.other_region.pk)})
        self.assertEqual(foreign.status_code, 403, foreign.content)
        key = uuid4()
        accepted = self.post(self.admin, path, payload, key=key)
        self.assertEqual(accepted.status_code, 202, accepted.content)
        self.assertTrue(self.post(self.admin, path, payload, key=key).json()["replayed"])
        export_id = accepted.json()["object_id"]
        download_path = f"{PREFIX}{path}/{export_id}/download"
        self.assertEqual(self.admin.get(download_path).status_code, 409)
        self.assertEqual(prepare_application_exports(), 1)
        ready = self.admin.get(f"{PREFIX}{path}/{export_id}")
        self.assertEqual(ready.json()["status"], ApplicationExportStatus.READY)
        self.assertEqual(ready.json()["row_count"], 1)
        result = self.admin.get(download_path, headers={"Accept": "text/csv"})
        self.assertEqual(result.status_code, 200, result.content)
        rows = list(csv.DictReader(StringIO(result.content.decode())))
        self.assertEqual(
            list(rows[0]), ["application_id", "vacancy_id", "status", "created_at", "updated_at"]
        )
        self.assertEqual(rows[0]["application_id"], str(application.pk))
        self.assertNotIn(str(other.pk), result.content.decode())
        self.assertNotIn("Секретное резюме", result.content.decode())
        self.assertEqual(self.api(self.outsider).get(download_path).status_code, 404)
        second = self.post(self.admin, path, payload)
        self.assertEqual(second.status_code, 202, second.content)
        self.grant.revoked_at = timezone.now()
        self.grant.save(update_fields=["revoked_at"])
        self.assertEqual(prepare_application_exports(), 1)
        self.assertEqual(
            ApplicationExport.objects.get(pk=second.json()["object_id"]).status,
            ApplicationExportStatus.DENIED,
        )
        self.assertEqual(self.admin.get(download_path).status_code, 403)
        self.assertEqual(
            AuditEvent.objects.filter(action="jobs.applications.export.download").count(), 1
        )
