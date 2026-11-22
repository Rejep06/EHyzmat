import json
import logging
import os
import stat
from datetime import timedelta
from typing import Protocol
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from django.conf import settings
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone

from hyzmat.accounts.models import AuthSession, Device
from hyzmat.accounts.sessions import session_is_active
from hyzmat.integrations.sms import SmsUnavailable, sms_gateway

from .inbox import deliveries_for
from .models import (
    EventDelivery,
    EventTopic,
    PushDelivery,
    PushPreference,
    PushSmsFallback,
    PushState,
)

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
EXPIRATION = timedelta(minutes=15)
PUSH_TOPICS = {
    EventTopic.APPOINTMENT_BOOKED,
    EventTopic.APPOINTMENT_RESCHEDULED,
    EventTopic.APPOINTMENT_CANCELLED,
    EventTopic.APPOINTMENT_REMINDER,
    EventTopic.JOB_APPLICATION_CREATED,
    EventTopic.JOB_APPLICATION_UPDATED,
    EventTopic.MESSAGE_CREATED,
    EventTopic.JOB_MESSAGE_CREATED,
    EventTopic.CALL_UPDATED,
    EventTopic.COMPLAINT_UPDATED,
    EventTopic.RESTRICTION_UPDATED,
    EventTopic.REMEDIAL_UPDATED,
    EventTopic.ENTITLEMENTS_CHANGED,
    EventTopic.COVERAGE_UPDATED,
}


class PushProvider(Protocol):
    def send(self, *, delivery_id: UUID, device_id: UUID, body: str) -> None: ...


class LocalFilePush:
    def send(self, *, delivery_id: UUID, device_id: UUID, body: str) -> None:
        directory = settings.HYZMAT_PUSH_DIRECTORY
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory_fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(directory_fd)
            if info.st_uid != os.getuid() or info.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
                raise OSError("Development push directory is not private.")
            temporary = f".pending-{uuid4()}"
            fd = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                mode=0o600,
                dir_fd=directory_fd,
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as output:
                    json.dump(
                        {
                            "transport": "TEST_FILE",
                            "device_id": str(device_id),
                            "notification": {"body": body},
                        },
                        output,
                        ensure_ascii=False,
                    )
                os.replace(
                    temporary,
                    f"{delivery_id}.json",
                    src_dir_fd=directory_fd,
                    dst_dir_fd=directory_fd,
                )
            except OSError:
                os.unlink(temporary, dir_fd=directory_fd)
                raise
        finally:
            os.close(directory_fd)


def push_provider() -> PushProvider | None:
    if (
        settings.ENVIRONMENT in {"development", "test"}
        and settings.HYZMAT_PUSH_BACKEND == "file"
        and settings.HYZMAT_PUSH_DIRECTORY is not None
    ):
        return LocalFilePush()
    return None


@transaction.atomic
def set_preference(device_id, enabled: bool, sms_fallback_enabled: bool = False) -> None:
    Device.objects.select_for_update().get(pk=device_id)
    PushPreference.objects.update_or_create(
        device_id=device_id,
        defaults={"enabled": enabled, "sms_fallback_enabled": sms_fallback_enabled},
    )


def enqueue_push_deliveries(event_ids) -> None:
    if push_provider() is None:
        return
    deliveries = EventDelivery.objects.filter(event_id__in=event_ids, event__topic__in=PUSH_TOPICS)
    by_user = {}
    for delivery_id, user_id in deliveries.values_list("pk", "recipient_id"):
        by_user.setdefault(user_id, []).append(delivery_id)
    subscriptions = PushPreference.objects.filter(
        enabled=True, device__user_id__in=by_user, device__revoked_at__isnull=True
    ).values_list("device_id", "device__user_id")
    PushDelivery.objects.bulk_create(
        [
            PushDelivery(delivery_id=delivery_id, device_id=device_id)
            for device_id, user_id in subscriptions
            for delivery_id in by_user[user_id]
        ],
        ignore_conflicts=True,
    )


def _eligible(job, now) -> bool:
    from hyzmat.calls.services import call_push_eligible

    event = job.delivery.event
    if event.occurred_at <= now - EXPIRATION or job.device.user_id != job.delivery.recipient_id:
        return False
    if not PushPreference.objects.filter(device_id=job.device_id, enabled=True).exists():
        return False
    session = (
        AuthSession.objects.select_related("device__user", "refresh_family")
        .filter(device_id=job.device_id, revoked_at__isnull=True)
        .first()
    )
    if session is None or session.refresh_family.revoked_at or not session_is_active(session, now):
        return False
    if event.topic == EventTopic.CALL_UPDATED and not call_push_eligible(job.delivery):
        return False
    return deliveries_for(session.device.user).filter(pk=job.delivery_id).exists()


def _body(user):
    if user.locale == "tk":
        return "Täze bildiriş. Programmany açyň."
    return "Новое уведомление. Откройте приложение."


@transaction.atomic
def _send_next(provider: PushProvider | None) -> bool:
    now = timezone.now()
    job = (
        PushDelivery.objects.select_for_update(skip_locked=True, of=("self",))
        .select_related("delivery__event", "device__user")
        .filter(state=PushState.PENDING, next_attempt_at__lte=now)
        .order_by("next_attempt_at", "pk")
        .first()
    )
    if job is None:
        return False
    if provider is None or not _eligible(job, now):
        job.state = PushState.SKIPPED
    else:
        job.attempts += 1
        try:
            provider.send(delivery_id=job.pk, device_id=job.device_id, body=_body(job.device.user))
        except OSError:
            logger.warning('{"event":"notifications.push.transport_failed"}')
            if job.attempts >= MAX_ATTEMPTS:
                job.state = PushState.FAILED
            else:
                job.next_attempt_at = now + timedelta(seconds=15 * 2 ** (job.attempts - 1))
        else:
            job.state = PushState.SENT
    job.save(update_fields=("attempts", "state", "next_attempt_at"))
    return True


def dispatch_push(*, limit: int = 50) -> int:
    provider = push_provider()
    count = 0
    while count < limit and _send_next(provider):
        count += 1
    return count


def sms_fallback_available() -> bool:
    return (
        settings.HYZMAT_PUSH_SMS_FALLBACK
        and push_provider() is not None
        and settings.HYZMAT_SMS_BACKEND == "file"
        and settings.HYZMAT_SMS_DIRECTORY is not None
    )


@transaction.atomic
def _fallback_next() -> bool:
    now = timezone.now()
    pushes = PushDelivery.objects.filter(delivery_id=OuterRef("pk"))
    delivery = (
        EventDelivery.objects.select_for_update(skip_locked=True, of=("self",))
        .select_related("recipient")
        .filter(
            event__topic=EventTopic.APPOINTMENT_REMINDER,
            event__occurred_at__gt=now - EXPIRATION,
            pushsmsfallback__isnull=True,
        )
        .filter(Exists(pushes.filter(state=PushState.FAILED)))
        .exclude(Exists(pushes.filter(state__in=(PushState.PENDING, PushState.SENT))))
        .order_by("pk")
        .first()
    )
    if delivery is None:
        return False
    if PushSmsFallback.objects.filter(delivery=delivery).exists():
        return True
    opted_in = PushDelivery.objects.select_related("delivery__event", "device").filter(
        delivery=delivery, state=PushState.FAILED, device__pushpreference__sms_fallback_enabled=True
    )
    sent = False
    if any(_eligible(job, now) for job in opted_in):
        try:
            sms_gateway().send(
                reference=uuid5(
                    NAMESPACE_URL, f"hyzmat.sms:{delivery.event_id}:{delivery.recipient_id}"
                ),
                phone=delivery.recipient.phone,
                message=_body(delivery.recipient),
            )
        except SmsUnavailable:
            logger.warning('{"event":"notifications.push.sms_fallback_failed"}')
        else:
            sent = True
    PushSmsFallback.objects.create(delivery=delivery, sent=sent)
    return True


def dispatch_sms_fallback(*, limit: int = 50) -> int:
    if not sms_fallback_available():
        return 0
    count = 0
    while count < limit and _fallback_next():
        count += 1
    return count
