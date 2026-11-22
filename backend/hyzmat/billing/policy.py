from datetime import timedelta
from itertools import batched

from django.db import transaction
from django.db.models import Max
from django.shortcuts import get_object_or_404
from django.utils import timezone

from hyzmat.audit.services import record_event
from hyzmat.core.errors import DomainError

from .commands import expect_version
from .entitlements import entitlement_events
from .models import (
    CONFIG_ID,
    BillingConfiguration,
    BillingPolicyVersion,
    MigrationGraceGrant,
    Plan,
    PlanCode,
    PlanVersion,
    PlanVersionStatus,
    PolicyState,
    TransitionNotice,
)

CATALOG_FLAGS = {
    PlanCode.CLIENT_PRO: "client_pro_catalog_enabled",
    PlanCode.EXECUTOR_PRO: "executor_pro_catalog_enabled",
}
TRANSITION_BATCH_SIZE = 500


def configuration(*, lock=False):
    if lock:
        row, _ = BillingConfiguration.objects.select_for_update().get_or_create(pk=CONFIG_ID)
        return row
    return BillingConfiguration.objects.select_related("active_policy").filter(
        pk=CONFIG_ID
    ).first() or BillingConfiguration(pk=CONFIG_ID)


def _current(cfg):
    policy = cfg.active_policy
    return policy if policy and policy.state == PolicyState.ACTIVE else None


def enforcement_enabled(policy=None):
    if policy is None:
        policy = _current(configuration())
    return bool(
        policy and policy.state == PolicyState.ACTIVE and policy.executor_paid_access_enforced
    )


def _flags(cfg):
    from hyzmat.payments.providers import live_payments_available

    current = _current(cfg)
    live_checkout = live_payments_available()
    return {
        "platform_subscription_sales_enabled": bool(
            current
            and current.platform_subscription_sales_enabled
            and not cfg.sales_paused
            and live_checkout
        ),
        "executor_paid_access_enforced": enforcement_enabled(current) if current else False,
        "client_pro_catalog_enabled": live_checkout and cfg.client_pro_catalog_enabled,
        "executor_pro_catalog_enabled": live_checkout and cfg.executor_pro_catalog_enabled,
        "paid_priority_matching_enabled": False,
        "job_paid_postings_enforced": False,
        "job_paid_promotions_enabled": False,
    }


def effective_flags():
    return _flags(configuration())


def current_versions(now=None):
    return (
        PlanVersion.objects.filter(
            status=PlanVersionStatus.APPROVED, effective_at__lte=now or timezone.now()
        )
        .order_by("plan_id", "-effective_at", "-number")
        .distinct("plan_id")
    )


def current_version(plan_code, now=None):
    return current_versions(now).filter(plan_id=plan_code).first()


def _purchasable_code(code, flags):
    if code == PlanCode.EXECUTOR_STANDARD:
        return True
    return code in CATALOG_FLAGS and flags[CATALOG_FLAGS[code]]


def purchase_available():
    from hyzmat.payments.providers import live_payments_available

    if not live_payments_available():
        return False
    flags = effective_flags()
    if not flags["platform_subscription_sales_enabled"]:
        return False
    return any(_purchasable_code(row.plan_id, flags) for row in current_versions())


def purchase_version(plan_version_id, now=None, *, for_test=False):
    from hyzmat.payments.providers import live_payments_available, test_payments_available

    now = now or timezone.now()
    if for_test:
        if not test_payments_available():
            raise _provider_unavailable()
    else:
        flags = effective_flags()
        if not flags["platform_subscription_sales_enabled"] or not live_payments_available():
            raise _provider_unavailable()
    version = get_object_or_404(PlanVersion, pk=plan_version_id)
    current = current_version(version.plan_id, now)
    if current is None or current.pk != version.pk:
        raise _transition("Доступна только текущая утверждённая версия тарифа.")
    if not for_test and not _purchasable_code(current.plan_id, flags):
        raise _transition("Тариф сейчас скрыт из каталога продаж.")
    return current


def visible_plans():
    from hyzmat.payments.providers import live_payments_available

    flags = effective_flags()
    current = {item.plan_id: item for item in current_versions()}
    sales = flags["platform_subscription_sales_enabled"] and live_payments_available()
    return [
        {
            "code": code,
            "current_version": current.get(code),
            "purchase_available": bool(
                sales and code in current and _purchasable_code(code, flags)
            ),
        }
        for code in PlanCode.values
        if code not in CATALOG_FLAGS or flags[CATALOG_FLAGS[code]]
    ]


def _transition(message):
    return DomainError("INVALID_TRANSITION", message, status_code=409)


def _provider_unavailable():
    return DomainError(
        "PROVIDER_UNAVAILABLE", "Канал покупки подписки недоступен.", status_code=503
    )


def _check_gate(policy, at):
    from hyzmat.payments.providers import live_payments_available

    sales = policy.platform_subscription_sales_enabled
    if policy.executor_paid_access_enforced and not sales:
        raise _transition("Перед включением платного доступа необходимы доступные продажи.")
    if not sales:
        if (
            policy.client_pro_catalog_enabled or policy.executor_pro_catalog_enabled
        ) and not live_payments_available():
            raise _provider_unavailable()
        return
    if not policy.checkout_approval_reference:
        raise _transition("Укажите основание утверждённого канала покупки и продления.")
    if policy.executor_paid_access_enforced:
        if current_version(PlanCode.EXECUTOR_STANDARD, at) is None:
            raise _transition("На дату активации нужен утверждённый тариф Standard.")
    elif not any(
        _purchasable_code(
            version.plan_id,
            {flag: getattr(policy, flag) for flag in CATALOG_FLAGS.values()},
        )
        for version in current_versions(at)
    ):
        raise _transition("На дату активации нужен доступный утверждённый тариф.")
    if not live_payments_available():
        raise _provider_unavailable()


def _eligible_user_ids(now):
    from hyzmat.executors.models import ExecutorService
    from hyzmat.executors.services import _eligible_services

    return (
        _eligible_services(
            ExecutorService.objects.filter(
                is_active=True, profile__first_service_activated_at__lte=now
            ),
            now=now,
        )
        .values_list("profile__user_id", flat=True)
        .order_by("profile__user_id")
        .distinct()
    )


def _notify(policy, user_ids, *, actor_id=None):
    existing = set(
        TransitionNotice.objects.filter(policy=policy, user_id__in=user_ids).values_list(
            "user_id", flat=True
        )
    )
    recipients = sorted(set(user_ids) - existing)
    TransitionNotice.objects.bulk_create(
        [TransitionNotice(policy=policy, user_id=user_id) for user_id in recipients]
    )
    entitlement_events(recipients, actor_id=actor_id, correlation_id=policy.pk)


def _participant_batches(queryset):
    return batched(queryset.iterator(chunk_size=TRANSITION_BATCH_SIZE), TRANSITION_BATCH_SIZE)


def create_plan_version(*, plan_code, price_minor, duration_days):
    configuration(lock=True)
    plan, _ = Plan.objects.get_or_create(code=plan_code)
    previous = plan.versions.aggregate(latest=Max("number"))["latest"] or 0
    return PlanVersion.objects.create(
        plan=plan, price_minor=price_minor, duration_days=duration_days, number=previous + 1
    )


def approve_plan_version(actor, version_id, *, expected_version, effective_at):
    configuration(lock=True)
    version = get_object_or_404(PlanVersion.objects.select_for_update(), pk=version_id)
    expect_version(version.version, expected_version)
    if version.status != PlanVersionStatus.DRAFT:
        raise _transition("Версия тарифа уже утверждена.")
    now = timezone.now()
    version.status = PlanVersionStatus.APPROVED
    version.approved_by = actor
    version.approved_at = now
    version.effective_at = max(now, effective_at) if effective_at else now
    version.version += 1
    version.save(update_fields=["status", "approved_by", "approved_at", "effective_at", "version"])
    return version


def _policy_for_transition(policy_id, expected_version, states):
    policy = get_object_or_404(BillingPolicyVersion.objects.select_for_update(), pk=policy_id)
    expect_version(policy.version, expected_version)
    if policy.state not in states:
        raise _transition("Команда недоступна для текущего состояния политики.")
    return policy


def preview(policy_id, *, expected_version):
    configuration(lock=True)
    policy = _policy_for_transition(
        policy_id, expected_version, (PolicyState.DRAFT, PolicyState.PREVIEWED)
    )
    now = timezone.now()
    policy.preview_at = now
    policy.preview_affected = (
        _eligible_user_ids(now).count() if policy.executor_paid_access_enforced else 0
    )
    policy.state = PolicyState.PREVIEWED
    policy.version += 1
    policy.save(update_fields=["preview_at", "preview_affected", "state", "version"])
    return policy


def schedule(actor, policy_id, *, expected_version, scheduled_for):
    configuration(lock=True)
    policy = _policy_for_transition(policy_id, expected_version, (PolicyState.PREVIEWED,))
    now = timezone.now()
    if scheduled_for <= now:
        raise DomainError("BAD_REQUEST", "Укажите будущую дату активации.")
    if BillingPolicyVersion.objects.filter(state=PolicyState.SCHEDULED).exists():
        raise _transition("Другая политика уже запланирована.")
    _check_gate(policy, scheduled_for)
    if policy.executor_paid_access_enforced:
        for participants in _participant_batches(_eligible_user_ids(now)):
            _notify(policy, participants, actor_id=actor.pk)
    policy.scheduled_for = scheduled_for
    policy.state = PolicyState.SCHEDULED
    policy.version += 1
    policy.save(update_fields=["scheduled_for", "state", "version"])
    return policy


def _finish(policy, state, now, *, failure_code=""):
    policy.state = state
    policy.finished_at = now
    policy.failure_code = failure_code
    policy.version += 1
    policy.save(update_fields=["state", "finished_at", "failure_code", "version"])


def _policy_notice_updates(policy):
    users = TransitionNotice.objects.filter(policy=policy).order_by("user_id")
    for participants in _participant_batches(users.values_list("user_id", flat=True)):
        entitlement_events(participants, correlation_id=policy.pk)


@transaction.atomic
def advance_scheduled(now=None):
    now = now or timezone.now()
    due = BillingPolicyVersion.objects.filter(state=PolicyState.SCHEDULED, scheduled_for__lte=now)
    if not due.exists():
        return 0
    cfg = configuration(lock=True)
    policy = due.select_for_update().first()
    if policy is None:
        return 0
    try:
        _check_gate(policy, now)
    except DomainError as error:
        _finish(policy, PolicyState.BLOCKED, now, failure_code=error.error_code)
        _policy_notice_updates(policy)
        record_event("billing.policy.blocked", "BillingPolicyVersion", policy.pk)
        return 1

    previous = _current(cfg)
    if previous is not None:
        _finish(previous, PolicyState.REVERTED, now)
    if policy.executor_paid_access_enforced:
        first_transition = cfg.first_enforcement_at is None
        ends_at = now + timedelta(days=cfg.grace_days)
        for participants in _participant_batches(_eligible_user_ids(now)):
            _notify(policy, participants)
            if first_transition:
                MigrationGraceGrant.objects.bulk_create(
                    [
                        MigrationGraceGrant(
                            user_id=user_id, policy=policy, starts_at=now, ends_at=ends_at
                        )
                        for user_id in participants
                    ],
                    ignore_conflicts=True,
                )
        if first_transition:
            cfg.first_enforcement_at = now
    policy.state = PolicyState.ACTIVE
    policy.activated_at = now
    policy.version += 1
    policy.save(update_fields=["state", "activated_at", "version"])
    cfg.active_policy = policy
    cfg.client_pro_catalog_enabled = policy.client_pro_catalog_enabled
    cfg.executor_pro_catalog_enabled = policy.executor_pro_catalog_enabled
    cfg.sales_paused = False
    cfg.version += 1
    cfg.save()
    _policy_notice_updates(policy)
    record_event("billing.policy.activated", "BillingPolicyVersion", policy.pk)
    return 1


def update_configuration(*, expected_version, changes):
    cfg = configuration(lock=True)
    expect_version(cfg.version, expected_version)
    if not changes or set(changes) - {"trial_days", "grace_days", "sales_paused"}:
        raise DomainError("BAD_REQUEST", "Укажите параметры для изменения.")
    if changes.get("sales_paused") is False and cfg.sales_paused:
        policy = _current(cfg)
        if policy is not None:
            _check_gate(policy, timezone.now())
    for key, value in changes.items():
        setattr(cfg, key, value)
    cfg.version += 1
    cfg.save(update_fields=[*changes, "version"])
    return cfg


def activate_free_mode(*, expected_version):
    cfg = configuration(lock=True)
    expect_version(cfg.version, expected_version)
    now = timezone.now()
    pending = (
        BillingPolicyVersion.objects.select_for_update().filter(state=PolicyState.SCHEDULED).first()
    )
    if pending is not None:
        _finish(pending, PolicyState.CANCELLED, now)
        _policy_notice_updates(pending)
    current = _current(cfg)
    if current is not None:
        _finish(current, PolicyState.REVERTED, now)
        _policy_notice_updates(current)
    cfg.active_policy = None
    cfg.sales_paused = True
    cfg.version += 1
    cfg.save(update_fields=["active_policy", "sales_paused", "version"])
    return cfg
