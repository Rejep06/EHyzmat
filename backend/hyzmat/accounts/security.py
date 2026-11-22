from secrets import randbelow, token_urlsafe
from uuid import UUID

from django.utils.crypto import salted_hmac


def digest(namespace: str, value: str) -> str:
    return salted_hmac(f"hyzmat.auth.{namespace}", value, algorithm="sha256").hexdigest()


def new_token() -> str:
    return token_urlsafe(32)


def otp_code() -> str:
    return f"{randbelow(1_000_000):06d}"


def otp_digest(challenge_id: UUID, code: str) -> str:
    return digest("otp", f"{challenge_id}:{code}")
