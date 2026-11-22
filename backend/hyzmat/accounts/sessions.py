from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from hyzmat.core.errors import DomainError

from .models import AuthSession, Device, RefreshToken, RefreshTokenFamily, User
from .security import digest, new_token


@dataclass(frozen=True)
class SessionTokens:
    session_id: UUID
    access_token: str
    refresh_token: str
    access_expires_in: int
    token_type: str = "Bearer"


def authentication_error() -> DomainError:
    return DomainError("AUTH_REQUIRED", "Требуется действующая авторизация.", status_code=401)


def account_has_access(user: User, action: str) -> bool:
    from hyzmat.access_control.authorization import is_restricted

    return user.is_active and not is_restricted(user, action)


def session_is_active(session: AuthSession, now: datetime) -> bool:
    return (
        session.revoked_at is None
        and session.device.revoked_at is None
        and session.expires_at > now
        and account_has_access(session.device.user, "auth.session.use")
    )


def revoke_sessions(sessions, reason: str, now: datetime) -> None:
    session_ids = list(
        sessions.filter(revoked_at__isnull=True)
        .select_for_update(of=("self",))
        .order_by("pk")
        .values_list("id", flat=True)
    )
    if session_ids:
        AuthSession.objects.filter(pk__in=session_ids).update(revoked_at=now)
        RefreshTokenFamily.objects.filter(session_id__in=session_ids).update(
            revoked_at=now, revoked_reason=reason
        )


def _access_expiry(now: datetime, session_expiry: datetime) -> datetime:
    return min(now + timedelta(seconds=settings.HYZMAT_ACCESS_TTL_SECONDS), session_expiry)


def start_session(user: User, installation_id: UUID, now: datetime) -> SessionTokens:
    # Caller holds the User row in the OTP verification transaction.
    device, _ = Device.objects.select_for_update().get_or_create(
        user=user, installation_id=installation_id, defaults={"created_at": now}
    )
    revoke_sessions(device.auth_sessions, "SIGNED_IN_AGAIN", now)
    device.last_seen_at = now
    device.revoked_at = None
    device.save(update_fields=["last_seen_at", "revoked_at"])

    access_token = new_token()
    refresh_token = new_token()
    session_expiry = now + timedelta(seconds=settings.HYZMAT_REFRESH_TTL_SECONDS)
    access_expiry = _access_expiry(now, session_expiry)
    session = AuthSession.objects.create(
        device=device,
        created_at=now,
        expires_at=session_expiry,
        access_digest=digest("access-token", access_token),
        access_expires_at=access_expiry,
    )
    family = RefreshTokenFamily.objects.create(session=session)
    RefreshToken.objects.create(family=family, digest=digest("refresh-token", refresh_token))
    return SessionTokens(
        session.id, access_token, refresh_token, int((access_expiry - now).total_seconds())
    )


def rotate_session(refresh_token: str, installation_id: UUID) -> SessionTokens:
    presented = (
        RefreshToken.objects.filter(digest=digest("refresh-token", refresh_token))
        .values("pk", "family__session_id", "family__session__device_id")
        .first()
    )
    if presented is None:
        raise authentication_error()

    result = None
    with transaction.atomic():
        device = (
            Device.objects.select_for_update()
            .filter(
                pk=presented["family__session__device_id"],
                installation_id=installation_id,
                revoked_at__isnull=True,
            )
            .first()
        )
        if device is None:
            raise authentication_error()
        session = (
            AuthSession.objects.select_for_update(of=("self",))
            .select_related("device__user", "refresh_family")
            .filter(pk=presented["family__session_id"])
            .first()
        )
        now = timezone.now()
        if (
            session
            and session.refresh_family.revoked_at is None
            and session_is_active(session, now)
        ):
            token = RefreshToken.objects.get(pk=presented["pk"])
            if token.spent_at:
                revoke_sessions(AuthSession.objects.filter(pk=session.pk), "REFRESH_REPLAY", now)
            else:
                token.spent_at = now
                token.save(update_fields=["spent_at"])
                access_token = new_token()
                refresh_token = new_token()
                session.access_digest = digest("access-token", access_token)
                session.access_expires_at = _access_expiry(now, session.expires_at)
                session.save(update_fields=["access_digest", "access_expires_at"])
                RefreshToken.objects.create(
                    family=session.refresh_family,
                    digest=digest("refresh-token", refresh_token),
                )
                device.last_seen_at = now
                device.save(update_fields=["last_seen_at"])
                result = SessionTokens(
                    session.pk,
                    access_token,
                    refresh_token,
                    int((session.access_expires_at - now).total_seconds()),
                )

    if result is None:
        raise authentication_error()
    return result


@transaction.atomic
def logout(session: AuthSession) -> None:
    revoke_sessions(AuthSession.objects.filter(pk=session.pk), "LOGOUT", timezone.now())


@transaction.atomic
def revoke_device(user: User, device_id: UUID) -> None:
    device = Device.objects.select_for_update().filter(user=user, pk=device_id).first()
    if device is None:
        raise DomainError("NOT_FOUND", "Устройство не найдено.", status_code=404)
    if device.revoked_at is None:
        now = timezone.now()
        device.revoked_at = now
        device.save(update_fields=["revoked_at"])
        revoke_sessions(device.auth_sessions, "DEVICE_REVOKED", now)
