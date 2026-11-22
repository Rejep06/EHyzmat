import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from phonenumbers import (
    SUPPORTED_REGIONS,
    NumberParseException,
    PhoneNumberFormat,
    format_number,
    is_valid_number,
    parse,
    region_code_for_number,
)

from .production_settings import configure as configure_production

ENVIRONMENT = os.getenv("HYZMAT_ENV", "development")
if ENVIRONMENT not in {"development", "test", "production"}:
    raise ImproperlyConfigured("HYZMAT_ENV must be development, test, or production.")

PRODUCTION = ENVIRONMENT == "production"


def environment_value(name: str, local_default: str) -> str:
    value = os.getenv(name)
    if value:
        return value
    if PRODUCTION:
        raise ImproperlyConfigured(f"{name} is required in production.")
    return local_default


SECRET_KEY = environment_value("HYZMAT_SECRET_KEY", "django-insecure-stage-0-local-only")
if PRODUCTION and (
    len(SECRET_KEY) < 50 or len(set(SECRET_KEY)) < 5 or SECRET_KEY.startswith("django-insecure-")
):
    raise ImproperlyConfigured("HYZMAT_SECRET_KEY must be a strong production secret.")

ALLOWED_HOSTS = [
    host.strip()
    for host in environment_value("HYZMAT_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]").split(",")
    if host.strip()
]
if not ALLOWED_HOSTS or "*" in ALLOWED_HOSTS:
    raise ImproperlyConfigured("HYZMAT_ALLOWED_HOSTS must contain explicit hosts.")

DEBUG = False
ROOT_URLCONF = "hyzmat.urls"
ASGI_APPLICATION = "hyzmat.asgi.application"

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.gis",
    "rest_framework",
    "drf_spectacular",
    "hyzmat.core.apps.CoreConfig",
    "hyzmat.accounts.apps.AccountsConfig",
    "hyzmat.audit.apps.AuditConfig",
    "hyzmat.access_control.apps.AccessControlConfig",
    "hyzmat.geo",
    "hyzmat.catalog",
    "hyzmat.executors.apps.ExecutorsConfig",
    "hyzmat.orders.apps.OrdersConfig",
    "hyzmat.home_services.apps.HomeServicesConfig",
    "hyzmat.communications",
    "hyzmat.notifications",
    "hyzmat.taxi.apps.TaxiConfig",
    "hyzmat.taxi_tracking",
    "hyzmat.delivery.apps.DeliveryConfig",
    "hyzmat.appointments",
    "hyzmat.jobs",
    "hyzmat.calls",
    "hyzmat.cases",
    "hyzmat.case_evidence",
    "hyzmat.reputation",
    "hyzmat.billing",
    "hyzmat.payments",
    "hyzmat.insurance",
    "hyzmat.partner_rewards",
]
MIDDLEWARE = [
    "hyzmat.core.middleware.RequestContextMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
]
AUTH_USER_MODEL = "accounts.User"
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 14},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
        "OPTIONS": {"user_attributes": ["phone"]},
    },
]

DATABASES = {
    "default": {
        "ENGINE": "django.contrib.gis.db.backends.postgis",
        "NAME": environment_value("HYZMAT_DB_NAME", "hyzmat"),
        "USER": environment_value("HYZMAT_DB_USER", "hyzmat"),
        "PASSWORD": environment_value("HYZMAT_DB_PASSWORD", ""),
        "HOST": environment_value("HYZMAT_DB_HOST", "127.0.0.1"),
        "PORT": os.getenv("HYZMAT_DB_PORT", "5432"),
        "OPTIONS": {
            "connect_timeout": 2,
            "options": "-c statement_timeout=5000 -c lock_timeout=2000",
        },
    },
}
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": environment_value("HYZMAT_REDIS_URL", "redis://127.0.0.1:6379/0"),
        "KEY_PREFIX": "hyzmat",
        "OPTIONS": {"socket_connect_timeout": 1, "socket_timeout": 1},
    },
}

LANGUAGE_CODE = "ru"
LANGUAGES = [("ru", "Русский"), ("tk", "Türkmençe")]
TIME_ZONE = "UTC"
BUSINESS_TIME_ZONE = "Asia/Ashgabat"
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

SECURE_SSL_REDIRECT = PRODUCTION
SECURE_REDIRECT_EXEMPT = [r"^health/(live|ready)$"]
SECURE_HSTS_SECONDS = 31536000 if PRODUCTION else 0
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"


def env_flag(name: str) -> bool:
    value = os.getenv(name, "false").lower()
    if value not in {"true", "false"}:
        raise ImproperlyConfigured(f"{name} must be true or false.")
    return value == "true"


SECURE_HSTS_INCLUDE_SUBDOMAINS = env_flag("HYZMAT_HSTS_INCLUDE_SUBDOMAINS")
SECURE_HSTS_PRELOAD = env_flag("HYZMAT_HSTS_PRELOAD")
if SECURE_HSTS_PRELOAD and not (PRODUCTION and SECURE_HSTS_INCLUDE_SUBDOMAINS):
    raise ImproperlyConfigured("HSTS preload requires production HTTPS including subdomains.")

SESSION_COOKIE_NAME = "hyzmat_admin_session"
SESSION_COOKIE_PATH = "/api/v1/admin/"
SESSION_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Strict"
CSRF_COOKIE_NAME = "hyzmat_admin_csrf"
CSRF_COOKIE_PATH = "/api/v1/admin/"
CSRF_COOKIE_SECURE = True
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Strict"
CSRF_FAILURE_VIEW = "hyzmat.core.errors.csrf_failure"
ADMIN_MFA_KEY = os.getenv("HYZMAT_ADMIN_MFA_KEY", "")
if (
    PRODUCTION
    and ADMIN_MFA_KEY
    and (len(ADMIN_MFA_KEY) < 32 or len(set(ADMIN_MFA_KEY)) < 8 or ADMIN_MFA_KEY == SECRET_KEY)
):
    raise ImproperlyConfigured("HYZMAT_ADMIN_MFA_KEY must be a separate strong secret.")


def positive_integer(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError as exc:
        raise ImproperlyConfigured(f"{name} must be a positive integer.") from exc
    if value < 1:
        raise ImproperlyConfigured(f"{name} must be a positive integer.")
    return value


HYZMAT_PHONE_REGIONS = tuple(
    value.strip().upper()
    for value in os.getenv("HYZMAT_PHONE_REGIONS", "TM").split(",")
    if value.strip()
)
if not HYZMAT_PHONE_REGIONS or not set(HYZMAT_PHONE_REGIONS) <= SUPPORTED_REGIONS:
    raise ImproperlyConfigured("HYZMAT_PHONE_REGIONS must contain supported ISO country codes.")
HYZMAT_OTP_TTL_SECONDS = positive_integer("HYZMAT_OTP_TTL_SECONDS", 300)
HYZMAT_OTP_RESEND_SECONDS = positive_integer("HYZMAT_OTP_RESEND_SECONDS", 60)
HYZMAT_OTP_MAX_ATTEMPTS = positive_integer("HYZMAT_OTP_MAX_ATTEMPTS", 5)
HYZMAT_ACCESS_TTL_SECONDS = positive_integer("HYZMAT_ACCESS_TTL_SECONDS", 900)
HYZMAT_REFRESH_TTL_SECONDS = positive_integer("HYZMAT_REFRESH_TTL_SECONDS", 2592000)
HYZMAT_ORDER_SEARCH_SECONDS = positive_integer("HYZMAT_ORDER_SEARCH_SECONDS", 900)
HYZMAT_ORDER_INVITATION_SECONDS = positive_integer("HYZMAT_ORDER_INVITATION_SECONDS", 180)
HYZMAT_ORDER_WAVE_SIZE = positive_integer("HYZMAT_ORDER_WAVE_SIZE", 8)
HYZMAT_ORDER_MAX_WAVES = positive_integer("HYZMAT_ORDER_MAX_WAVES", 3)
HYZMAT_ORDER_IMMEDIATE_MINUTES = positive_integer("HYZMAT_ORDER_IMMEDIATE_MINUTES", 120)
HYZMAT_TAXI_DISPATCH_LEAD_SECONDS = positive_integer("HYZMAT_TAXI_DISPATCH_LEAD_SECONDS", 900)
HYZMAT_TAXI_RESERVATION_MINUTES = positive_integer("HYZMAT_TAXI_RESERVATION_MINUTES", 60)
HYZMAT_ORDER_CONFIRM_HOURS = (
    positive_integer("HYZMAT_ORDER_CONFIRM_HOURS", 24)
    if not PRODUCTION or "HYZMAT_ORDER_CONFIRM_HOURS" in os.environ
    else None
)
ADMIN_IDLE_TIMEOUT_SECONDS = positive_integer("HYZMAT_ADMIN_IDLE_SECONDS", 900)
ADMIN_ABSOLUTE_TIMEOUT_SECONDS = positive_integer("HYZMAT_ADMIN_ABSOLUTE_SECONDS", 28800)
ADMIN_RECENT_MFA_SECONDS = positive_integer("HYZMAT_ADMIN_RECENT_MFA_SECONDS", 300)

HYZMAT_SMS_BACKEND = os.getenv("HYZMAT_SMS_BACKEND", "disabled")
sms_directory = os.getenv("HYZMAT_SMS_DIRECTORY")
HYZMAT_SMS_DIRECTORY = Path(sms_directory) if sms_directory else None
if HYZMAT_SMS_BACKEND not in {"disabled", "file", "manual", "manual_operator", "http"}:
    raise ImproperlyConfigured("HYZMAT_SMS_BACKEND must name an implemented SMS backend.")
if HYZMAT_SMS_BACKEND == "file" and (PRODUCTION or not sms_directory):
    raise ImproperlyConfigured("File SMS requires a private directory and is limited to dev/test.")

# Explicit temporary production mode. Staff logins always use password + TOTP.
HYZMAT_MANUAL_SMS_ACK_RISK = os.getenv("HYZMAT_MANUAL_SMS_ACK_RISK", "false").lower() == "true"
HYZMAT_MANUAL_SMS_PER_HOUR = positive_integer("HYZMAT_MANUAL_SMS_PER_HOUR", 120)
if HYZMAT_MANUAL_SMS_PER_HOUR > 300:
    raise ImproperlyConfigured("Manual SMS operator limit must not exceed 300 per hour.")
if HYZMAT_SMS_BACKEND == "manual_operator" and not HYZMAT_MANUAL_SMS_ACK_RISK:
    raise ImproperlyConfigured("Manual operator SMS requires HYZMAT_MANUAL_SMS_ACK_RISK=true.")

HYZMAT_MANUAL_SMS_TEST_PHONES = tuple(
    entry.strip()
    for entry in os.getenv("HYZMAT_MANUAL_SMS_TEST_PHONES", "").split(",")
    if entry.strip()
)
if HYZMAT_SMS_BACKEND == "manual":
    if PRODUCTION or not 1 <= len(HYZMAT_MANUAL_SMS_TEST_PHONES) <= 25:
        raise ImproperlyConfigured("Manual OTP requires a dev/test allowlist of 1–25 numbers.")
    if len(set(HYZMAT_MANUAL_SMS_TEST_PHONES)) != len(HYZMAT_MANUAL_SMS_TEST_PHONES):
        raise ImproperlyConfigured("Manual OTP allowlist must contain unique phone numbers.")
    for allowed_phone in HYZMAT_MANUAL_SMS_TEST_PHONES:
        try:
            active_number = parse(allowed_phone, None)
            valid = (
                not active_number.extension
                and is_valid_number(active_number)
                and format_number(active_number, PhoneNumberFormat.E164) == allowed_phone
                and region_code_for_number(active_number) in HYZMAT_PHONE_REGIONS
            )
        except NumberParseException:
            valid = False
        if not valid:
            raise ImproperlyConfigured("Manual OTP allowlist must use valid E.164 numbers.")


kyc_local_storage = os.getenv("HYZMAT_KYC_LOCAL_STORAGE", "false").lower()
if kyc_local_storage not in {"true", "false"}:
    raise ImproperlyConfigured("HYZMAT_KYC_LOCAL_STORAGE must be true or false.")
HYZMAT_KYC_LOCAL_STORAGE = kyc_local_storage == "true"
kyc_root = os.getenv("HYZMAT_KYC_ROOT")
HYZMAT_KYC_ROOT = Path(kyc_root) if kyc_root else None
if HYZMAT_KYC_LOCAL_STORAGE and (PRODUCTION or not kyc_root):
    raise ImproperlyConfigured("Local KYC requires a private directory and is limited to dev/test.")

communications_local_storage = os.getenv("HYZMAT_COMMUNICATIONS_LOCAL_STORAGE", "false").lower()
if communications_local_storage not in {"true", "false"}:
    raise ImproperlyConfigured("HYZMAT_COMMUNICATIONS_LOCAL_STORAGE must be true or false.")
HYZMAT_COMMUNICATIONS_LOCAL_STORAGE = communications_local_storage == "true"
if PRODUCTION and HYZMAT_COMMUNICATIONS_LOCAL_STORAGE:
    raise ImproperlyConfigured("Local order photo storage is limited to dev/test.")

jobs_cv_local_storage = os.getenv("HYZMAT_JOBS_CV_LOCAL_STORAGE", "false").lower()
if jobs_cv_local_storage not in {"true", "false"}:
    raise ImproperlyConfigured("HYZMAT_JOBS_CV_LOCAL_STORAGE must be true or false.")
HYZMAT_JOBS_CV_LOCAL_STORAGE = jobs_cv_local_storage == "true"
jobs_cv_root = os.getenv("HYZMAT_JOBS_CV_ROOT")
HYZMAT_JOBS_CV_ROOT = Path(jobs_cv_root) if jobs_cv_root else None
if HYZMAT_JOBS_CV_LOCAL_STORAGE and (
    PRODUCTION or HYZMAT_JOBS_CV_ROOT is None or not HYZMAT_JOBS_CV_ROOT.is_absolute()
):
    raise ImproperlyConfigured("Local CV storage requires a private absolute path in dev/test.")

HYZMAT_PUSH_BACKEND = os.getenv("HYZMAT_PUSH_BACKEND", "disabled")
push_directory = os.getenv("HYZMAT_PUSH_DIRECTORY")
HYZMAT_PUSH_DIRECTORY = Path(push_directory) if push_directory else None
if HYZMAT_PUSH_BACKEND not in {"disabled", "file"}:
    raise ImproperlyConfigured("HYZMAT_PUSH_BACKEND must name an implemented push backend.")
if HYZMAT_PUSH_BACKEND == "file" and (
    PRODUCTION or HYZMAT_PUSH_DIRECTORY is None or not HYZMAT_PUSH_DIRECTORY.is_absolute()
):
    raise ImproperlyConfigured("File push requires a private absolute path in dev/test.")
push_sms_fallback = os.getenv("HYZMAT_PUSH_SMS_FALLBACK", "false").lower()
if push_sms_fallback not in {"true", "false"}:
    raise ImproperlyConfigured("HYZMAT_PUSH_SMS_FALLBACK must be true or false.")
HYZMAT_PUSH_SMS_FALLBACK = push_sms_fallback == "true"
if HYZMAT_PUSH_SMS_FALLBACK and (
    PRODUCTION or HYZMAT_PUSH_BACKEND != "file" or HYZMAT_SMS_BACKEND != "file"
):
    raise ImproperlyConfigured("Test SMS fallback requires both private file transports.")

HYZMAT_CALL_TURN_URLS = tuple(
    value.strip() for value in os.getenv("HYZMAT_CALL_TURN_URLS", "").split(",") if value.strip()
)
HYZMAT_CALL_TURN_RELAY_NETWORKS = tuple(
    value.strip()
    for value in os.getenv("HYZMAT_CALL_TURN_RELAY_NETWORKS", "").split(",")
    if value.strip()
)
HYZMAT_CALL_TURN_SECRET = os.getenv("HYZMAT_CALL_TURN_SECRET", "")
HYZMAT_CALL_TURN_PROVIDER = os.getenv(
    "HYZMAT_CALL_TURN_PROVIDER", "hyzmat.calls.providers.SharedSecretTurnProvider"
)

case_evidence_local_storage = os.getenv("HYZMAT_CASE_EVIDENCE_LOCAL_STORAGE", "false").lower()
if case_evidence_local_storage not in {"true", "false"}:
    raise ImproperlyConfigured("HYZMAT_CASE_EVIDENCE_LOCAL_STORAGE must be true or false.")
HYZMAT_CASE_EVIDENCE_LOCAL_STORAGE = case_evidence_local_storage == "true"
if PRODUCTION and HYZMAT_CASE_EVIDENCE_LOCAL_STORAGE:
    raise ImproperlyConfigured("Local complaint evidence uploads are limited to dev/test.")
case_evidence_clamd_socket = os.getenv("HYZMAT_CASE_EVIDENCE_CLAMD_SOCKET")
HYZMAT_CASE_EVIDENCE_CLAMD_SOCKET = (
    Path(case_evidence_clamd_socket) if case_evidence_clamd_socket else None
)
private_files_clamd_socket = os.getenv("HYZMAT_PRIVATE_FILES_CLAMD_SOCKET")
HYZMAT_PRIVATE_FILES_CLAMD_SOCKET = (
    Path(private_files_clamd_socket) if private_files_clamd_socket else None
)
private_files_clamd_port = os.getenv("HYZMAT_PRIVATE_FILES_CLAMD_LOOPBACK_PORT")
HYZMAT_PRIVATE_FILES_CLAMD_LOOPBACK_PORT = (
    positive_integer("HYZMAT_PRIVATE_FILES_CLAMD_LOOPBACK_PORT", 3310)
    if private_files_clamd_port
    else None
)
if HYZMAT_PRIVATE_FILES_CLAMD_SOCKET and not HYZMAT_PRIVATE_FILES_CLAMD_SOCKET.is_absolute():
    raise ImproperlyConfigured("HYZMAT_PRIVATE_FILES_CLAMD_SOCKET must be an absolute path.")
if HYZMAT_PRIVATE_FILES_CLAMD_LOOPBACK_PORT is not None and (
    HYZMAT_PRIVATE_FILES_CLAMD_SOCKET or HYZMAT_PRIVATE_FILES_CLAMD_LOOPBACK_PORT > 65535
):
    raise ImproperlyConfigured("Configure one ClamAV socket or a valid loopback port.")
if HYZMAT_CASE_EVIDENCE_CLAMD_SOCKET and not HYZMAT_CASE_EVIDENCE_CLAMD_SOCKET.is_absolute():
    raise ImproperlyConfigured("HYZMAT_CASE_EVIDENCE_CLAMD_SOCKET must be an absolute path.")
HYZMAT_CASE_EVIDENCE_RETENTION_DAYS = positive_integer("HYZMAT_CASE_EVIDENCE_RETENTION_DAYS", 90)

HYZMAT_PAYMENT_BACKEND = os.getenv("HYZMAT_PAYMENT_BACKEND", "disabled")
HYZMAT_PAYMENT_TEST_SECRET = os.getenv("HYZMAT_PAYMENT_TEST_SECRET", "")
HYZMAT_PAYMENT_TEST_PAYEE = os.getenv("HYZMAT_PAYMENT_TEST_PAYEE", "").strip()
if HYZMAT_PAYMENT_BACKEND not in {"disabled", "test", "http"}:
    raise ImproperlyConfigured("HYZMAT_PAYMENT_BACKEND must name an implemented backend.")
if HYZMAT_PAYMENT_BACKEND == "test" and (
    PRODUCTION
    or len(HYZMAT_PAYMENT_TEST_SECRET) < 32
    or len(set(HYZMAT_PAYMENT_TEST_SECRET)) < 8
    or HYZMAT_PAYMENT_TEST_SECRET == SECRET_KEY
    or not 1 <= len(HYZMAT_PAYMENT_TEST_PAYEE) <= 128
):
    raise ImproperlyConfigured(
        "Test payments require dev/test, a separate secret and a test payee."
    )

HYZMAT_INSURANCE_BACKEND = os.getenv("HYZMAT_INSURANCE_BACKEND", "disabled")
if HYZMAT_INSURANCE_BACKEND not in {"disabled", "test"}:
    raise ImproperlyConfigured("HYZMAT_INSURANCE_BACKEND must name an implemented backend.")
if PRODUCTION and HYZMAT_INSURANCE_BACKEND == "test":
    raise ImproperlyConfigured("Test insurance is available in dev/test only.")

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["hyzmat.accounts.authentication.MobileBearerAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "UNAUTHENTICATED_USER": None,
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "hyzmat.core.errors.api_exception_handler",
}
SPECTACULAR_SETTINGS = {
    "TITLE": "Hyzmat Backend",
    "DESCRIPTION": "Stage 9 product and administrative API at /api/v1.",
    "VERSION": "0.11.0",
    "OAS_VERSION": "3.1.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "ENUM_NAME_OVERRIDES": {
        "CapabilityCodeEnum": "hyzmat.core.capabilities.CAPABILITY_CODES",
        "ReasonEnum": "hyzmat.core.capabilities.Reason",
        "LocaleEnum": ["ru", "tk"],
        "RegionKindEnum": "hyzmat.geo.models.RegionKind",
        "VerificationKindEnum": "hyzmat.executors.models.VerificationKind",
        "VerificationStateEnum": "hyzmat.executors.models.VerificationState",
        "SourceEnum": "hyzmat.case_evidence.models.EvidenceSource.values",
        "MeStatusEnum": ["ACTIVE", "SUSPENDED"],
        "OperationsStatusEnum": "hyzmat.core.admin_operations.OPERATIONS_STATUSES",
        "AdminOrderWorkflowEnum": ["HOME_SERVICE", "TAXI", "DELIVERY"],
        "AuditExportPurposeEnum": ["INCIDENT_REVIEW", "COMPLIANCE_REVIEW"],
        "PrivateAccessPurposeEnum": "hyzmat.access_control.access_reason.PURPOSES",
        "VerificationReviewActionEnum": ["START", "DECIDE", "REASSIGN"],
        "VerificationReceiptCommandEnum": ["start", "decide", "reassign"],
        "CommandEnum": "hyzmat.cases.models.CaseCommandType.values",
        "GrantRoleEnum": "hyzmat.access_control.models.Role",
        "RolesEnum": "hyzmat.access_control.models.Role.values",
        "DecisionEnum": ["APPROVED", "REJECTED", "NEEDS_INFORMATION"],
        "RequirementKindEnum": "hyzmat.catalog.models.RequirementKind",
        "CategoryProposalStatusEnum": "hyzmat.catalog.models.ProposalStatus",
        "AssignmentModeEnum": "hyzmat.catalog.models.AssignmentMode",
        "PricingModelEnum": "hyzmat.catalog.models.PricingModel",
        "WorkflowEnum": "hyzmat.catalog.models.Workflow",
        "NotificationTopicEnum": "hyzmat.notifications.models.EventTopic",
        "ChatMessageKindEnum": "hyzmat.communications.models.MessageKind",
        "OrderStatusEnum": "hyzmat.orders.models.OrderStatus",
        "ViewerRoleEnum": "hyzmat.orders.serializers.VIEWER_ROLES",
        "HomeServiceAssignmentModeEnum": "hyzmat.orders.serializers.ORDER_ASSIGNMENT_MODES",
        "AvailableActionsEnum": "hyzmat.orders.serializers.ORDER_ACTIONS",
        "AgreementKindEnum": "hyzmat.home_services.models.AgreementKind",
        "AgreementLineItemKindEnum": "hyzmat.home_services.models.LineItemKind",
        "PhaseEnum": "hyzmat.home_services.models.HomeServicePhase",
        "TaxiWorkflowEnum": "hyzmat.orders.serializers.TAXI_WORKFLOW",
        "TaxiAssignmentModeEnum": "hyzmat.orders.serializers.TAXI_ASSIGNMENT_MODES",
        "CreateTaxiOrderPricingModelEnum": "hyzmat.orders.serializers.TAXI_PRICING_MODELS",
        "TaxiOfferStatusEnum": "hyzmat.taxi.models.OfferStatus",
        "TaxiTrackingStatusEnum": "hyzmat.taxi_tracking.models.TrackingStatus",
        "DeliveryWorkflowEnum": "hyzmat.delivery.serializers.DELIVERY_WORKFLOW",
        "DeliveryPhaseEnum": "hyzmat.delivery.models.DeliveryPhase",
        "DeliveryOutcomeEnum": "hyzmat.delivery.models.DeliveryOutcome",
        "DeliveryAgreementKindEnum": "hyzmat.delivery.models.DeliveryAgreementKind",
        "DeliveryAvailableActionsEnum": "hyzmat.delivery.serializers.DELIVERY_ACTIONS",
        "DeliveryProofStageEnum": "hyzmat.delivery.proof_models.ProofStage",
        "DeliveryAlternativeReasonEnum": "hyzmat.delivery.proof_models.AlternativeReason",
        "DeliveryIncidentKindEnum": "hyzmat.delivery.models.DeliveryIncidentKind",
        "DeliveryPayerEnum": "hyzmat.delivery.models.DeliveryPayer",
        "AppointmentBookingStatusEnum": "hyzmat.appointments.booking_models.BookingStatus",
        "AppointmentWorkflowEnum": "hyzmat.orders.appointment_serializers.APPOINTMENT_WORKFLOW",
        "AppointmentProviderKindEnum": "hyzmat.appointments.models.ProviderKind",
        "AppointmentAvailableActionsEnum": "hyzmat.appointments.serializers.APPOINTMENT_ACTIONS",
        "JobApplicationStatusEnum": "hyzmat.jobs.application_models.JobApplicationStatus",
        "JobApplicationActorRoleEnum": "hyzmat.jobs.application_models.JobApplicationActorRole",
        "EmployerKindEnum": "hyzmat.jobs.vacancy_models.EmployerKind",
        "EmployerStatusEnum": "hyzmat.jobs.vacancy_models.EmployerStatus",
        "VacancyStatusEnum": "hyzmat.jobs.vacancy_models.VacancyStatus",
        "VacancyReportStatusEnum": "hyzmat.jobs.moderation_models.VacancyReportStatus",
        "ActionEnum": "hyzmat.jobs.moderation_models.ModerationAction",
        "VacancyInterventionActionEnum": "hyzmat.jobs.moderation.VACANCY_INTERVENTIONS",
        "CallStatusEnum": "hyzmat.calls.models.CallStatus.values",
        "CallReasonEnum": "hyzmat.calls.models.CallEndReason.values",
        "CallActionEnum": "hyzmat.calls.models.CallAction.values",
        "ComplaintReasonEnum": "hyzmat.cases.models.CaseReason.values",
        "ComplaintStatusEnum": "hyzmat.cases.models.CaseStatus.values",
        "CaseAppealStatusEnum": "hyzmat.cases.models.CaseAppealStatus.values",
        "EvidenceStatusEnum": "hyzmat.case_evidence.models.EvidenceStatus.values",
        "RestrictionSanctionEnum": "hyzmat.access_control.models.Sanction",
        "RestrictionIssueSanctionEnum": [
            "WARNING",
            "CATEGORY_PAUSE",
            "NEW_ORDERS_PAUSE",
            "TEMPORARY_ACCOUNT_RESTRICTION",
            "PERMANENT_RESTRICTION",
        ],
        "RestrictionAppealStatusEnum": "hyzmat.access_control.models.Appeal.Status",
        "RemedialVisitActionEnum": ["ACCEPT", "DECLINE", "CANCEL", "COMPLETE"],
        "SideEnum": "hyzmat.home_services.models.AgreementSide",
        "ReviewTextStateEnum": "hyzmat.reputation.models.ReviewTextState",
        "PlanCodeEnum": "hyzmat.billing.models.PlanCode.values",
        "PaidPlanCodeEnum": "hyzmat.billing.models.PAID_PLANS",
        "PlanVersionStatusEnum": "hyzmat.billing.models.PlanVersionStatus.values",
        "BillingPolicyStateEnum": "hyzmat.billing.models.PolicyState.values",
        "PaymentIntentStatusEnum": "hyzmat.payments.models.PaymentIntentStatus",
        "PaymentEventKindEnum": "hyzmat.payments.models.PaymentEventKind",
        "PaymentEventOutcomeEnum": "hyzmat.payments.models.PaymentEventOutcome",
        "InsuranceClaimStatusEnum": "hyzmat.insurance.models.ClaimStatus",
        "InsuranceCoverageStateEnum": "hyzmat.insurance.serializers.COVERAGE_STATES",
    },
    "POSTPROCESSING_HOOKS": [
        "drf_spectacular.hooks.postprocess_schema_enums",
        "hyzmat.core.openapi.add_common_headers",
    ],
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"json_message": {"format": "%(message)s"}},
    "handlers": {
        "json_stderr": {"class": "logging.StreamHandler", "formatter": "json_message"},
        "discard": {"class": "logging.NullHandler"},
    },
    "loggers": {
        "hyzmat": {"handlers": ["json_stderr"], "level": "INFO", "propagate": False},
        "django.request": {"handlers": ["discard"], "propagate": False},
        "django.security": {"handlers": ["discard"], "propagate": False},
    },
}


# Stage 10: geographic providers. Internal URLs never enter public app configuration.
configure_production(globals())
