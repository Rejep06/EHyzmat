from contextlib import suppress
from hashlib import sha256
from time import time
from unicodedata import category
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import transaction
from django.db.models import F
from redis.exceptions import RedisError
from rest_framework.exceptions import NotFound

from hyzmat.access_control.authorization import restricted_actions
from hyzmat.core.errors import DomainError
from hyzmat.integrations.private_files import (
    open_private_file,
    remove_private_file,
    scan_if_configured,
    write_private_file,
)

from .commands import execute_job_command
from .resume_models import (
    MAX_RESUME_FILE_BYTES,
    RESUME_FILE_TYPE,
    CandidateResume,
    CandidateResumeVersion,
    ResumeFile,
)

RESUME_READ = "jobs.resume.read"
RESUME_WRITE = "jobs.resume.write"


def require_resume_access(candidate, *actions):
    if not candidate or not candidate.is_authenticated or not candidate.is_active:
        raise DomainError("AUTH_REQUIRED", "Требуется вход в аккаунт.", status_code=401)
    if restricted_actions(candidate, actions):
        raise DomainError("FORBIDDEN_SCOPE", "Операция с резюме недоступна.", status_code=403)


def _stale_resume(version):
    return DomainError(
        "STALE_VERSION",
        "Версия резюме изменилась или отсутствует If-Match.",
        status_code=412,
        fields={"version": version},
    )


def current_resume_version(candidate, *, expected_version=None):
    require_resume_access(candidate, RESUME_READ)
    revision = (
        CandidateResumeVersion.objects.select_related("file")
        .filter(resume__candidate_id=candidate.pk, version=F("resume__version"))
        .first()
    )
    if revision is None:
        raise NotFound()
    if expected_version is not None and revision.version != expected_version:
        raise _stale_resume(revision.version)
    return revision


def owned_resume_file(candidate, file_id):
    file = ResumeFile.objects.filter(candidate_id=candidate.pk, pk=file_id).first()
    if file is None:
        raise NotFound()
    return file


def _lock_candidate(candidate, *actions):
    locked = get_user_model().objects.select_for_update(no_key=True).get(pk=candidate.pk)
    require_resume_access(locked, *actions)


def replace_resume(candidate, *, expected_version, key, summary, skills, experience, file_id):
    require_resume_access(candidate, RESUME_WRITE, RESUME_READ)
    values = {
        "summary": summary,
        "skills": skills,
        "experience": experience,
        "file_id": file_id,
    }

    def operation():
        _lock_candidate(candidate, RESUME_WRITE, RESUME_READ)
        resume = CandidateResume.objects.filter(candidate_id=candidate.pk).first()
        current = resume.version if resume is not None else 0
        if current != expected_version:
            raise _stale_resume(current)
        if file_id is not None:
            owned_resume_file(candidate, file_id)
        if resume is None:
            resume = CandidateResume.objects.create(candidate=candidate)
        else:
            previous = resume.revisions.get(version=current)
            if all(getattr(previous, field) == value for field, value in values.items()):
                return previous
            resume.version += 1
            resume.save(update_fields=("version", "updated_at"))
        return resume.revisions.create(version=resume.version, **values)

    result = execute_job_command(
        actor=candidate,
        command="resume.replace",
        key=key,
        payload={"expected_version": expected_version, **values},
        operation=operation,
        rate_limit=(12, "resume.replace"),
    )
    return CandidateResumeVersion.objects.select_related("file").get(
        pk=result.object_id, resume__candidate_id=candidate.pk
    )


def _provider_unavailable():
    return DomainError(
        "PROVIDER_UNAVAILABLE",
        "Защищённое хранилище резюме недоступно.",
        status_code=503,
        retryable=True,
    )


def _file_root():
    from hyzmat.integrations.private_files import production_file_root

    root = production_file_root("cv")
    if root is not None:
        return root
    if (
        settings.ENVIRONMENT not in {"development", "test"}
        or not settings.HYZMAT_JOBS_CV_LOCAL_STORAGE
        or settings.HYZMAT_JOBS_CV_ROOT is None
    ):
        raise _provider_unavailable()
    return settings.HYZMAT_JOBS_CV_ROOT


def throttle_resume_upload(candidate):
    require_resume_access(candidate, RESUME_WRITE)
    key = f"job-resume-upload:{candidate.pk}:{int(time()) // 60}"
    try:
        count = 1 if cache.add(key, 1, timeout=120) else cache.incr(key)
    except (OSError, RedisError, ValueError) as exc:
        raise _provider_unavailable() from exc
    if count > 8:
        raise DomainError(
            "RATE_LIMITED", "Превышен лимит загрузок резюме.", status_code=429, retryable=True
        )


def _read_upload(upload):
    if upload.content_type != RESUME_FILE_TYPE:
        raise DomainError(
            "UNSUPPORTED_MEDIA_TYPE", "Загрузите файл text/plain в UTF-8.", status_code=415
        )
    if upload.size > MAX_RESUME_FILE_BYTES:
        raise _too_large()
    data = upload.read(MAX_RESUME_FILE_BYTES + 1)
    if len(data) > MAX_RESUME_FILE_BYTES:
        raise _too_large()
    try:
        content = data.decode("utf-8")
        if not content.lstrip("\ufeff").strip() or any(
            category(char) == "Cc" and char not in "\t\n\r" for char in content
        ):
            raise ValueError()
    except ValueError as exc:
        raise DomainError("BAD_REQUEST", "Файл должен содержать читаемый текст UTF-8.") from exc
    return data


def _too_large():
    return DomainError("PAYLOAD_TOO_LARGE", "Размер файла превышает 512 КиБ.", status_code=413)


def upload_resume_file(candidate, upload):
    file_id = uuid4()
    root = _file_root()
    data = _read_upload(upload)
    scan_if_configured(data)
    digest = sha256(data).hexdigest()
    created = retained = False
    try:
        with transaction.atomic():
            _lock_candidate(candidate, RESUME_WRITE)
            previous = ResumeFile.objects.filter(candidate_id=candidate.pk, digest=digest).first()
            if previous is not None:
                open_resume_file(previous).close()
                return previous
            write_private_file(root, file_id, data)
            created = True
            file = ResumeFile.objects.create(
                id=file_id, candidate=candidate, size_bytes=len(data), digest=digest
            )
        retained = True
        return file
    except OSError as exc:
        raise _provider_unavailable() from exc
    finally:
        if created and not retained:
            with suppress(OSError):
                remove_private_file(root, file_id)


def open_resume_file(file, *, rescan=False):
    if file is None:
        raise NotFound()
    try:
        stream = open_private_file(
            _file_root(),
            file.pk,
            expected_size=file.size_bytes,
            expected_digest=file.digest,
            maximum=MAX_RESUME_FILE_BYTES,
        )
    except OSError as exc:
        raise _provider_unavailable() from exc
    if rescan:
        try:
            scan_if_configured(stream.getvalue())
        except Exception:
            stream.close()
            raise
    return stream
