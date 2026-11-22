import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection, transaction
from django.utils import timezone

from hyzmat.core.errors import DomainError

from .command_models import JobCommandRecord


@dataclass(frozen=True)
class JobCommandResult:
    object_id: UUID
    version: int
    replayed: bool = False


def require_version(obj, expected_version):
    if expected_version != obj.version:
        raise DomainError(
            "STALE_VERSION",
            "Версия объекта изменилась.",
            status_code=412,
            fields={"version": obj.version},
        )


def _lock(*parts):
    encoded = json.dumps(parts, cls=DjangoJSONEncoder, separators=(",", ":")).encode()
    lock_id = int.from_bytes(hashlib.blake2b(encoded, digest_size=8).digest(), "big", signed=True)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [lock_id])


@transaction.atomic
def execute_job_command(*, actor, command, key, payload, operation, rate_limit=None):
    if not actor or not actor.is_authenticated or not actor.is_active:
        raise DomainError("AUTH_REQUIRED", "Требуется вход в аккаунт.", status_code=401)
    try:
        key = UUID(str(key))
    except ValueError:
        raise DomainError("BAD_REQUEST", "Требуется UUID в Idempotency-Key.") from None
    encoded = json.dumps(
        payload, cls=DjangoJSONEncoder, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()
    digest = hashlib.sha256(encoded).hexdigest()
    _lock("jobs.command", actor.pk, command, key)
    previous = JobCommandRecord.objects.filter(actor=actor, command=command, key=key).first()
    if previous is not None:
        if previous.payload_digest != digest:
            raise DomainError(
                "IDEMPOTENCY_CONFLICT",
                "Ключ уже использован с другими параметрами.",
                status_code=409,
            )
        return JobCommandResult(previous.object_id, previous.object_version, replayed=True)

    group = ""
    if rate_limit is not None:
        maximum, group = rate_limit
        _lock("jobs.rate", actor.pk, group)
        cutoff = timezone.now() - timedelta(minutes=1)
        if (
            JobCommandRecord.objects.filter(
                actor=actor, rate_group=group, created_at__gt=cutoff
            ).count()
            >= maximum
        ):
            raise DomainError(
                "RATE_LIMITED", "Слишком много запросов.", status_code=429, retryable=True
            )

    result = operation()
    JobCommandRecord.objects.create(
        actor=actor,
        command=command,
        key=key,
        payload_digest=digest,
        object_id=result.pk,
        object_version=result.version,
        rate_group=group,
    )
    return JobCommandResult(result.pk, result.version)
