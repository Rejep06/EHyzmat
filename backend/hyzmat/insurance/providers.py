from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol
from uuid import UUID

from django.conf import settings
from django.db.models import Exists, OuterRef

from hyzmat.core.errors import DomainError

from .models import ClaimReferral, ExternalPayoutReference, InsuranceProductVersion, PolicyReference


def provider_unavailable():
    return DomainError(
        "PROVIDER_UNAVAILABLE",
        "Страховой провайдер недоступен.",
        status_code=503,
        retryable=True,
    )


@dataclass(frozen=True)
class ConfirmedPolicy:
    external_reference: str
    issued_at: datetime
    starts_at: datetime
    ends_at: datetime


class InsuranceAdapter(Protocol):
    def get_products(self, now: datetime): ...
    def request_policy(
        self, request_id: UUID, product: InsuranceProductVersion, now: datetime
    ) -> ConfirmedPolicy: ...
    def get_policy(self, policy_id: UUID) -> PolicyReference | None: ...
    def submit_claim(self, claim_id: UUID) -> str: ...
    def get_claim_status(self, claim_id: UUID) -> str | None: ...
    def get_payout_reference(self, claim_id: UUID) -> ExternalPayoutReference | None: ...


class DisabledInsuranceAdapter:
    def get_products(self, now):
        raise provider_unavailable()

    def request_policy(self, request_id, product, now):
        raise provider_unavailable()

    def get_policy(self, policy_id):
        raise provider_unavailable()

    def submit_claim(self, claim_id):
        raise provider_unavailable()

    def get_claim_status(self, claim_id):
        raise provider_unavailable()

    def get_payout_reference(self, claim_id):
        raise provider_unavailable()


class TestInsuranceAdapter:
    """Deterministic synthetic partner. No approvals or payments are generated."""

    def get_products(self, now):
        current = InsuranceProductVersion.objects.filter(
            partner__synthetic=True, valid_from__lte=now, valid_until__gt=now
        )
        newer = current.filter(
            partner_id=OuterRef("partner_id"),
            code=OuterRef("code"),
            version__gt=OuterRef("version"),
        )
        return current.filter(~Exists(newer))

    def request_policy(self, request_id, product, now):
        return ConfirmedPolicy(
            f"TEST-POLICY-{request_id}",
            now,
            now,
            now + timedelta(seconds=product.policy_duration_seconds),
        )

    def get_policy(self, policy_id):
        return PolicyReference.objects.filter(pk=policy_id, partner__synthetic=True).first()

    def submit_claim(self, claim_id):
        return f"TEST-CLAIM-{claim_id}"

    def get_claim_status(self, claim_id):
        return (
            ClaimReferral.objects.filter(claim_id=claim_id, partner__synthetic=True)
            .values_list("claim__status", flat=True)
            .first()
        )

    def get_payout_reference(self, claim_id):
        return ExternalPayoutReference.objects.filter(
            claim_id=claim_id, partner__synthetic=True
        ).first()


def test_mode():
    return (
        settings.ENVIRONMENT in {"test", "development"}
        and getattr(settings, "HYZMAT_INSURANCE_BACKEND", "disabled") == "test"
    )


def adapter() -> InsuranceAdapter:
    return TestInsuranceAdapter() if test_mode() else DisabledInsuranceAdapter()
