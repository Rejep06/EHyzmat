from hashlib import sha256
from hmac import compare_digest, digest
from typing import Protocol

from django.conf import settings
from django.utils import timezone

from hyzmat.core.errors import DomainError

TEST_PROVIDER = "TEST"
SIGNATURE_WINDOW = 300
MAX_WEBHOOK_BYTES = 8192


class PaymentProvider(Protocol):
    code: str
    payee: str
    is_test: bool

    def verify_webhook(self, body: bytes, *, timestamp: str, signature: str) -> None: ...


def unavailable():
    return DomainError("PROVIDER_UNAVAILABLE", "Платёжный провайдер недоступен.", status_code=503)


def _invalid_signature():
    return DomainError(
        "PAYMENT_SIGNATURE_INVALID",
        "Подпись платёжного сообщения недействительна.",
        status_code=401,
    )


class TestPaymentProvider:
    code = TEST_PROVIDER
    is_test = True

    def __init__(self, *, key: str, payee: str):
        self.key = key.encode("utf-8")
        self.payee = payee

    def verify_webhook(self, body: bytes, *, timestamp: str, signature: str) -> None:
        if (
            len(timestamp) != 10
            or not timestamp.isascii()
            or not timestamp.isdecimal()
            or len(signature) != 64
            or not signature.isascii()
        ):
            raise _invalid_signature()
        now = int(timezone.now().timestamp())
        if abs(int(timestamp) - now) > SIGNATURE_WINDOW:
            raise _invalid_signature()
        expected = digest(self.key, timestamp.encode("ascii") + b"." + body, sha256).hex()
        if not compare_digest(signature, expected):
            raise _invalid_signature()


def live_payments_available() -> bool:
    return (
        getattr(settings, "HYZMAT_PAYMENT_BACKEND", "disabled") == "http"
        and getattr(settings, "HYZMAT_PAYMENT_HTTP_APPROVED", False)
        and bool(getattr(settings, "HYZMAT_PAYMENT_HTTP_URL", ""))
    )


def test_payments_available() -> bool:
    key = getattr(settings, "HYZMAT_PAYMENT_TEST_SECRET", "")
    payee = getattr(settings, "HYZMAT_PAYMENT_TEST_PAYEE", "")
    return (
        settings.ENVIRONMENT in {"development", "test"}
        and getattr(settings, "HYZMAT_PAYMENT_BACKEND", "disabled") == "test"
        and len(key) >= 32
        and len(set(key)) >= 8
        and key != settings.SECRET_KEY
        and bool(payee)
        and len(payee) <= 128
    )


def test_provider() -> PaymentProvider:
    if not test_payments_available():
        raise unavailable()
    return TestPaymentProvider(
        key=settings.HYZMAT_PAYMENT_TEST_SECRET, payee=settings.HYZMAT_PAYMENT_TEST_PAYEE
    )
