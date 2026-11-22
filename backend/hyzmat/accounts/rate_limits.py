from datetime import timedelta
from functools import lru_cache
from uuid import UUID

from django.conf import settings
from django.db import connection
from redis import Redis
from redis.exceptions import RedisError

from hyzmat.core.errors import DomainError

from .models import OtpChallenge
from .security import digest

REQUEST_WINDOW = timedelta(hours=1)
PHONE_REQUEST_LIMIT = 5
DEVICE_REQUEST_LIMIT = 10
IP_REQUEST_LIMIT = 30
VERIFY_WINDOW_SECONDS = 60
DEVICE_VERIFY_LIMIT = 20
IP_VERIFY_LIMIT = 40
INCREMENT_WITH_TTL = """
    local count = redis.call('INCR', KEYS[1])
    if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
    return count
"""


@lru_cache(maxsize=4)
def _counter_store(location: str) -> Redis:
    return Redis.from_url(location, socket_connect_timeout=1, socket_timeout=1)


def rate_limited() -> DomainError:
    return DomainError("RATE_LIMITED", "Слишком много запросов.", status_code=429, retryable=True)


def ip_fingerprint(ip: str) -> str:
    # Forwarded addresses are trusted only after explicit proxy configuration.
    return digest("ip", ip)


def lock_otp_dimensions(*dimensions: tuple[str, str]) -> None:
    keys = {
        int.from_bytes(bytes.fromhex(digest("otp-lock", f"{key}:{value}")[:16]), signed=True)
        for key, value in dimensions
    }
    with connection.cursor() as cursor:
        for key in sorted(keys):
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [key])


def check_issue_rate(phones: tuple[str, ...], installation_id: UUID, ip: str, now) -> None:
    recent = OtpChallenge.objects.filter(created_at__gt=now - REQUEST_WINDOW)
    if (
        any(recent.filter(phone=phone).count() >= PHONE_REQUEST_LIMIT for phone in phones)
        or recent.filter(installation_id=installation_id).count() + len(phones)
        > DEVICE_REQUEST_LIMIT
        or recent.filter(ip_digest=ip).count() + len(phones) > IP_REQUEST_LIMIT
    ):
        raise rate_limited()


def check_verification_rate(installation_id: UUID, ip: str) -> None:
    config = settings.CACHES["default"]
    prefix = config.get("KEY_PREFIX", "hyzmat")
    store = _counter_store(config["LOCATION"])
    for kind, value, maximum in (
        ("ip", ip, IP_VERIFY_LIMIT),
        ("installation", str(installation_id), DEVICE_VERIFY_LIMIT),
    ):
        key = f"{prefix}:auth:verify:{kind}:{digest('rate', value)}"
        try:
            count = store.eval(INCREMENT_WITH_TTL, 1, key, VERIFY_WINDOW_SECONDS)
        except (RedisError, OSError):
            raise DomainError(
                "SERVICE_UNAVAILABLE",
                "Проверка кода временно недоступна.",
                status_code=503,
                retryable=True,
            ) from None
        if count > maximum:
            raise rate_limited()
