import hashlib
import json
from datetime import timedelta

from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection, transaction
from django.utils import timezone

from hyzmat.core.errors import DomainError

from .models import RewardsCommand


@transaction.atomic
def execute(actor, action, key, payload, apply):
    lock = hashlib.blake2b(f"hyzmat.rewards:{actor.pk}:{action}".encode(), digest_size=8).digest()
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(%s)", [int.from_bytes(lock, "big", signed=True)]
        )
    digest = hashlib.sha256(
        json.dumps(payload, cls=DjangoJSONEncoder, sort_keys=True).encode()
    ).hexdigest()
    receipts = RewardsCommand.objects.filter(actor=actor, action=action)
    receipt = receipts.filter(key=key).first()
    if receipt:
        if receipt.payload_hash != digest:
            raise DomainError(
                "IDEMPOTENCY_CONFLICT", "Ключ использован с другими данными.", status_code=409
            )
        return receipt.result_id, False
    if receipts.filter(created_at__gt=timezone.now() - timedelta(minutes=1)).count() >= 30:
        raise DomainError(
            "RATE_LIMITED", "Превышен лимит операций.", status_code=429, retryable=True
        )
    result = apply()
    receipts.create(actor=actor, action=action, key=key, payload_hash=digest, result_id=result.pk)
    return result.pk, True


def conflict(message):
    return DomainError("INVALID_TRANSITION", message, status_code=409)
