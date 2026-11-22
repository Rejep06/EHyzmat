"""Commercial history and readiness without commercial enrollment or purchases."""

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Exists, OuterRef, Subquery
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from hyzmat.access_control.admin_scope import ADMIN_PAGE_PARAMETERS, paginate_admin
from hyzmat.access_control.authorization import has_permission
from hyzmat.access_control.models import Action, Role
from hyzmat.audit.services import record_sensitive_access
from hyzmat.core.errors import DomainError
from hyzmat.geo.http import versioned_response
from hyzmat.insurance.providers import test_mode as insurance_test_mode
from hyzmat.notifications.models import EventDelivery, EventTopic, OutboxEvent
from hyzmat.payments.providers import live_payments_available, test_payments_available

from . import policy
from .models import (
    CONFIG_ID,
    BillingPolicyVersion,
    JobBoardPolicyVersion,
    ManualAccessGrant,
    MigrationGraceGrant,
    PlanCode,
    PolicyState,
    SubscriptionPeriod,
    TransitionNotice,
    TrialGrant,
)
from .serializers import JobBoardPolicyDetails
from .views import ADMIN, ETAG, READ_ERRORS, OwnerBillingView

REASON = OpenApiParameter(
    "X-Access-Reason",
    str,
    OpenApiParameter.HEADER,
    required=True,
    description="Audited purpose, ASCII, 1–500 characters. Do not include personal data.",
)
SYNTHETIC = OpenApiParameter(
    "synthetic",
    bool,
    description="Only paid history in dev/test supports synthetic=true. Defaults to false.",
)
SOURCES = {
    "PAID": SubscriptionPeriod,
    "MANUAL": ManualAccessGrant,
    "TRIAL": TrialGrant,
    "MIGRATION_GRACE": MigrationGraceGrant,
}
SOURCE = OpenApiParameter(
    "source", str, enum=list(SOURCES), description="Kind of history to list. Defaults to PAID."
)
COMMANDS = (
    "ACTIVATE_SUBSCRIPTION_SALES",
    "ENFORCE_PAID_STANDARD",
    "ENABLE_CLIENT_PRO",
    "ENABLE_EXECUTOR_PRO",
    "ENABLE_PAID_JOBS",
    "ENABLE_INSURANCE_SALES",
)


class ReadinessCommand(serializers.Serializer):
    code = serializers.ChoiceField(choices=COMMANDS)
    requested_by_policy = serializers.BooleanField()
    has_permission = serializers.BooleanField()
    allowed = serializers.BooleanField()
    blockers = serializers.ListField(child=serializers.CharField())


class CommercialReadiness(serializers.Serializer):
    policy_id = serializers.UUIDField()
    policy_version = serializers.IntegerField()
    policy_state = serializers.ChoiceField(choices=PolicyState.choices)
    configuration_version = serializers.IntegerField()
    observed_at = serializers.DateTimeField()
    trial_days = serializers.IntegerField()
    grace_days = serializers.IntegerField()
    effective_sales_enabled = serializers.BooleanField()
    effective_paid_standard = serializers.BooleanField()
    effective_client_pro_catalog = serializers.BooleanField()
    effective_executor_pro_catalog = serializers.BooleanField()
    current_approved_plan_codes = serializers.ListField(
        child=serializers.ChoiceField(choices=PlanCode.values)
    )
    affected_user_kinds = serializers.ListField(
        child=serializers.ChoiceField(choices=("CLIENT", "EXECUTOR"))
    )
    preview_eligible_executors = serializers.IntegerField()
    checkout_approval_reference_present = serializers.BooleanField()
    contract_approval_verified = serializers.BooleanField()
    notification_approval_verified = serializers.BooleanField()
    responsible_approval_verified = serializers.BooleanField()
    provider_status = serializers.ChoiceField(choices=("UNKNOWN", "NOT_CONFIGURED", "TEST_ONLY"))
    insurance_provider_status = serializers.ChoiceField(choices=("NOT_CONFIGURED", "TEST_ONLY"))
    notification_plan = serializers.ChoiceField(choices=("NOT_APPROVED",))
    notifications_channel = serializers.ChoiceField(choices=("INBOX_OUTBOX",))
    external_delivery_verified = serializers.BooleanField()
    commands = ReadinessCommand(many=True)


class AccessPeriodRecord(serializers.Serializer):
    id = serializers.UUIDField()
    source = serializers.ChoiceField(choices=tuple(SOURCES))
    plan_code = serializers.ChoiceField(choices=PlanCode.values, allow_null=True)
    plan_version_id = serializers.UUIDField(allow_null=True)
    plan_version_number = serializers.IntegerField(allow_null=True)
    policy_id = serializers.UUIDField(allow_null=True)
    entitlement_version = serializers.IntegerField(allow_null=True)
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    revoked_at = serializers.DateTimeField(allow_null=True)
    state = serializers.ChoiceField(choices=("SCHEDULED", "ACTIVE_INTERVAL", "ENDED", "REVOKED"))
    synthetic = serializers.BooleanField()


class AccessPeriodRecordPage(serializers.Serializer):
    results = AccessPeriodRecord(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class TransitionNoticeRecord(serializers.Serializer):
    id = serializers.UUIDField()
    policy_id = serializers.UUIDField()
    policy_state = serializers.ChoiceField(source="policy.state", choices=PolicyState.choices)
    latest_event_at = serializers.DateTimeField(allow_null=True)
    inbox_published_at = serializers.DateTimeField(allow_null=True)
    state = serializers.ChoiceField(choices=("QUEUED", "INBOX_AVAILABLE", "LEGACY_UNTRACKED"))
    external_delivery_verified = serializers.BooleanField()


class TransitionNoticeRecordPage(serializers.Serializer):
    results = TransitionNoticeRecord(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class JobBoardHistory(serializers.Serializer):
    results = JobBoardPolicyDetails(many=True)
    next_cursor = serializers.CharField(allow_null=True)


def _private(response):
    response["Cache-Control"] = "private, no-store"
    return response


def _requires_reason(request):
    reason = request.headers.get("X-Access-Reason", "").strip()
    if not reason.isascii() or not 1 <= len(reason) <= 500 or not reason.isprintable():
        raise DomainError("BAD_REQUEST", "Укажите основание доступа до 500 символов ASCII.")
    return reason


def _audit(request, reason, resource, target_id):
    record_sensitive_access(
        request,
        "billing.history.read",
        resource,
        target_id,
        reason=reason,
        case_id=target_id,
    )


def _blocked_command(code, requested, permitted, extra=()):
    blockers = ["FREE_LAUNCH_POLICY", *extra]
    if not permitted:
        blockers.append("PERMISSION_REQUIRED")
    return {
        "code": code,
        "requested_by_policy": requested,
        "has_permission": permitted,
        "allowed": False,
        "blockers": blockers,
    }


def _readiness(request, row):
    cfg = policy.configuration()
    now = timezone.now()
    effective = policy._flags(cfg)
    active_prices = list(policy.current_versions(now).values_list("plan_id", flat=True))
    has_config = has_permission(request.user, Action.BILLING_CONFIGURE, roles=(Role.SUPER_ADMIN,))
    has_insurance = has_permission(
        request.user, Action.INSURANCE_CONFIGURE, roles=(Role.SUPER_ADMIN,)
    )
    prerequisites = [
        "TERMS_APPROVAL_NOT_VERIFIED",
        "NOTIFICATION_PLAN_NOT_APPROVED",
        "RESPONSIBLE_APPROVAL_NOT_VERIFIED",
        "PAYMENT_PROVIDER_NOT_VERIFIED",
    ]
    if not row.checkout_approval_reference:
        prerequisites.append("CHECKOUT_APPROVAL_REFERENCE_REQUIRED")
    if live_payments_available():
        provider = "UNKNOWN"
    else:
        provider = "TEST_ONLY" if test_payments_available() else "NOT_CONFIGURED"
    eligible = policy._eligible_user_ids(now).count() if row.executor_paid_access_enforced else 0
    affected = []
    if row.client_pro_catalog_enabled:
        affected.append("CLIENT")
    if row.executor_paid_access_enforced or row.executor_pro_catalog_enabled:
        affected.append("EXECUTOR")
    commands = []
    paid_fields = (
        (
            "ACTIVATE_SUBSCRIPTION_SALES",
            row.platform_subscription_sales_enabled,
            PlanCode.EXECUTOR_STANDARD,
        ),
        ("ENFORCE_PAID_STANDARD", row.executor_paid_access_enforced, PlanCode.EXECUTOR_STANDARD),
        ("ENABLE_CLIENT_PRO", row.client_pro_catalog_enabled, PlanCode.CLIENT_PRO),
        ("ENABLE_EXECUTOR_PRO", row.executor_pro_catalog_enabled, PlanCode.EXECUTOR_PRO),
    )
    for code, requested, plan in paid_fields:
        price_blockers = [] if plan in active_prices else ["APPROVED_PRICE_REQUIRED"]
        commands.append(
            _blocked_command(code, requested, has_config, prerequisites + price_blockers)
        )
    commands.append(
        _blocked_command("ENABLE_PAID_JOBS", False, has_config, ["JOB_POLICY_RESERVED"])
    )
    commands.append(
        _blocked_command(
            "ENABLE_INSURANCE_SALES",
            False,
            has_insurance,
            ["INSURER_NOT_VERIFIED", "INSURANCE_TERMS_NOT_APPROVED"],
        )
    )
    return {
        "policy_id": row.pk,
        "policy_version": row.version,
        "policy_state": row.state,
        "configuration_version": cfg.version,
        "observed_at": now,
        "trial_days": cfg.trial_days,
        "grace_days": cfg.grace_days,
        "effective_sales_enabled": effective["platform_subscription_sales_enabled"],
        "effective_paid_standard": effective["executor_paid_access_enforced"],
        "effective_client_pro_catalog": effective["client_pro_catalog_enabled"],
        "effective_executor_pro_catalog": effective["executor_pro_catalog_enabled"],
        "current_approved_plan_codes": active_prices,
        "affected_user_kinds": affected,
        "preview_eligible_executors": eligible,
        "checkout_approval_reference_present": bool(row.checkout_approval_reference),
        "contract_approval_verified": False,
        "notification_approval_verified": False,
        "responsible_approval_verified": False,
        "provider_status": provider,
        "insurance_provider_status": "TEST_ONLY" if insurance_test_mode() else "NOT_CONFIGURED",
        "notification_plan": "NOT_APPROVED",
        "notifications_channel": "INBOX_OUTBOX",
        "external_delivery_verified": False,
        "commands": commands,
    }


def _period_queryset(source, user_id, synthetic):
    if source == "MANUAL":
        return ManualAccessGrant.objects.filter(entitlement__user_id=user_id).select_related(
            "entitlement"
        )
    queryset = SOURCES[source].objects.filter(user_id=user_id)
    if source == "PAID":
        queryset = queryset.filter(is_test=synthetic).select_related("plan_version")
        if synthetic and settings.ENVIRONMENT not in {"development", "test"}:
            return queryset.none()
    return queryset


def _period_data(row, source, now):
    period = row.entitlement if source == "MANUAL" else row
    revoked_at = getattr(period, "revoked_at", None)
    if revoked_at and revoked_at <= now:
        state = "REVOKED"
    elif now < period.starts_at:
        state = "SCHEDULED"
    elif now < period.ends_at:
        state = "ACTIVE_INTERVAL"
    else:
        state = "ENDED"
    return {
        "id": row.pk,
        "source": source,
        "plan_code": row.plan_version.plan_id
        if source == "PAID"
        else getattr(period, "plan_id", None),
        "plan_version_id": getattr(row, "plan_version_id", None),
        "plan_version_number": row.plan_version.number if source == "PAID" else None,
        "policy_id": getattr(row, "policy_id", None),
        "entitlement_version": period.version if source == "MANUAL" else None,
        "starts_at": period.starts_at,
        "ends_at": period.ends_at,
        "revoked_at": revoked_at,
        "state": state,
        "synthetic": getattr(period, "is_test", False),
    }


def _notices(user_id):
    delivery = EventDelivery.objects.filter(event_id=OuterRef("pk"), recipient_id=user_id)
    event = (
        OutboxEvent.objects.filter(
            topic=EventTopic.ENTITLEMENTS_CHANGED,
            entity_id=user_id,
            correlation_id=OuterRef("policy_id"),
        )
        .annotate(in_inbox=Exists(delivery))
        .order_by("-occurred_at", "-id")
    )
    return (
        TransitionNotice.objects.filter(user_id=user_id)
        .select_related("policy")
        .annotate(
            latest_event_at=Subquery(event.values("occurred_at")[:1]),
            inbox_published_at=Subquery(event.values("published_at")[:1]),
            in_inbox=Subquery(event.values("in_inbox")[:1]),
        )
    )


def _notice_data(notice):
    inbox_published_at = notice.inbox_published_at if notice.in_inbox else None
    state = "LEGACY_UNTRACKED"
    if notice.latest_event_at:
        state = "INBOX_AVAILABLE" if inbox_published_at is not None else "QUEUED"
    return {
        "id": notice.pk,
        "policy": notice.policy,
        "policy_id": notice.policy_id,
        "latest_event_at": notice.latest_event_at,
        "inbox_published_at": inbox_published_at,
        "state": state,
        "external_delivery_verified": False,
    }


class AdminBillingCommercialReadiness(OwnerBillingView):
    @extend_schema(
        operation_id="getAdminCommercialReadiness",
        tags=ADMIN,
        parameters=[ETAG],
        responses={200: CommercialReadiness, **READ_ERRORS},
        description="Read-only current prerequisites. No commercial commands are enabled.",
    )
    def get(self, request, policy_id):
        row = get_object_or_404(BillingPolicyVersion, pk=policy_id)
        result = CommercialReadiness(_readiness(request, row)).data
        return _private(versioned_response(result, row.version))


class AdminBillingAccessHistory(OwnerBillingView):
    permission = Action.BILLING_HISTORY_READ

    @extend_schema(
        operation_id="listAdminBillingAccessPeriods",
        tags=ADMIN,
        parameters=[*ADMIN_PAGE_PARAMETERS, SOURCE, SYNTHETIC, REASON],
        responses={200: AccessPeriodRecordPage, **READ_ERRORS},
    )
    @transaction.atomic
    def get(self, request, user_id):
        reason = _requires_reason(request)
        source = request.query_params.get("source", "PAID")
        synthetic = request.query_params.get("synthetic", "false")
        if (
            source not in SOURCES
            or synthetic not in {"true", "false"}
            or (synthetic == "true" and source != "PAID")
        ):
            raise DomainError("BAD_REQUEST", "Некорректный источник истории или режим synthetic.")
        get_object_or_404(get_user_model().objects.only("pk"), pk=user_id)
        queryset = _period_queryset(source, user_id, synthetic == "true")
        rows, cursor = paginate_admin(request, queryset, ordering=("-id",))
        now = timezone.now()
        result = AccessPeriodRecord(
            [_period_data(row, source, now) for row in rows], many=True
        ).data
        _audit(request, reason, "BillingAccessHistory", user_id)
        return _private(Response({"results": result, "next_cursor": cursor}))


class AdminBillingTransitionNotices(OwnerBillingView):
    permission = Action.BILLING_HISTORY_READ

    @extend_schema(
        operation_id="listAdminBillingTransitionNotices",
        tags=ADMIN,
        parameters=[*ADMIN_PAGE_PARAMETERS, REASON],
        responses={200: TransitionNoticeRecordPage, **READ_ERRORS},
    )
    @transaction.atomic
    def get(self, request, user_id):
        reason = _requires_reason(request)
        get_object_or_404(get_user_model().objects.only("pk"), pk=user_id)
        rows, cursor = paginate_admin(request, _notices(user_id), ordering=("-id",))
        result = TransitionNoticeRecord([_notice_data(row) for row in rows], many=True).data
        _audit(request, reason, "BillingTransitionNotices", user_id)
        return _private(Response({"results": result, "next_cursor": cursor}))


class AdminJobBoardPolicyHistory(OwnerBillingView):
    @extend_schema(
        operation_id="listAdminJobBoardMonetizationPolicies",
        tags=ADMIN,
        responses={200: JobBoardHistory, **READ_ERRORS},
        description="Returns the persisted free-only baseline; Stage 9 has no paid jobs "
        "or previous policy revisions to invent.",
    )
    def get(self, request):
        row = JobBoardPolicyVersion.objects.filter(pk=CONFIG_ID).first()
        return _private(
            Response(
                {
                    "results": JobBoardPolicyDetails([row] if row else [], many=True).data,
                    "next_cursor": None,
                }
            )
        )
