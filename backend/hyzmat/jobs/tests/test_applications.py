from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Barrier
from time import monotonic, sleep
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection, connections, transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from hyzmat.geo.models import Region, RegionKind
from hyzmat.jobs.application_models import JobApplication
from hyzmat.jobs.application_models import JobApplicationStatus as Status
from hyzmat.jobs.resume_models import CandidateResume, CandidateResumeVersion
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

JOBS = "/api/v1/jobs"


class JobApplicationFixtures:
    @classmethod
    def create_fixtures(cls):
        users = get_user_model().objects
        cls.owner = users.create(phone="+99361230401")
        cls.candidate = users.create(phone="+99361230402")
        cls.outsider = users.create(phone="+99361230403")
        region = Region.objects.create(
            kind=RegionKind.VELAYAT,
            code="job-apps-region",
            name_ru="Регион",
            name_tk="Welaýat",
            source_reference="Test",
            is_launched=True,
        )
        cls.employer = EmployerProfile.objects.create(
            owner=cls.owner,
            kind=EmployerKind.ORGANIZATION,
            display_name="Test employer",
            region=region,
            status=EmployerStatus.VERIFIED,
        )
        cls.vacancy, cls.vacancy_revision = cls.open_vacancy()
        cls.resume = CandidateResume.objects.create(candidate=cls.candidate)
        cls.revision = CandidateResumeVersion.objects.create(
            resume=cls.resume, version=1, summary="Отчёты в Python", skills=["Python"]
        )

    @classmethod
    def open_vacancy(cls):
        vacancy = Vacancy.objects.create(
            employer=cls.employer,
            region=cls.employer.region,
            title="Аналитик",
            responsibilities="Вести отчётность команды",
            schedule="Будние дни",
            conditions="Удалённая работа",
            workplace_mode=WorkplaceMode.REMOTE,
            employment_type=EmploymentType.FULL_TIME,
            expires_at=timezone.now() + timedelta(days=7),
            published_at=timezone.now(),
            status=VacancyStatus.PUBLISHED,
        )
        revision = VacancyRevision.objects.create(
            vacancy=vacancy,
            revision=1,
            snapshot={"title": vacancy.title},
            created_by=cls.owner,
        )
        return vacancy, revision

    @staticmethod
    def api(actor):
        client = APIClient()
        client.force_authenticate(actor)
        return client


class JobApplicationTests(JobApplicationFixtures, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_fixtures()

    def setUp(self):
        self.candidate_api = self.api(self.candidate)
        self.employer_api = self.api(self.owner)
        self.outsider_api = self.api(self.outsider)
        self.apply_url = f"{JOBS}/vacancies/{self.vacancy.pk}/applications"

    def apply(self, *, client=None, key=None, resume_version=1, cover_letter="Мой отклик"):
        return (client or self.candidate_api).post(
            self.apply_url,
            {"resume_version": resume_version, "cover_letter": cover_letter},
            format="json",
            headers={"Idempotency-Key": str(key or uuid4())},
        )

    @staticmethod
    def command(client, url, version, data, *, key=None):
        return client.post(
            url,
            data,
            format="json",
            headers={"If-Match": f'"{version}"', "Idempotency-Key": str(key or uuid4())},
        )

    def applied_url(self, **kwargs):
        response = self.apply(**kwargs)
        self.assertEqual(response.status_code, 201, response.data)
        return f"{JOBS}/applications/{response.data['object_id']}"

    def test_replay_snapshot_and_history_survive_closure_without_an_order(self):
        key = uuid4()
        response = self.apply(key=key)
        self.assertEqual(response.status_code, 201, response.data)
        url = f"{JOBS}/applications/{response.data['object_id']}"
        self.assertEqual(response.headers["ETag"], '"1"')
        self.assertEqual(self.apply().data["error"]["code"], "ALREADY_APPLIED")
        self.assertEqual(self.apply(key=key, cover_letter="Изменено").status_code, 409)
        self.assertEqual(self.outsider_api.get(url).status_code, 404)
        self.assertEqual(self.outsider_api.get(self.apply_url).status_code, 404)

        newer = self.candidate_api.put(
            f"{JOBS}/resumes/me",
            {"summary": "Управление командой", "skills": ["SQL"]},
            format="json",
            headers={"If-Match": '"1"', "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(newer.status_code, 200, newer.data)
        Vacancy.objects.filter(pk=self.vacancy.pk).update(status=VacancyStatus.CLOSED)
        replay = self.apply(key=key)
        self.assertEqual(replay.data, {**response.data, "replayed": True})
        self.assertEqual(self.apply().data["error"]["code"], "VACANCY_CLOSED")
        detail = self.employer_api.get(url).data
        self.assertEqual(detail["resume"]["summary"], self.revision.summary)
        self.assertEqual(detail["vacancy_title"], self.vacancy.title)
        self.assertIsNotNone(detail["conversation_id"])
        self.assertEqual(self.employer_api.get(self.apply_url).data["results"], [detail])
        self.assertEqual(self.candidate_api.get(f"{JOBS}/applications/me").status_code, 200)
        self.assertEqual(JobApplication.objects.count(), 1)
        self.assertEqual(OutboxEvent.objects.filter(topic="job.application.created").count(), 1)
        self.assertFalse(Order.objects.exists())

    def test_mass_submissions_are_rate_limited_and_exact_replay_is_allowed(self):
        first_key = uuid4()
        self.applied_url(key=first_key)
        first_url = self.apply_url
        for _ in range(4):
            vacancy, _revision = self.open_vacancy()
            self.apply_url = f"{JOBS}/vacancies/{vacancy.pk}/applications"
            self.applied_url()
        vacancy, _revision = self.open_vacancy()
        self.apply_url = f"{JOBS}/vacancies/{vacancy.pk}/applications"
        limited = self.apply()
        self.assertEqual(limited.status_code, 429, limited.data)
        self.assertEqual(limited.data["error"]["code"], "RATE_LIMITED")
        self.apply_url = first_url
        replay = self.apply(key=first_key)
        self.assertEqual(replay.status_code, 201)
        self.assertTrue(replay.data["replayed"])
        self.assertEqual(JobApplication.objects.count(), 5)

    def test_transitions_are_scoped_and_withdrawal_revokes_cv(self):
        url = self.applied_url()
        status_url = f"{url}/status"
        self.assertEqual(
            self.command(self.outsider_api, status_url, 1, {"status": Status.VIEWED}).status_code,
            404,
        )
        self.assertEqual(
            self.command(self.candidate_api, status_url, 1, {"status": Status.VIEWED}).status_code,
            403,
        )
        self.assertEqual(
            self.command(self.employer_api, status_url, 1, {"status": Status.HIRED}).status_code,
            409,
        )
        self.assertEqual(self.command(self.employer_api, f"{url}/withdraw", 1, {}).status_code, 403)

        for version, status in enumerate(
            (Status.VIEWED, Status.SHORTLISTED, Status.INTERVIEW, Status.HIRED), start=1
        ):
            response = self.command(self.employer_api, status_url, version, {"status": status})
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response.headers["ETag"], f'"{version + 1}"')
        stale = self.command(self.candidate_api, f"{url}/withdraw", 1, {})
        self.assertEqual(stale.status_code, 412)
        withdrawn = self.command(self.candidate_api, f"{url}/withdraw", 5, {})
        self.assertEqual(withdrawn.status_code, 200, withdrawn.data)

        employer_detail = self.employer_api.get(url).data
        self.assertEqual(employer_detail["status"], Status.WITHDRAWN)
        self.assertIsNone(employer_detail["resume"])
        self.assertIsNone(employer_detail["cover_letter"])
        self.assertEqual(
            self.candidate_api.get(url).data["resume"]["summary"], self.revision.summary
        )
        history = self.employer_api.get(f"{url}/history").data["results"]
        self.assertEqual([event["version"] for event in history], list(range(1, 7)))
        self.assertEqual(history[0]["status"], Status.SUBMITTED)
        self.assertEqual(history[-1]["status"], Status.WITHDRAWN)

    def test_suspension_keeps_history_but_blocks_cv_and_employer_writes(self):
        url = self.applied_url()
        EmployerProfile.objects.filter(pk=self.employer.pk).update(status=EmployerStatus.SUSPENDED)
        self.assertIsNone(self.employer_api.get(url).data["resume"])
        self.assertEqual(self.employer_api.get(f"{url}/history").status_code, 200)
        response = self.command(self.employer_api, f"{url}/status", 1, {"status": Status.VIEWED})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["error"]["code"], "EMPLOYER_VERIFICATION_REQUIRED")
        self.assertEqual(
            self.command(self.candidate_api, f"{url}/withdraw", 1, {}).status_code, 200
        )

    def test_self_apply_expired_and_unpublished_vacancy(self):
        self.assertEqual(self.apply(client=self.employer_api).status_code, 403)
        self.assertEqual(self.apply(resume_version=2).status_code, 412)
        Vacancy.objects.filter(pk=self.vacancy.pk).update(expires_at=timezone.now())
        self.assertEqual(self.apply().data["error"]["code"], "VACANCY_CLOSED")
        Vacancy.objects.filter(pk=self.vacancy.pk).update(
            status=VacancyStatus.DRAFT, published_at=None
        )
        self.assertEqual(self.apply().status_code, 404)

    def test_file_download_is_scoped_to_current_application_access(self):
        content = "Закрытое резюме".encode()
        with (
            TemporaryDirectory() as folder,
            self.settings(
                ENVIRONMENT="test",
                HYZMAT_JOBS_CV_LOCAL_STORAGE=True,
                HYZMAT_JOBS_CV_ROOT=Path(folder),
            ),
        ):
            upload = self.candidate_api.post(
                f"{JOBS}/resumes/me/files",
                {"file": SimpleUploadedFile("cv.txt", content, content_type="text/plain")},
                format="multipart",
            )
            self.assertEqual(upload.status_code, 201, upload.data)
            replacement = self.candidate_api.put(
                f"{JOBS}/resumes/me",
                {"summary": "Опыт", "skills": ["SQL"], "file_id": upload.data["id"]},
                format="json",
                headers={"If-Match": '"1"', "Idempotency-Key": str(uuid4())},
            )
            self.assertEqual(replacement.status_code, 200, replacement.data)
            url = self.applied_url(resume_version=2)
            file_url = f"{url}/resume/file"
            self.assertEqual(self.outsider_api.get(file_url).status_code, 404)
            file = self.employer_api.get(file_url)
            self.assertEqual(file.status_code, 200)
            self.assertEqual(b"".join(file.streaming_content), content)
            self.assertEqual(file.headers["Cache-Control"], "no-store")
            self.assertEqual(
                self.command(self.candidate_api, f"{url}/withdraw", 1, {}).status_code, 200
            )
            self.assertEqual(self.employer_api.get(file_url).status_code, 404)

    def test_database_seals_application_snapshots_and_history(self):
        self.applied_url()
        application = JobApplication.objects.get()
        with self.assertRaises(IntegrityError), transaction.atomic():
            JobApplication.objects.filter(pk=application.pk).update(cover_letter="Изменено")
        with self.assertRaises(IntegrityError), transaction.atomic():
            application.status_events.all().delete()
        with self.assertRaises(IntegrityError), transaction.atomic():
            JobApplication.objects.create(
                candidate=self.outsider,
                vacancy=self.vacancy,
                vacancy_revision=self.vacancy_revision,
                resume_version=self.revision,
            )


class JobApplicationConcurrencyTests(JobApplicationFixtures, TransactionTestCase):
    def setUp(self):
        self.create_fixtures()
        self.apply_url = f"{JOBS}/vacancies/{self.vacancy.pk}/applications"

    def apply_on_connection(self, *, barrier=None, connected=None):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                pid = cursor.fetchone()[0]
            if connected is not None:
                connected.put(pid)
            if barrier is not None:
                barrier.wait()
            response = self.api(self.candidate).post(
                self.apply_url,
                {"resume_version": 1},
                format="json",
                headers={"Idempotency-Key": str(uuid4())},
            )
            return pid, response.status_code, response.data
        finally:
            connections.close_all()

    def test_concurrent_submissions_create_one_application(self):
        barrier = Barrier(2, timeout=5)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(self.apply_on_connection, barrier=barrier) for _ in range(2)]
            first, second = [future.result(timeout=10) for future in futures]
        self.assertNotEqual(first[0], second[0])
        self.assertEqual(sorted((first[1], second[1])), [201, 409])
        conflict = first if first[1] == 409 else second
        self.assertEqual(conflict[2]["error"]["code"], "ALREADY_APPLIED")
        self.assertEqual(JobApplication.objects.count(), 1)
        self.assertEqual(OutboxEvent.objects.filter(topic="job.application.created").count(), 1)

    def test_close_committed_while_application_waits_prevents_submission(self):
        connected = Queue()
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                vacancy = Vacancy.objects.select_for_update().get(pk=self.vacancy.pk)
                vacancy.status = VacancyStatus.CLOSED
                vacancy.save(update_fields=["status"])
                future = pool.submit(self.apply_on_connection, connected=connected)
                pid = connected.get(timeout=5)
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    self.assertNotEqual(pid, cursor.fetchone()[0])
                    deadline = monotonic() + 5
                    while True:
                        cursor.execute(
                            "SELECT EXISTS(SELECT 1 FROM pg_locks WHERE pid = %s AND NOT granted)",
                            [pid],
                        )
                        if cursor.fetchone()[0]:
                            break
                        self.assertFalse(future.done(), "Submission bypassed the vacancy lock")
                        self.assertLess(
                            monotonic(), deadline, "Submission never waited for closure"
                        )
                        sleep(0.01)
            _, status, payload = future.result(timeout=10)
        self.assertEqual(status, 409, payload)
        self.assertEqual(payload["error"]["code"], "VACANCY_CLOSED")
        self.assertFalse(JobApplication.objects.exists())
