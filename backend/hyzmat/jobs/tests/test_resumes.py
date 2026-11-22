from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework.test import APIClient

from hyzmat.jobs.resume_models import MAX_RESUME_FILE_BYTES, CandidateResumeVersion, ResumeFile

RESUME_URL = "/api/v1/jobs/resumes/me"
FILE_URL = f"{RESUME_URL}/files"


class ResumeTests(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.candidate = users.create(phone="+99361220301")
        self.outsider = users.create(phone="+99361220302")
        self.owner_client = APIClient()
        self.owner_client.force_authenticate(self.candidate)
        self.outside_client = APIClient()
        self.outside_client.force_authenticate(self.outsider)
        self.directory = self.enterContext(TemporaryDirectory())
        self.enterContext(
            self.settings(
                ENVIRONMENT="test",
                HYZMAT_JOBS_CV_LOCAL_STORAGE=True,
                HYZMAT_JOBS_CV_ROOT=Path(self.directory),
            )
        )

    def replace(self, *, version=0, key=None, client=None, **fields):
        payload = {"summary": "Кандидат", "skills": ["Python"], **fields}
        return (client or self.owner_client).put(
            RESUME_URL,
            payload,
            format="json",
            headers={"If-Match": f'"{version}"', "Idempotency-Key": str(key or uuid4())},
        )

    def upload(self, data, *, content_type="text/plain"):
        file = SimpleUploadedFile("private-candidate-name.txt", data, content_type=content_type)
        return self.owner_client.post(FILE_URL, {"file": file}, format="multipart")

    def test_version_replay_preserves_original_snapshot(self):
        self.assertEqual(APIClient().get(RESUME_URL).status_code, 401)
        self.assertEqual(self.owner_client.get(RESUME_URL).status_code, 404)
        missing_version = self.owner_client.put(
            RESUME_URL, {"summary": "Кандидат", "skills": []}, format="json"
        )
        self.assertEqual(missing_version.status_code, 428)
        key = uuid4()
        first = self.replace(key=key, experience="Разработка отчётов")
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(first.headers["ETag"], '"1"')
        stale = self.replace()
        self.assertEqual(stale.status_code, 412)
        self.assertEqual(stale.data["error"]["fields"]["version"], 1)

        updated = self.replace(version=1, summary="Аналитик", skills=["SQL"])
        self.assertEqual(updated.headers["ETag"], '"2"')
        self.assertEqual(self.owner_client.get(RESUME_URL).data, updated.data)
        replay = self.replace(key=key, experience="Разработка отчётов")
        self.assertEqual(replay.data, first.data)
        self.assertEqual(replay.headers["ETag"], '"1"')
        self.assertEqual(self.replace(key=key, summary="Другой текст").status_code, 409)
        self.assertEqual(self.outside_client.get(RESUME_URL).status_code, 404)

        old = CandidateResumeVersion.objects.get(resume__candidate=self.candidate, version=1)
        self.assertEqual(old.experience, "Разработка отчётов")
        self.assertEqual(old.skills, ["Python"])
        with self.assertRaises(IntegrityError), transaction.atomic():
            CandidateResumeVersion.objects.filter(pk=old.pk).update(summary="Новый текст")

    def test_private_upload_deduplicates_and_checks_owner_and_integrity(self):
        body = "Навыки\nPython и SQL".encode()
        response = self.upload(body)
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(self.upload(body).data, response.data)
        self.assertNotIn("digest", response.data)
        file_id = response.data["id"]
        self.assertEqual(ResumeFile.objects.get(pk=UUID(file_id)).size_bytes, len(body))
        path = Path(self.directory) / file_id
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

        forbidden = self.replace(client=self.outside_client, file_id=file_id)
        self.assertEqual(forbidden.status_code, 404)
        attached = self.replace(file_id=file_id)
        self.assertEqual(attached.status_code, 200, attached.data)
        self.assertEqual(attached.data["file"], response.data)
        self.assertEqual(self.outside_client.get(f"{FILE_URL}/{file_id}").status_code, 404)
        downloaded = self.owner_client.get(
            f"{FILE_URL}/{file_id}", headers={"Accept": "text/plain"}
        )
        self.assertEqual(downloaded.status_code, 200)
        self.assertEqual(downloaded.headers["Cache-Control"], "no-store")
        self.assertEqual(downloaded.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(
            downloaded.headers["Content-Disposition"], 'attachment; filename="resume.txt"'
        )
        self.assertEqual(b"".join(downloaded.streaming_content), body)

        path.write_bytes(b"a" * len(body))
        unavailable = self.owner_client.get(f"{FILE_URL}/{file_id}")
        self.assertEqual(unavailable.status_code, 503)
        self.assertEqual(unavailable.data["error"]["code"], "PROVIDER_UNAVAILABLE")
        self.assertEqual(self.upload(body).status_code, 503)

    def test_invalid_and_unavailable_uploads_do_not_create_files(self):
        self.assertEqual(self.replace(skills=["SQL", "sql"]).status_code, 400)
        self.assertEqual(self.replace(private_flag=True).status_code, 400)
        self.assertEqual(self.upload(b"invalid\x00").status_code, 400)
        self.assertEqual(self.upload(b"invalid\xff").status_code, 400)
        self.assertEqual(self.upload(b"a", content_type="application/pdf").status_code, 415)
        self.assertEqual(self.upload(b"a" * (MAX_RESUME_FILE_BYTES + 1)).status_code, 413)
        with self.settings(HYZMAT_JOBS_CV_LOCAL_STORAGE=False):
            self.assertEqual(self.upload(b"Resume").status_code, 503)
        self.assertFalse(ResumeFile.objects.exists())
        self.assertEqual(list(Path(self.directory).iterdir()), [])

    def test_configured_scanner_failure_does_not_publish_cv(self):
        with self.settings(HYZMAT_PRIVATE_FILES_CLAMD_SOCKET=Path("/missing-private-files.sock")):
            response = self.upload(b"Safe text")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "PROVIDER_UNAVAILABLE")
        self.assertFalse(ResumeFile.objects.exists())
        self.assertEqual(list(Path(self.directory).iterdir()), [])
