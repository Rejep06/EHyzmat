from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from hyzmat.access_control.authentication import require_recent_mfa
from hyzmat.access_control.authorization import require_permission
from hyzmat.access_control.models import Action, Role, RoleGrant
from hyzmat.audit.services import record_admin_action
from hyzmat.core.errors import DomainError

from .models import ManualOtpRequest, OtpChallenge, User
from .rate_limits import lock_otp_dimensions, rate_limited
from .security import otp_code, otp_digest
from .sessions import account_has_access

MANAGER_ROLES = (Role.REGIONAL_MANAGER, Role.CATEGORY_MANAGER)
OPERATOR_ROLES = (Role.SUPPORT, Role.SUPER_ADMIN)
HANDOFF_PER_HOUR = 12
MANUAL_OTP_MAX_AGE = timedelta(minutes=5)


def operator_sms_available() -> bool:
    return (
        settings.HYZMAT_SMS_BACKEND == "manual_operator"
        and getattr(settings, "HYZMAT_MANUAL_SMS_ACK_RISK", False)
    )


def manual_otp_available() -> bool:
    return operator_sms_available() or (
        settings.ENVIRONMENT in {"development", "test"}
        and settings.HYZMAT_SMS_BACKEND == "manual"
        and bool(getattr(settings, "HYZMAT_MANUAL_SMS_TEST_PHONES", ()))
    )


def _recipient_allowed(user, phone, now):
    if operator_sms_available():
        # Never use an operator-known code to enter an account with staff grants,
        # including historic grants. Administrative recovery stays out of band.
        return (
            user.phone == phone
            and account_has_access(user, "auth.login")
            and not RoleGrant.objects.filter(user=user).exists()
        )
    if (
        not manual_otp_available()
        or phone not in settings.HYZMAT_MANUAL_SMS_TEST_PHONES
        or user.phone != phone
        or not account_has_access(user, "auth.login")
    ):
        return False
    grants = RoleGrant.objects.filter(user=user)
    if grants.filter(role=Role.SUPER_ADMIN).exists():
        return False
    roles = grants.filter(starts_at__lte=now, revoked_at__isnull=True).filter(
        Q(expires_at__gt=now) | Q(expires_at__isnull=True)
    )
    return not roles.exclude(role__in=MANAGER_ROLES).exists()


def resolve_recipient(phone, now):
    user = User.objects.select_for_update(no_key=True).filter(phone=phone).first()
    if user is None or not _recipient_allowed(user, phone, now):
        return None
    return user


def manual_request_valid(challenge, recipient, now):
    return (
        challenge.dispatched_at is not None
        and now < challenge.created_at + MANUAL_OTP_MAX_AGE
        and ManualOtpRequest.objects.filter(
            challenge=challenge, recipient=recipient, released_at=challenge.dispatched_at
        ).exists()
    )


def _missing():
    return DomainError("NOT_FOUND", "Запрос ручной передачи не найден.", status_code=404)


def _transition_error():
    return DomainError(
        "INVALID_TRANSITION", "Код уже выдан или запрос больше недействителен.", status_code=409
    )


@transaction.atomic
def release_code(request, *, challenge_id, phone, reason, verification_reference):
    from .otp import provider_error

    require_permission(request.user, Action.MANUAL_OTP_HANDOFF, roles=OPERATOR_ROLES)
    require_recent_mfa(request)
    if not manual_otp_available():
        raise provider_error()

    lock_otp_dimensions(
        ("phone", phone),
        ("manual-otp-operator", str(request.user.pk)),
        ("manual-otp-verification", str(verification_reference)),
    )
    challenge = (
        OtpChallenge.objects.select_for_update()
        .filter(
            pk=challenge_id,
            phone=phone,
            requires_manual_release=True,
            purpose=OtpChallenge.Purpose.SIGN_IN,
        )
        .first()
    )
    if challenge is None:
        raise _missing()
    manual = ManualOtpRequest.objects.filter(challenge=challenge).first()
    now = timezone.now()
    recipient = resolve_recipient(phone, now)
    if manual is None or recipient is None or manual.recipient_id != recipient.pk:
        raise _missing()
    if recipient.pk == request.user.pk:
        raise DomainError("FORBIDDEN_SCOPE", "Нельзя выдать собственный код.", status_code=403)
    if (
        manual.released_at is not None
        or challenge.dispatched_at is not None
        or challenge.invalidated_at is not None
        or challenge.consumed_at is not None
        or challenge.delivery_failed_at is not None
        or challenge.expires_at <= now
        or challenge.created_at + MANUAL_OTP_MAX_AGE <= now
        or ManualOtpRequest.objects.filter(verification_reference=verification_reference).exists()
    ):
        raise _transition_error()
    if (
        ManualOtpRequest.objects.filter(
            operator=request.user, released_at__gt=now - timedelta(hours=1)
        ).count()
        >= (settings.HYZMAT_MANUAL_SMS_PER_HOUR if operator_sms_available() else HANDOFF_PER_HOUR)
    ):
        raise rate_limited()

    code = otp_code()
    challenge.code_digest = otp_digest(challenge.pk, code)
    challenge.dispatched_at = now
    challenge.save(update_fields=["code_digest", "dispatched_at"])
    manual.operator = request.user
    manual.released_at = now
    manual.verification_reference = verification_reference
    manual.save(update_fields=["operator", "released_at", "verification_reference"])
    record_admin_action(request, Action.MANUAL_OTP_HANDOFF, "OtpChallenge", challenge.pk, reason)
    return code, min(challenge.expires_at, challenge.created_at + MANUAL_OTP_MAX_AGE)
