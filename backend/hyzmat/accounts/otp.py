import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import ceil
from uuid import UUID

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from hyzmat.core.errors import DomainError
from hyzmat.integrations.sms import SmsGateway, SmsUnavailable, sms_gateway

from .manual_otp import (
    MANUAL_OTP_MAX_AGE,
    manual_otp_available,
    operator_sms_available,
    manual_request_valid,
    resolve_recipient,
)
from .models import ManualOtpRequest, OtpChallenge, User
from .rate_limits import (
    check_issue_rate,
    check_verification_rate,
    lock_otp_dimensions,
    rate_limited,
)
from .security import digest, otp_code, otp_digest
from .sessions import SessionTokens, account_has_access, start_session

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class IssuedChallenge:
    challenge_id: UUID
    expires_in: int
    resend_after: int


def otp_error() -> DomainError:
    return DomainError(
        "OTP_INVALID_OR_EXPIRED", "Код недействителен или просрочен.", status_code=400
    )


def provider_error() -> DomainError:
    return DomainError(
        "PROVIDER_UNAVAILABLE", "Отправка SMS временно недоступна.", status_code=503, retryable=True
    )


def delivery_is_unavailable(challenge: OtpChallenge) -> bool:
    return challenge.delivery_failed_at is not None or (
        challenge.dispatched_at is None
        and timezone.now() - challenge.created_at >= timedelta(seconds=15)
    )


def available_sms_gateway() -> SmsGateway:
    try:
        return sms_gateway()
    except SmsUnavailable:
        raise provider_error() from None


def idempotency_conflict() -> DomainError:
    return DomainError(
        "IDEMPOTENCY_CONFLICT", "Ключ уже использован для другого запроса.", status_code=409
    )


def describe_challenge(challenge: OtpChallenge) -> IssuedChallenge:
    now = timezone.now()
    resend_at = challenge.created_at + timedelta(seconds=settings.HYZMAT_OTP_RESEND_SECONDS)
    return IssuedChallenge(
        challenge.pk,
        max(0, ceil((challenge.expires_at - now).total_seconds())),
        max(0, ceil((resend_at - now).total_seconds())),
    )


def check_cooldown(phones: tuple[str, ...], now: datetime) -> None:
    if OtpChallenge.objects.filter(
        phone__in=phones,
        created_at__gt=now - timedelta(seconds=settings.HYZMAT_OTP_RESEND_SECONDS),
    ).exists():
        raise rate_limited()


def create_challenge(
    *,
    phone: str,
    installation_id: UUID,
    ip: str,
    now: datetime,
    purpose: str,
    requires_manual_release: bool = False,
    **extra_fields,
) -> tuple[OtpChallenge, str]:
    code = "" if requires_manual_release else otp_code()
    ttl = timedelta(seconds=settings.HYZMAT_OTP_TTL_SECONDS)
    if requires_manual_release:
        ttl = min(ttl, MANUAL_OTP_MAX_AGE)
    challenge = OtpChallenge(
        phone=phone,
        installation_id=installation_id,
        ip_digest=ip,
        created_at=now,
        expires_at=now + ttl,
        requires_manual_release=requires_manual_release,
        max_attempts=settings.HYZMAT_OTP_MAX_ATTEMPTS,
        purpose=purpose,
        **extra_fields,
    )
    if code:
        challenge.code_digest = otp_digest(challenge.pk, code)
    challenge.save(force_insert=True)
    return challenge, code


def dispatch_challenge(gateway: SmsGateway, challenge: OtpChallenge, code: str) -> None:
    try:
        gateway.send(
            reference=challenge.pk,
            phone=challenge.phone,
            message=f"Hyzmat: {code}",
        )
    except SmsUnavailable:
        challenge.delivery_failed_at = timezone.now()
        challenge.save(update_fields=["delivery_failed_at"])
        logger.warning(json.dumps({"event": "auth.sms_delivery_failed", "id": str(challenge.pk)}))
        raise provider_error() from None
    challenge.dispatched_at = timezone.now()
    challenge.save(update_fields=["dispatched_at"])


def request_sign_in(
    *, phone: str, installation_id: UUID, ip: str, idempotency_key: str
) -> IssuedChallenge:
    manual = manual_otp_available()
    gateway = None if manual else available_sms_gateway()
    key = digest("idempotency", idempotency_key)
    with transaction.atomic():
        lock_otp_dimensions(("phone", phone), ("installation", str(installation_id)), ("ip", ip))
        existing = OtpChallenge.objects.filter(
            purpose=OtpChallenge.Purpose.SIGN_IN,
            installation_id=installation_id,
            idempotency_digest=key,
        ).first()
        now = timezone.now()
        recipient = resolve_recipient(phone, now) if manual else None
        if manual and recipient is None and (
            not operator_sms_available() or User.objects.filter(phone=phone).exists()
        ):
            raise provider_error()
        if existing:
            if existing.phone != phone or existing.requires_manual_release != manual:
                raise idempotency_conflict()
            if manual:
                if not ManualOtpRequest.objects.filter(
                    challenge=existing, recipient=recipient
                ).exists():
                    raise idempotency_conflict()
            elif delivery_is_unavailable(existing):
                raise provider_error()
            return describe_challenge(existing)

        check_issue_rate((phone,), installation_id, ip, now)
        check_cooldown((phone,), now)
        if operator_sms_available() and recipient is None:
            # Rate limits and the per-phone lock apply before any account is created.
            recipient = User.objects.create_user(phone=phone)
        OtpChallenge.objects.filter(
            phone=phone,
            purpose=OtpChallenge.Purpose.SIGN_IN,
            consumed_at__isnull=True,
            invalidated_at__isnull=True,
        ).update(invalidated_at=now)
        challenge, code = create_challenge(
            phone=phone,
            installation_id=installation_id,
            ip=ip,
            now=now,
            purpose=OtpChallenge.Purpose.SIGN_IN,
            idempotency_digest=key,
            requires_manual_release=manual,
        )
        if manual:
            ManualOtpRequest.objects.create(challenge=challenge, recipient=recipient)
    if gateway is not None:
        dispatch_challenge(gateway, challenge, code)
    return describe_challenge(challenge)


def try_challenge(challenge: OtpChallenge, code: str, installation_id: UUID, now: datetime) -> bool:
    if (
        challenge.installation_id != installation_id
        or challenge.expires_at <= now
        or challenge.consumed_at is not None
        or challenge.invalidated_at is not None
        or challenge.attempts >= challenge.max_attempts
        or challenge.dispatched_at is None
    ):
        return False
    challenge.attempts += 1
    challenge.save(update_fields=["attempts"])
    return constant_time_compare(challenge.code_digest, otp_digest(challenge.pk, code))


def verify_sign_in(
    *, challenge_id: UUID, installation_id: UUID, ip: str, code: str, locale: str
) -> SessionTokens:
    check_verification_rate(installation_id, ip)
    phone = (
        OtpChallenge.objects.filter(pk=challenge_id, purpose=OtpChallenge.Purpose.SIGN_IN)
        .values_list("phone", flat=True)
        .first()
    )
    if phone is None:
        raise otp_error()

    result = None
    with transaction.atomic():
        lock_otp_dimensions(("phone", phone))
        challenge = OtpChallenge.objects.select_for_update().filter(pk=challenge_id).first()
        now = timezone.now()
        recipient = None
        if challenge and challenge.requires_manual_release:
            recipient = resolve_recipient(challenge.phone, now)
            if recipient is None or not manual_request_valid(challenge, recipient, now):
                raise otp_error()
        if challenge and try_challenge(challenge, code, installation_id, now):
            challenge.consumed_at = now
            challenge.save(update_fields=["consumed_at"])
            if recipient is None:
                user, _ = User.objects.select_for_update().get_or_create(
                    phone=challenge.phone,
                    defaults={
                        "locale": locale,
                        "phone_verified_at": now,
                        "password": lambda: make_password(None),
                    },
                )
            else:
                user = recipient
            if account_has_access(user, "auth.login"):
                if recipient is None or operator_sms_available():
                    user.phone_verified_at = now
                    user.save(update_fields=["phone_verified_at"])
                result = start_session(user, installation_id, now)

    if result is None:
        raise otp_error()
    return result
