from dataclasses import asdict, dataclass
from enum import StrEnum
from uuid import UUID

from django.conf import settings


class Capability(StrEnum):
    ORDERS_CREATE = "orders.create"
    ORDERS_ACCEPT = "executor.orders.accept"
    STANDARD_ACCESS = "executor.standard.access"
    CHAT = "chat.use"
    CALLS = "calls.use"
    CLAIMS = "claims.create"
    BILLING = "billing.purchase"


CAPABILITY_CODES = tuple(code.value for code in Capability)


class Reason(StrEnum):
    ACCOUNT_RESTRICTED = "ACCOUNT_RESTRICTED"
    VERIFICATION_REQUIRED = "VERIFICATION_REQUIRED"
    CATEGORY_NOT_APPROVED = "CATEGORY_NOT_APPROVED"
    REGION_NOT_LAUNCHED = "REGION_NOT_LAUNCHED"
    FEATURE_UNAVAILABLE = "FEATURE_UNAVAILABLE"
    BILLING_DISABLED = "BILLING_DISABLED"
    ENTITLEMENT_REQUIRED = "ENTITLEMENT_REQUIRED"
    PROTECTION_NOT_CONFIRMED = "PROTECTION_NOT_CONFIRMED"


@dataclass(frozen=True)
class Decision:
    code: Capability
    allowed: bool
    reason: Reason | None = None


@dataclass(frozen=True)
class LaunchPolicy:
    platform_subscription_sales_enabled: bool = False
    executor_paid_access_enforced: bool = False
    client_pro_catalog_enabled: bool = False
    executor_pro_catalog_enabled: bool = False
    insurance_new_enrollment_enabled: bool = False
    paid_priority_matching_enabled: bool = False
    appointment_booking_enabled: bool = True
    job_board_enabled: bool = True
    job_new_postings_enabled: bool = True
    job_paid_postings_enforced: bool = False
    job_paid_promotions_enabled: bool = False
    audio_calls_enabled: bool = False


FREE_LAUNCH = LaunchPolicy()


def feature_flags(*, audio_calls_available: bool) -> dict[str, bool]:
    from hyzmat.billing.policy import effective_flags

    return {
        **asdict(FREE_LAUNCH),
        **effective_flags(),
        "audio_calls_enabled": audio_calls_available,
    }


def availability() -> dict[str, bool]:
    from hyzmat.accounts.manual_otp import manual_otp_available, operator_sms_available
    from hyzmat.calls.providers import available as calls_available
    from hyzmat.case_evidence.scanning import image_storage_available
    from hyzmat.notifications.push import push_provider

    return {
        "mobile_otp": settings.HYZMAT_SMS_BACKEND in {"file", "http"} or operator_sms_available(),
        "manual_mobile_otp": manual_otp_available(),
        "saved_card_descriptors": True,
        "public_catalog": True,
        "executor_profiles": True,
        "orders": True,
        "taxi_tracking": True,
        "order_photos": getattr(settings, "HYZMAT_PRIVATE_IMAGES_BACKEND", "disabled") == "postgres" or (
            settings.ENVIRONMENT in {"development", "test"}
            and settings.HYZMAT_COMMUNICATIONS_LOCAL_STORAGE
        ),
        "appointments": FREE_LAUNCH.appointment_booking_enabled,
        "job_board": FREE_LAUNCH.job_board_enabled,
        "job_cv_uploads": getattr(settings, "HYZMAT_PRIVATE_FILES_BACKEND", "disabled") == "private_volume" or (
            settings.ENVIRONMENT in {"development", "test"}
            and settings.HYZMAT_JOBS_CV_LOCAL_STORAGE
            and settings.HYZMAT_JOBS_CV_ROOT is not None
        ),
        "chat": True,
        "event_stream": True,
        "audio_calls": calls_available(),
        "complaints": True,
        "case_evidence_uploads": image_storage_available(),
        "reviews": True,
        "test_push": push_provider() is not None,
    }


def decisions_for(
    user, *, region_id: UUID | None = None, category_id: UUID | None = None
) -> list[Decision]:
    from hyzmat.access_control.authorization import restricted_actions
    from hyzmat.billing.entitlements import standard_allowed
    from hyzmat.billing.policy import purchase_available
    from hyzmat.calls.providers import available as calls_available
    from hyzmat.catalog.services import available_categories
    from hyzmat.executors.services import has_active_service, has_verified_identity
    from hyzmat.geo.services import launched_cities
    from hyzmat.insurance.services import claims_allowed

    restricted = (
        restricted_actions(user, Capability, region_id=region_id, category_id=category_id)
        if user.is_active
        else set(Capability)
    )
    region_closed = (
        region_id is not None and not launched_cities().filter(region_id=region_id).exists()
    )
    executor_reason = None
    if {Capability.ORDERS_ACCEPT, Capability.STANDARD_ACCESS} - restricted:
        if not has_verified_identity(user):
            executor_reason = Reason.VERIFICATION_REQUIRED
        elif region_closed:
            executor_reason = Reason.REGION_NOT_LAUNCHED
        elif not has_active_service(user, region_id=region_id, category_id=category_id):
            executor_reason = Reason.CATEGORY_NOT_APPROVED
        elif not standard_allowed(user):
            executor_reason = Reason.ENTITLEMENT_REQUIRED

    create_reason = None
    if Capability.ORDERS_CREATE not in restricted:
        if region_closed:
            create_reason = Reason.REGION_NOT_LAUNCHED
        elif category_id is not None and not (
            available_categories(region_id=region_id).filter(pk=category_id).exists()
        ):
            create_reason = Reason.CATEGORY_NOT_APPROVED

    reasons = {
        Capability.ORDERS_CREATE: create_reason,
        Capability.ORDERS_ACCEPT: executor_reason,
        Capability.STANDARD_ACCESS: executor_reason,
        Capability.CHAT: None,
        Capability.CALLS: None if calls_available() else Reason.FEATURE_UNAVAILABLE,
        Capability.CLAIMS: (
            None
            if Capability.CLAIMS not in restricted
            and claims_allowed(user, region_id=region_id, category_id=category_id)
            else Reason.PROTECTION_NOT_CONFIRMED
        ),
        Capability.BILLING: (
            None
            if Capability.BILLING not in restricted and purchase_available()
            else Reason.BILLING_DISABLED
        ),
    }
    decisions = []
    for code, fallback in reasons.items():
        reason = Reason.ACCOUNT_RESTRICTED if code in restricted else fallback
        decisions.append(Decision(code, reason is None, reason))
    return decisions
