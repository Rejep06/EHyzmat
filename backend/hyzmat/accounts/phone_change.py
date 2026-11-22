import json
import logging
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from hyzmat.access_control.models import AdminCredential
from hyzmat.core.errors import DomainError
from hyzmat.integrations.sms import SmsUnavailable, sms_gateway

from .models import AuthSession, OtpChallenge, PhoneChangeRequest, User
from .otp import (
    IssuedChallenge,
    available_sms_gateway,
    check_cooldown,
    create_challenge,
    delivery_is_unavailable,
    describe_challenge,
    dispatch_challenge,
    idempotency_conflict,
    otp_error,
    provider_error,
    try_challenge,
)
from .rate_limits import check_issue_rate, check_verification_rate, lock_otp_dimensions
from .security import digest
from .sessions import authentication_error, revoke_sessions, session_is_active

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class IssuedPhoneChange:
    change_id: UUID
    current: IssuedChallenge
    new: IssuedChallenge


def _describe_change(change: PhoneChangeRequest, challenges) -> IssuedPhoneChange:
    by_purpose = {challenge.purpose: challenge for challenge in challenges}
    return IssuedPhoneChange(
        change.pk,
        describe_challenge(by_purpose[OtpChallenge.Purpose.CHANGE_CURRENT]),
        describe_challenge(by_purpose[OtpChallenge.Purpose.CHANGE_NEW]),
    )


def _require_mobile_phone_change(user: User) -> None:
    if AdminCredential.objects.filter(user=user).exists():
        raise DomainError(
            "FORBIDDEN_SCOPE",
            "Изменение телефона административного аккаунта требует отдельного процесса.",
            status_code=403,
        )


def request_phone_change(
    *, session: AuthSession, new_phone: str, ip: str, idempotency_key: str
) -> IssuedPhoneChange:
    device = session.device
    _require_mobile_phone_change(device.user)
    gateway = available_sms_gateway()
    current_phone = device.user.phone
    if new_phone == current_phone:
        raise DomainError("INVALID_INPUT", "Укажите другой номер телефона.")

    phones = (current_phone, new_phone)
    key = digest("idempotency", idempotency_key)
    with transaction.atomic():
        lock_otp_dimensions(
            ("phone", current_phone),
            ("phone", new_phone),
            ("installation", str(device.installation_id)),
            ("ip", ip),
        )
        existing = PhoneChangeRequest.objects.filter(
            session=session, idempotency_digest=key
        ).first()
        if existing:
            challenges = list(existing.challenges.all())
            new_challenge = next(
                challenge
                for challenge in challenges
                if challenge.purpose == OtpChallenge.Purpose.CHANGE_NEW
            )
            if new_challenge.phone != new_phone:
                raise idempotency_conflict()
            if any(delivery_is_unavailable(challenge) for challenge in challenges):
                raise provider_error()
            return _describe_change(existing, challenges)

        current_session = (
            AuthSession.objects.select_for_update(of=("self",))
            .select_related("device__user")
            .get(pk=session.pk)
        )
        now = timezone.now()
        if current_session.access_digest != session.access_digest or not session_is_active(
            current_session, now
        ):
            raise authentication_error()
        check_issue_rate(phones, device.installation_id, ip, now)
        check_cooldown(phones, now)
        change = PhoneChangeRequest.objects.create(
            session=session,
            idempotency_digest=key,
            created_at=now,
            expires_at=now + timedelta(seconds=settings.HYZMAT_OTP_TTL_SECONDS),
        )
        messages = [
            create_challenge(
                phone=phone,
                installation_id=device.installation_id,
                ip=ip,
                now=now,
                purpose=purpose,
                phone_change=change,
            )
            for phone, purpose in zip(
                phones,
                (OtpChallenge.Purpose.CHANGE_CURRENT, OtpChallenge.Purpose.CHANGE_NEW),
                strict=True,
            )
        ]
    for challenge, code in messages:
        dispatch_challenge(gateway, challenge, code)
    return _describe_change(change, [challenge for challenge, _code in messages])


def send_phone_change_notice(change: PhoneChangeRequest) -> bool:
    if change.completed_at is None or change.notice_sent_at is not None:
        return False
    old_phone = change.challenges.get(purpose=OtpChallenge.Purpose.CHANGE_CURRENT).phone
    try:
        sms_gateway().send(
            reference=change.pk,
            phone=old_phone,
            message="Hyzmat: номер телефона аккаунта изменён.",
        )
    except SmsUnavailable:
        logger.warning(
            json.dumps({"event": "auth.phone_change_notice_pending", "id": str(change.pk)})
        )
        return False
    PhoneChangeRequest.objects.filter(pk=change.pk, notice_sent_at__isnull=True).update(
        notice_sent_at=timezone.now()
    )
    return True


def verify_phone_change(
    *, session: AuthSession, change_id: UUID, ip: str, current_code: str, new_code: str
) -> None:
    device = session.device
    check_verification_rate(device.installation_id, ip)
    phones = list(
        OtpChallenge.objects.filter(
            phone_change_id=change_id, phone_change__session=session
        ).values_list("phone", flat=True)
    )
    if len(phones) != 2:
        raise otp_error()

    result = None
    conflict = False
    with transaction.atomic():
        lock_otp_dimensions(*[("phone", phone) for phone in phones])
        now = timezone.now()
        change = (
            PhoneChangeRequest.objects.select_for_update()
            .filter(pk=change_id, session=session, completed_at__isnull=True, expires_at__gt=now)
            .first()
        )
        if change:
            challenges = {
                challenge.purpose: challenge
                for challenge in change.challenges.select_for_update().order_by("pk")
            }
            current = challenges[OtpChallenge.Purpose.CHANGE_CURRENT]
            new = challenges[OtpChallenge.Purpose.CHANGE_NEW]
            current_valid = try_challenge(current, current_code, device.installation_id, now)
            new_valid = try_challenge(new, new_code, device.installation_id, now)
            if current_valid and new_valid:
                user = User.objects.select_for_update().get(pk=device.user_id)
                _require_mobile_phone_change(user)
                # Use the live session after locking User to retain the sign-in lock order.
                current_session = (
                    AuthSession.objects.select_for_update(of=("self",))
                    .select_related("device__user")
                    .get(pk=session.pk)
                )
                if (
                    user.phone == current.phone
                    and current_session.access_digest == session.access_digest
                    and session_is_active(current_session, now)
                ):
                    try:
                        with transaction.atomic():
                            user.phone = new.phone
                            user.phone_verified_at = now
                            user.save(update_fields=["phone", "phone_verified_at"])
                    except IntegrityError:
                        if not User.objects.filter(phone=new.phone).exclude(pk=user.pk).exists():
                            raise
                        conflict = True
                    else:
                        change.completed_at = now
                        change.save(update_fields=["completed_at"])
                        OtpChallenge.objects.filter(
                            phone__in=phones,
                            purpose=OtpChallenge.Purpose.SIGN_IN,
                            consumed_at__isnull=True,
                            invalidated_at__isnull=True,
                        ).update(invalidated_at=now)
                        revoke_sessions(
                            AuthSession.objects.filter(device__user=user),
                            "PHONE_CHANGED",
                            now,
                        )
                        result = change
                    change.challenges.update(consumed_at=now)

    if conflict:
        raise DomainError("PHONE_UNAVAILABLE", "Номер недоступен для привязки.", status_code=409)
    if result is None:
        raise otp_error()
    send_phone_change_notice(result)
