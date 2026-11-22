import base64
import hmac
import time
from functools import lru_cache

import pyotp
from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.core.cache import cache
from django.db import transaction
from django.utils.crypto import get_random_string, salted_hmac
from redis.exceptions import RedisError

from hyzmat.core.errors import DomainError

from .authorization import has_active_staff_grant, is_restricted
from .models import AdminCredential

TOTP_INTERVAL = 30


def _master_key():
    key = getattr(settings, "ADMIN_MFA_KEY", "")
    if not key and getattr(settings, "ENVIRONMENT", "development") != "production":
        key = settings.SECRET_KEY
    return key


def mfa_configuration_fingerprint():
    key = _master_key()
    return hmac.digest(key.encode(), b"hyzmat-admin-session-v1", "sha256").hex() if key else None


def totp_for_nonce(nonce):
    key = _master_key()
    if not key:
        raise DomainError(
            "PROVIDER_UNAVAILABLE", "Вход администратора недоступен.", status_code=503
        )
    secret = hmac.digest(key.encode(), b"hyzmat-admin-totp-v1:" + nonce.bytes, "sha256")
    return pyotp.TOTP(base64.b32encode(secret).decode().rstrip("="), interval=TOTP_INTERVAL)


def matching_totp_step(nonce, code, *, now=None, last_step=-1):
    now = time.time() if now is None else now
    step = int(now) // TOTP_INTERVAL
    generator = totp_for_nonce(nonce)
    for candidate in (step, step - 1, step + 1):
        if candidate > last_step and hmac.compare_digest(generator.generate_otp(candidate), code):
            return candidate
    return None


@lru_cache(maxsize=1)
def _dummy_hash():
    return make_password(get_random_string(32))


def invalid_credentials():
    return DomainError(
        "ADMIN_LOGIN_INVALID", "Не удалось подтвердить данные администратора.", status_code=401
    )


def check_attempt_limit(request, phone):
    remote_ip = request.META.get("REMOTE_ADDR", "")
    for source, value, limit in (("ip", remote_ip, 100), ("phone", phone, 10)):
        key = "admin-attempt:" + salted_hmac(f"hyzmat.admin.{source}", value).hexdigest()
        try:
            if cache.add(key, 1, timeout=300):
                continue
            attempts = cache.incr(key)
        except (ValueError, OSError, RedisError) as exc:
            raise DomainError(
                "PROVIDER_UNAVAILABLE",
                "Вход администратора временно недоступен.",
                status_code=503,
                retryable=True,
            ) from exc
        if attempts > limit:
            raise DomainError(
                "RATE_LIMITED",
                "Слишком много попыток. Повторите позже.",
                status_code=429,
                retryable=True,
            )


def authenticate_credential(*, phone, password, code):
    credential = AdminCredential.objects.select_related("user").filter(user__phone=phone).first()
    password_hash = credential.password_hash if credential is not None else _dummy_hash()
    if not check_password(password, password_hash) or credential is None:
        raise invalid_credentials()

    with transaction.atomic():
        current = AdminCredential.objects.select_for_update(of=("self",)).select_related("user")
        credential = current.filter(pk=credential.pk).first()
        if credential is None or credential.password_hash != password_hash:
            raise invalid_credentials()
        if not has_active_staff_grant(credential.user) or is_restricted(
            credential.user, "admin.session"
        ):
            raise invalid_credentials()
        step = matching_totp_step(credential.mfa_nonce, code, last_step=credential.last_totp_step)
        if step is None:
            raise invalid_credentials()
        credential.last_totp_step = step
        credential.save(update_fields=["last_totp_step"])
    return credential
