from django.core.cache import cache
from django.utils import timezone

HEARTBEAT_KEY = "worker:orders:heartbeat"
HEARTBEAT_TTL_SECONDS = 30
HEARTBEAT_TIME_KEY = "worker:orders:last_success"


def record_worker_heartbeat() -> None:
    cache.set(HEARTBEAT_KEY, True, timeout=HEARTBEAT_TTL_SECONDS)
    cache.set(HEARTBEAT_TIME_KEY, timezone.now(), timeout=86400)


def worker_heartbeat_is_fresh() -> bool:
    return cache.get(HEARTBEAT_KEY) is True


def observed_worker_heartbeat(now):
    last = cache.get(HEARTBEAT_TIME_KEY)
    if last is None:
        return "unknown", None
    age = (now - last).total_seconds()
    return ("ready" if 0 <= age < HEARTBEAT_TTL_SECONDS else "degraded"), last
