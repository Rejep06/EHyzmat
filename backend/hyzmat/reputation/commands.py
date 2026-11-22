import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection, transaction
from django.utils import timezone

from hyzmat.core.errors import DomainError

from .models import ReputationCommand


@dataclass(frozen=True)
class Receipt:
    object_id: UUID
    version: int
    replayed: bool = False


@transaction.atomic
def execute(actor, operation, key, payload, apply):
    if not actor.is_authenticated or not actor.is_active:
        raise DomainError("AUTH_REQUIRED", "Требуется вход в аккаунт.", status_code=401)
    if not isinstance(key, UUID):
        raise DomainError("BAD_REQUEST", "Требуется UUID в Idempotency-Key.")
    scope = f"hyzmat.reputation:{actor.pk}:{operation}".encode()
    lock = int.from_bytes(hashlib.blake2b(scope, digest_size=8).digest(), "big", signed=True)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [lock])

    encoded = json.dumps(payload, cls=DjangoJSONEncoder, sort_keys=True).encode()
    payload_hash = hashlib.sha256(encoded).hexdigest()
    entries = ReputationCommand.objects.filter(actor=actor, operation=operation)
    previous = entries.filter(key=key).first()
    if previous is not None:
        if previous.payload_hash != payload_hash:
            raise DomainError(
                "IDEMPOTENCY_CONFLICT",
                "Ключ уже использован с другими параметрами.",
                status_code=409,
            )
        return Receipt(previous.object_id, previous.version, replayed=True)

    if entries.filter(created_at__gt=timezone.now() - timedelta(minutes=1)).count() >= 30:
        raise DomainError(
            "RATE_LIMITED", "Слишком много запросов.", status_code=429, retryable=True
        )
    result = apply()
    entries.create(
        actor=actor,
        operation=operation,
        key=key,
        payload_hash=payload_hash,
        object_id=result.pk,
        version=result.version,
    )
    return Receipt(result.pk, result.version)


def expect_version(current, expected):
    if current != expected:
        raise DomainError(
            "STALE_VERSION",
            "Версия объекта изменилась.",
            status_code=412,
            fields={"version": current},
        )
