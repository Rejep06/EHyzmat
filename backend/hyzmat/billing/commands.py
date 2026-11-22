from hashlib import blake2b, sha256
from json import dumps

from django.db import connection, transaction

from hyzmat.audit.services import record_admin_action
from hyzmat.core.errors import DomainError

from .models import BillingCommand


def expect_version(current, expected):
    if current != expected:
        raise DomainError(
            "STALE_VERSION",
            "Версия объекта изменилась.",
            status_code=412,
            fields={"version": current},
        )


@transaction.atomic
def execute(request, operation, key, data, apply):
    actor = request.user
    scope = f"hyzmat.billing:{actor.pk}:{operation}".encode()
    lock = int.from_bytes(blake2b(scope, digest_size=8).digest(), "big", signed=True)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [lock])
    digest = sha256(dumps(data, default=str, sort_keys=True).encode()).hexdigest()
    previous = BillingCommand.objects.filter(actor=actor, operation=operation, key=key).first()
    if previous is not None:
        if previous.payload_hash != digest:
            raise DomainError(
                "IDEMPOTENCY_CONFLICT", "Ключ использован для другой команды.", status_code=409
            )
        return previous.object_id, previous.version, True
    obj = apply()
    BillingCommand.objects.create(
        actor=actor,
        operation=operation,
        key=key,
        payload_hash=digest,
        object_id=obj.pk,
        version=obj.version,
    )
    record_admin_action(request, operation, type(obj).__name__, obj.pk, data["reason"])
    return obj.pk, obj.version, False
