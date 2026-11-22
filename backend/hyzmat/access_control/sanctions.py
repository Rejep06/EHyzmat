from datetime import timedelta

from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.accounts.models import User
from hyzmat.audit.services import record_admin_action, record_event
from hyzmat.catalog.models import Workflow
from hyzmat.core.errors import DomainError
from hyzmat.notifications.events import enqueue_event
from hyzmat.orders.commands import _command_lock
from hyzmat.orders.models import Order, OrderAssignment, OrderStatus

from .authorization import (
    has_active_staff_grant,
    has_permission,
    require_permission,
    scoped_queryset,
)
from .grants import _command_hash
from .models import (
    ACCOUNT_SANCTIONS,
    Action,
    Appeal,
    Restriction,
    RestrictionCommand,
    RestrictionKind,
    Role,
    RoleGrant,
    Sanction,
    Scope,
)
from .sanction_policy import (
    ADMIN_RESTRICTION_ROLES,
    APPEAL_REVIEW_ROLES,
    MAX_APPEAL_DAYS,
    blocked_by_sanction,
)

ISSUE = Action.RESTRICTIONS_MANAGE
REVIEW = Action.RESTRICTION_APPEALS_REVIEW
OWNER_ROLE = {Role.SUPER_ADMIN}
MAX_TEMPORARY_DAYS = 180


def _forbidden():
    return DomainError("FORBIDDEN_SCOPE", "Недостаточно полномочий.", status_code=403)


def _invalid_transition():
    return DomainError(
        "INVALID_TRANSITION", "Действие недоступно в текущем состоянии.", status_code=409
    )


def _expect_version(obj, expected_version):
    if obj.version != expected_version:
        raise DomainError(
            "STALE_VERSION",
            "Версия объекта изменилась.",
            status_code=412,
            fields={"version": obj.version},
        )


def _command(actor, operation, key, data):
    _command_lock("access.restrictions.command", actor.pk, operation, key)
    digest = _command_hash(data)
    previous = RestrictionCommand.objects.filter(actor=actor, operation=operation, key=key).first()
    if previous is not None and previous.request_hash != digest:
        raise DomainError(
            "IDEMPOTENCY_CONFLICT", "Ключ уже использован с другими данными.", status_code=409
        )
    return previous, digest


def _remember(actor, operation, key, digest, restriction, *, appeal=None):
    RestrictionCommand.objects.create(
        actor=actor,
        operation=operation,
        key=key,
        request_hash=digest,
        restriction=restriction,
        appeal=appeal,
    )


def _notify(restriction, actor):
    enqueue_event(
        "restriction.updated",
        entity_id=restriction.pk,
        entity_version=restriction.version,
        recipients=[restriction.user_id],
        actor_id=actor.pk,
    )


def _update_restriction(restriction, actor, *, revoke=False):
    fields = ["version"]
    restriction.version += 1
    if revoke and restriction.revoked_at is None:
        restriction.revoked_at = timezone.now()
        restriction.revoked_by = actor
        fields.extend(("revoked_at", "revoked_by"))
    restriction.save(update_fields=fields)
    _notify(restriction, actor)


def _base_restrictions():
    return Restriction.objects.filter(kind=RestrictionKind.SANCTION).select_related("scope")


def own_restrictions(actor):
    return _base_restrictions().filter(user=actor)


def admin_restrictions(actor, *, action=ISSUE):
    roles = ADMIN_RESTRICTION_ROLES if action == ISSUE else APPEAL_REVIEW_ROLES
    queryset = scoped_queryset(
        _base_restrictions(),
        actor,
        action,
        region_field="scope__region_id",
        category_field="scope__category_id",
        roles=roles,
    )
    # Job Board grants are independent from category management permissions.
    job_roles = roles - {Role.CATEGORY_MANAGER}
    job_queryset = scoped_queryset(
        queryset.filter(jobs_scope=True),
        actor,
        action,
        region_field="scope__region_id",
        roles=job_roles,
    )
    return queryset.filter(Q(jobs_scope=False) | Q(pk__in=job_queryset.values("pk")))


def _restriction(queryset, restriction_id, *, lock=False):
    if lock:
        queryset = queryset.select_for_update(of=("self",), no_key=True)
    restriction = queryset.filter(pk=restriction_id).first()
    if restriction is None:
        raise NotFound()
    return restriction


def _authorized_scope(actor, complaint, sanction):
    from hyzmat.cases.models import CasePriority, CaseTarget

    jobs_scope = complaint.target_type in {CaseTarget.VACANCY, CaseTarget.JOB_APPLICATION}
    if sanction in ACCOUNT_SANCTIONS:
        require_permission(actor, ISSUE, roles=OWNER_ROLE)
        if jobs_scope and complaint.priority != CasePriority.SAFETY:
            raise DomainError("BAD_REQUEST", "Укажите дело Jobs с приоритетом безопасности.")
        scope_values = None
    else:
        scope_values = {
            "region_id": complaint.region_id,
            "category_id": None if jobs_scope else complaint.category_id,
        }
        roles = ADMIN_RESTRICTION_ROLES - ({Role.CATEGORY_MANAGER} if jobs_scope else set())
        require_permission(actor, ISSUE, roles=roles, **scope_values)
        if sanction == Sanction.CATEGORY_PAUSE and not (jobs_scope or complaint.category_id):
            raise DomainError("BAD_REQUEST", "Для ограничения категории нужна категория дела.")
        if sanction == Sanction.NEW_ORDERS_PAUSE and not any(scope_values.values()):
            require_permission(actor, ISSUE, roles=OWNER_ROLE)
    return scope_values, jobs_scope


def _require_eligible_case(complaint):
    from hyzmat.cases.models import CaseStatus

    if complaint.dispute.status not in (
        CaseStatus.IN_REVIEW,
        CaseStatus.RESOLUTION_PROPOSED,
        CaseStatus.RESOLVED,
    ):
        raise _invalid_transition()
    if complaint.reported_user_id is None:
        raise DomainError("BAD_REQUEST", "Для ограничения нужна установленная сторона дела.")


def _require_eligible_target(actor, target):
    if (
        target.pk == actor.pk
        or RoleGrant.objects.filter(user=target, role=Role.SUPER_ADMIN).exists()
        or (has_active_staff_grant(target) and not has_permission(actor, ISSUE, roles=OWNER_ROLE))
    ):
        raise _forbidden()


def _require_valid_expiry(sanction, expires_at, now):
    if sanction == Sanction.PERMANENT_RESTRICTION:
        if expires_at is not None:
            raise DomainError("BAD_REQUEST", "Постоянное ограничение не имеет даты окончания.")
    elif expires_at is None or not now < expires_at <= now + timedelta(days=MAX_TEMPORARY_DAYS):
        raise DomainError("BAD_REQUEST", "Укажите окончание в пределах следующих 180 дней.")


def _case_eligibility(request, data, expected_version, *, replayed=False):
    from hyzmat.case_evidence.services import admin_evidence
    from hyzmat.cases.services import get_assigned_complaint

    complaint = get_assigned_complaint(
        request.user, data["case_id"], action=ISSUE, lock=not replayed
    )
    scope_values, jobs_scope = _authorized_scope(request.user, complaint, data["sanction"])
    if replayed:
        return complaint, scope_values, jobs_scope

    _expect_version(complaint.dispute, expected_version)
    _require_eligible_case(complaint)
    evidence = (
        admin_evidence(complaint.pk)
        .select_for_update(of=("self",), no_key=True)
        .filter(pk=data["evidence_id"])
        .only("pk")
        .first()
    )
    if evidence is None:
        raise DomainError("BAD_REQUEST", "Укажите действующее доказательство из этого дела.")
    return complaint, scope_values, jobs_scope


ORDER_ACCESS_ACTIONS = frozenset(
    {
        "orders.create",
        "executor.orders.accept",
        "executor.standard.access",
        "executor.service.apply",
        "executor.service.activate",
        "executor.verify.submit",
    }
)
JOBS_ACCESS_ACTIONS = frozenset(
    {
        "jobs.vacancies.manage",
        "jobs.vacancies.publish",
        "jobs.applications.apply",
        "jobs.applications.read",
        "jobs.applications.withdraw",
        "jobs.vacancies.report",
    }
)
WORKFLOW_ACCESS_ACTIONS = {
    Workflow.TAXI: ORDER_ACCESS_ACTIONS | {"taxi.location.read", "taxi.location.write"},
    Workflow.DELIVERY: ORDER_ACCESS_ACTIONS
    | {"delivery.contact", "delivery.incident", "delivery.transit", "delivery.proofs.submit"},
    Workflow.HOME_SERVICE: ORDER_ACCESS_ACTIONS | {"remedial.accept"},
    Workflow.APPOINTMENT: ORDER_ACCESS_ACTIONS
    | {"appointments.manage", "appointments.read", "appointments.cancel", "appointments.complete"},
    "JOBS": JOBS_ACCESS_ACTIONS,
}


def _active_orders(actor, target_id, scope):
    assignment = OrderAssignment.objects.filter(
        order_id=OuterRef("pk"), executor_id=target_id, released_at__isnull=True
    )
    rows = Order.objects.filter(
        Q(client_id=target_id)
        | Q(Exists(assignment))
        | Q(appointment__resource__executor_id=target_id)
        | Q(appointment__service__branch__provider__owner_id=target_id)
    ).exclude(
        status__in={
            OrderStatus.DRAFT,
            OrderStatus.COMPLETED,
            OrderStatus.CANCELLED,
            OrderStatus.EXPIRED,
        }
    )
    rows = scoped_queryset(
        rows, actor, ISSUE, region_field="city__region_id", category_field="category_id"
    )
    if scope:
        rows = rows.filter(
            **{
                field: scope[key]
                for field, key in (("city__region_id", "region_id"), ("category_id", "category_id"))
                if scope[key] is not None
            }
        )
    return dict(
        rows.values("workflow").annotate(count=Count("pk")).values_list("workflow", "count")
    )


def preview_restriction(actor, complaint, sanction, expires_at):
    scope, jobs_scope = _authorized_scope(actor, complaint, sanction)
    _require_eligible_case(complaint)
    _require_eligible_target(actor, complaint.reported_user)
    now = timezone.now()
    _require_valid_expiry(sanction, expires_at, now)

    if sanction in ACCOUNT_SANCTIONS:
        workflows = WORKFLOW_ACCESS_ACTIONS
    elif jobs_scope:
        workflows = ("JOBS",)
    elif complaint.category_id:
        workflows = (complaint.category.workflow,)
    else:
        workflows = Workflow.values

    checked_actions, blocked_actions = set(), set()
    affected = []
    for workflow in workflows:
        actions = WORKFLOW_ACCESS_ACTIONS[workflow]
        denied = {
            code for code in actions if blocked_by_sanction(sanction, workflow == "JOBS", code)
        }
        checked_actions.update(actions)
        blocked_actions.update(denied)
        if denied:
            affected.append(workflow)
    counts = (
        _active_orders(actor, complaint.reported_user_id, scope) if set(affected) - {"JOBS"} else {}
    )
    return {
        "sanction": sanction,
        "as_of": now,
        "expires_at": expires_at,
        "appeal_deadline_at": now + timedelta(days=MAX_APPEAL_DAYS),
        "required_evidence": True,
        "affected_workflows": [
            {
                "workflow": workflow,
                "active_orders": None if workflow == "JOBS" else counts.get(workflow, 0),
            }
            for workflow in affected
        ],
        "allowed_actions": sorted(checked_actions - blocked_actions),
        "blocked_actions": sorted(blocked_actions),
    }


@transaction.atomic
def issue_restriction(request, *, key, expected_version, data):
    actor = request.user
    previous, digest = _command(actor, "issue", key, {**data, "version": expected_version})
    complaint, scope_values, jobs_scope = _case_eligibility(
        request, data, expected_version, replayed=previous is not None
    )
    if previous is not None:
        return previous.restriction, False

    target = User.objects.select_for_update(no_key=True).get(pk=complaint.reported_user_id)
    _require_eligible_target(actor, target)

    now = timezone.now()
    expires_at = data.get("expires_at")
    sanction = data["sanction"]
    if Restriction.objects.filter(
        user=target, case=complaint, evidence_id=data["evidence_id"], sanction=sanction
    ).exists():
        raise _invalid_transition()
    _require_valid_expiry(sanction, expires_at, now)

    scope = Scope.objects.get_or_create(**scope_values)[0] if scope_values is not None else None
    restriction = Restriction.objects.create(
        user=target,
        issued_by=actor,
        kind=RestrictionKind.SANCTION,
        sanction=sanction,
        scope=scope,
        jobs_scope=jobs_scope and sanction not in ACCOUNT_SANCTIONS,
        case=complaint,
        evidence_id=data["evidence_id"],
        starts_at=now,
        expires_at=expires_at,
        reason=data["reason"],
    )
    _remember(actor, "issue", key, digest, restriction)
    record_admin_action(
        request, "access.restriction.issue", "Restriction", restriction.pk, data["reason"]
    )
    _notify(restriction, actor)
    return restriction, True


@transaction.atomic
def revoke_restriction(request, restriction_id, *, key, expected_version, reason):
    actor = request.user
    previous, digest = _command(
        actor,
        "revoke",
        key,
        {"restriction_id": restriction_id, "version": expected_version, "reason": reason},
    )
    restriction = _restriction(admin_restrictions(actor), restriction_id, lock=True)
    if restriction.issued_by_id != actor.pk:
        require_permission(actor, ISSUE, roles=OWNER_ROLE)
    if previous is not None:
        return restriction
    _expect_version(restriction, expected_version)
    if restriction.revoked_at is not None:
        raise _invalid_transition()
    _update_restriction(restriction, actor, revoke=True)
    _remember(actor, "revoke", key, digest, restriction)
    record_admin_action(request, "access.restriction.revoke", "Restriction", restriction.pk, reason)
    return restriction


def own_appeals(actor):
    return Appeal.objects.filter(restriction__in=own_restrictions(actor), submitted_by=actor)


def reviewable_appeals(actor):
    return (
        Appeal.objects.filter(restriction__in=admin_restrictions(actor, action=REVIEW))
        .exclude(restriction__issued_by=actor)
        .exclude(submitted_by=actor)
        .exclude(restriction__case__reporter=actor)
        .exclude(restriction__case__dispute__assigned_to=actor)
    )


@transaction.atomic
def submit_appeal(request, restriction_id, *, key, expected_version, statement):
    from hyzmat.cases.models import Complaint

    actor = request.user
    previous, digest = _command(
        actor,
        "appeal.submit",
        key,
        {"restriction_id": restriction_id, "version": expected_version, "statement": statement},
    )
    own = own_restrictions(actor)
    restriction = _restriction(own, restriction_id)
    if previous is not None:
        return previous.appeal, False
    Complaint.objects.select_for_update(no_key=True).only("pk").get(pk=restriction.case_id)
    restriction = _restriction(own, restriction_id, lock=True)
    _expect_version(restriction, expected_version)
    if timezone.now() >= restriction.starts_at + timedelta(days=MAX_APPEAL_DAYS):
        raise DomainError("APPEAL_WINDOW_CLOSED", "Срок подачи апелляции истёк.", status_code=409)
    if own_appeals(actor).filter(restriction=restriction).exists():
        raise _invalid_transition()
    # A historical measure may still be contested after expiry or discretionary withdrawal.
    appeal = Appeal.objects.create(restriction=restriction, submitted_by=actor, statement=statement)
    _update_restriction(restriction, actor)
    _remember(actor, "appeal.submit", key, digest, restriction, appeal=appeal)
    record_event(
        "access.restriction_appeal.submit",
        "Appeal",
        appeal.pk,
        actor=actor,
        request_id=getattr(request, "request_id", None),
    )
    return appeal, True


@transaction.atomic
def decide_appeal(request, appeal_id, *, key, expected_version, decision, reason):
    actor = request.user
    previous, digest = _command(
        actor,
        "appeal.decide",
        key,
        {
            "appeal_id": appeal_id,
            "version": expected_version,
            "decision": decision,
            "reason": reason,
        },
    )
    appeal = reviewable_appeals(actor).filter(pk=appeal_id).first()
    if appeal is None:
        raise NotFound()
    restriction = _restriction(
        admin_restrictions(actor, action=REVIEW), appeal.restriction_id, lock=True
    )
    appeal.refresh_from_db()
    if previous is not None:
        return appeal
    _expect_version(appeal, expected_version)
    if decision == Appeal.Decision.OPEN_REVIEW:
        if appeal.status != Appeal.Status.SUBMITTED:
            raise _invalid_transition()
        appeal.reviewer = actor
        appeal.status = Appeal.Status.UNDER_REVIEW
    else:
        if appeal.status != Appeal.Status.UNDER_REVIEW or appeal.reviewer_id != actor.pk:
            raise _invalid_transition()
        appeal.status = (
            Appeal.Status.UPHELD
            if decision == Appeal.Decision.UPHOLD_APPEAL
            else Appeal.Status.REJECTED
        )
        appeal.decision_reason = reason
        appeal.decided_at = timezone.now()
    appeal.version += 1
    appeal.save(update_fields=("status", "reviewer", "decision_reason", "decided_at", "version"))
    _update_restriction(restriction, actor, revoke=appeal.status == Appeal.Status.UPHELD)
    _remember(actor, "appeal.decide", key, digest, restriction, appeal=appeal)
    record_admin_action(request, "access.restriction_appeal.review", "Appeal", appeal.pk, reason)
    return appeal
