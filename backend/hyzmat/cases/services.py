import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.db.models import Exists, OuterRef, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.access_control.authentication import require_recent_mfa
from hyzmat.access_control.authorization import (
    _active,
    has_permission,
    is_restricted,
    restricted_user_exists,
    scoped_queryset,
)
from hyzmat.access_control.models import Action, RoleGrant
from hyzmat.audit.services import record_admin_action
from hyzmat.core.errors import DomainError
from hyzmat.notifications.events import enqueue_event
from hyzmat.notifications.models import EventTopic

from .models import (
    CaseAction,
    CaseAppeal,
    CaseAppealStatus,
    CaseCommand,
    CaseCommandType,
    CasePriority,
    CaseReason,
    CaseStatement,
    CaseStatus,
    CaseTarget,
    Complaint,
    DisputeCase,
    ResolutionOffer,
    ResolutionStatus,
)
from .targets import complaint_target, stamped_context

STATEMENT_STATUSES = frozenset({CaseStatus.AWAITING_PARTIES, CaseStatus.IN_REVIEW})
TERMINAL_CASES = frozenset({CaseStatus.RESOLVED, CaseStatus.REJECTED})
RESPONDENT_TARGETS = frozenset({CaseTarget.ORDER, CaseTarget.JOB_APPLICATION})
JOB_TARGETS = frozenset({CaseTarget.VACANCY, CaseTarget.JOB_APPLICATION})
JOB_REASONS = frozenset(
    {CaseReason.JOB_PLACEMENT_FEE, CaseReason.DISCRIMINATION, CaseReason.FAKE_COMPANY}
)
APPEAL_WINDOW = timedelta(days=30)
TRANSITIONS = {
    CaseCommandType.ASSIGN: ({CaseStatus.SUBMITTED}, CaseStatus.TRIAGE),
    CaseCommandType.REQUEST_STATEMENTS: (
        {CaseStatus.TRIAGE, CaseStatus.IN_REVIEW},
        CaseStatus.AWAITING_PARTIES,
    ),
    CaseCommandType.START_REVIEW: (
        {CaseStatus.TRIAGE, CaseStatus.AWAITING_PARTIES},
        CaseStatus.IN_REVIEW,
    ),
    CaseCommandType.PROPOSE_RESOLUTION: ({CaseStatus.IN_REVIEW}, CaseStatus.RESOLUTION_PROPOSED),
    CaseCommandType.RESOLVE: (
        {CaseStatus.IN_REVIEW, CaseStatus.RESOLUTION_PROPOSED},
        CaseStatus.RESOLVED,
    ),
    CaseCommandType.REJECT: (
        {CaseStatus.IN_REVIEW, CaseStatus.RESOLUTION_PROPOSED},
        CaseStatus.REJECTED,
    ),
    CaseCommandType.ASSIGN_APPEAL: ({CaseStatus.APPEALED}, CaseStatus.IN_REVIEW),
}


@dataclass(frozen=True)
class CaseResult:
    complaint_id: UUID
    version: int
    replayed: bool = False


def _forbidden():
    return DomainError("FORBIDDEN_SCOPE", "Действие недоступно.", status_code=403)


def _invalid_transition():
    return DomainError("INVALID_TRANSITION", "Действие недоступно на этом этапе.", status_code=409)


def participant_ids(complaint):
    return {complaint.reporter_id, complaint.reported_user_id} - {None}


def _allowed_staff(actor, complaint, action):
    return (
        actor.pk not in participant_ids(complaint)
        and not is_restricted(actor, "admin.session")
        and has_permission(
            actor, action, region_id=complaint.region_id, category_id=complaint.category_id
        )
    )


def visible_complaints(actor):
    if not actor or not actor.is_authenticated or not actor.is_active:
        return Complaint.objects.none()
    return Complaint.objects.filter(
        Q(reporter=actor) | Q(reported_user=actor, dispute__respondent_visible_at__isnull=False),
        dispute__isnull=False,
    )


def staff_complaints(actor, *, action=None):
    return scoped_queryset(
        Complaint.objects.exclude(Q(reporter=actor) | Q(reported_user=actor)),
        actor,
        action or Action.COMPLAINTS_REVIEW,
        region_field="region_id",
        category_field="category_id",
    ).filter(dispute__isnull=False)


def _lookup_complaint(queryset, complaint_id, *, lock):
    if not lock:
        return get_object_or_404(queryset.select_related("dispute"), pk=complaint_id)
    complaint = get_object_or_404(queryset.select_for_update(of=("self",)), pk=complaint_id)
    # All case mutations lock the complaint before the dispute.
    dispute = DisputeCase.objects.select_for_update().get(complaint=complaint)
    complaint.dispute = dispute
    if not queryset.filter(pk=complaint.pk).exists():
        raise NotFound()
    return complaint


def get_participant_complaint(actor, complaint_id, *, lock=False):
    return _lookup_complaint(visible_complaints(actor), complaint_id, lock=lock)


def get_assigned_complaint(actor, complaint_id, *, action=None, lock=False):
    queryset = staff_complaints(actor).filter(dispute__assigned_to=actor)
    if action is not None and action != Action.COMPLAINTS_REVIEW:
        queryset = queryset.filter(pk__in=staff_complaints(actor, action=action).values("pk"))
    return _lookup_complaint(queryset, complaint_id, lock=lock)


def _lock_actor(actor):
    digest = hashlib.blake2b(f"hyzmat.cases:{actor.pk}".encode(), digest_size=8).digest()
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(%s)", [int.from_bytes(digest, "big", signed=True)]
        )


@transaction.atomic
def _execute(actor, key, operation, data, apply, *, authorize=None, rate_group=""):
    if not actor or not actor.is_authenticated or not actor.is_active:
        raise DomainError("AUTH_REQUIRED", "Требуется вход в аккаунт.", status_code=401)
    _lock_actor(actor)
    if authorize is not None:
        authorize()
    digest = hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()
    prior = CaseCommand.objects.filter(actor=actor, key=key).first()
    if prior is not None:
        if prior.payload_digest != digest or prior.operation != operation:
            raise DomainError(
                "IDEMPOTENCY_CONFLICT", "Ключ использован для другой команды.", status_code=409
            )
        return CaseResult(prior.complaint_id, prior.result_version, replayed=True)
    if rate_group:
        max_per_minute = 3 if rate_group == CasePriority.SAFETY else 5
        cutoff = timezone.now() - timedelta(minutes=1)
        if (
            CaseCommand.objects.filter(
                actor=actor, rate_group=rate_group, created_at__gt=cutoff
            ).count()
            >= max_per_minute
        ):
            raise DomainError(
                "RATE_LIMITED", "Слишком много запросов.", status_code=429, retryable=True
            )
    complaint = apply()
    CaseCommand.objects.create(
        actor=actor,
        key=key,
        operation=operation,
        payload_digest=digest,
        complaint=complaint,
        result_version=complaint.dispute.version,
        rate_group=rate_group,
    )
    return CaseResult(complaint.pk, complaint.dispute.version)


def _event(complaint, actor):
    recipients = {complaint.reporter_id}
    if complaint.dispute.respondent_visible_at:
        recipients.add(complaint.reported_user_id)
    enqueue_event(
        EventTopic.COMPLAINT_UPDATED,
        entity_id=complaint.pk,
        entity_version=complaint.dispute.version,
        recipients=recipients,
        actor_id=actor.pk,
    )


def _deadline(priority):
    return timezone.now() + (
        timedelta(hours=1) if priority == CasePriority.SAFETY else timedelta(days=3)
    )


def create_complaint(*, actor, key, fields):
    data = dict(fields)
    data["priority"] = (
        CasePriority.SAFETY
        if data["reason"] == CaseReason.SAFETY_THREAT
        else data.get("priority", CasePriority.STANDARD)
    )

    def apply():
        target = data["target_type"]
        if data["reason"] in JOB_REASONS and target not in JOB_TARGETS:
            raise DomainError("BAD_REQUEST", "Причина доступна только для вакансии или отклика.")
        scope, context = complaint_target(actor, target, data["target_id"], data.get("region_id"))
        complaint = Complaint.objects.create(
            reporter=actor,
            target_type=target,
            reason=data["reason"],
            priority=data["priority"],
            description=data["description"],
            desired_resolution=data["desired_resolution"],
            **scope,
        )
        dispute = DisputeCase.objects.create(
            complaint=complaint,
            deadline_at=_deadline(complaint.priority),
            context=stamped_context(context),
        )
        CaseAction.objects.create(
            dispute=dispute, kind="SUBMIT", version=1, status=dispute.status, actor=actor
        )
        _event(complaint, actor)
        return complaint

    return _execute(actor, key, "submit", data, apply, rate_group=data["priority"])


def _require_version(dispute, expected):
    if dispute.version != expected:
        raise DomainError(
            "STALE_VERSION",
            "Версия жалобы изменилась.",
            status_code=412,
            fields={"version": dispute.version},
        )


def _advance(complaint, actor, kind, *, status=None, reason="", participant_note="", **fields):
    dispute = complaint.dispute
    dispute.version += 1
    if status is not None:
        fields["status"] = status
    for field, value in fields.items():
        setattr(dispute, field, value)
    dispute.save(update_fields=["version", "updated_at", *fields])
    action = CaseAction.objects.create(
        dispute=dispute,
        actor=actor,
        kind=kind,
        version=dispute.version,
        status=dispute.status,
        reason=reason,
        participant_note=participant_note,
    )
    _event(complaint, actor)
    return action


def latest_offer(dispute):
    return (
        ResolutionOffer.objects.filter(action__dispute=dispute)
        .select_related("action")
        .order_by("-action__version")
        .first()
    )


def _assigned_user(actor, complaint, assignee_id):
    user = actor if assignee_id is None else get_object_or_404(get_user_model(), pk=assignee_id)
    if not _allowed_staff(user, complaint, Action.COMPLAINTS_REVIEW):
        raise _forbidden()
    return user


def assignment_candidates(actor, complaint):
    dispute = complaint.dispute
    if dispute.status == CaseStatus.SUBMITTED:
        denied = participant_ids(complaint)
    elif _reassignment_open(dispute) and _allowed_staff(
        actor, complaint, Action.COMPLAINTS_ARBITRATE
    ):
        denied = participant_ids(complaint) | {dispute.assigned_to_id}
    else:
        raise _invalid_transition()
    region = Q(scope__region_id__isnull=True)
    category = Q(scope__category_id__isnull=True)
    if complaint.region_id is not None:
        region |= Q(scope__region_id=complaint.region_id)
    if complaint.category_id is not None:
        category |= Q(scope__category_id=complaint.category_id)
    grants = _active(
        RoleGrant.objects.filter(user_id=OuterRef("pk"), permissions__code=Action.COMPLAINTS_REVIEW)
    ).filter(region, category)
    return (
        get_user_model()
        .objects.filter(status="ACTIVE")
        .exclude(pk__in=denied)
        .filter(
            Exists(grants),
            ~restricted_user_exists(
                Action.COMPLAINTS_REVIEW,
                user_id=OuterRef("pk"),
                region_id=complaint.region_id,
                category_id=complaint.category_id,
            ),
            ~restricted_user_exists("admin.session", user_id=OuterRef("pk")),
        )
    )


def _reassignment_open(dispute):
    return dispute.status not in TERMINAL_CASES | {
        CaseStatus.SUBMITTED,
        CaseStatus.APPEALED,
    } and not hasattr(dispute, "appeal")


def command_unavailable(actor, complaint, command, *, may_arbitrate=None):
    dispute = complaint.dispute
    if command == CaseCommandType.REASSIGN:
        if not _reassignment_open(dispute):
            return "WRONG_STATE"
    elif dispute.status not in TRANSITIONS[command][0]:
        return "WRONG_STATE"

    if command == CaseCommandType.ASSIGN:
        return None
    if command in {CaseCommandType.REASSIGN, CaseCommandType.ASSIGN_APPEAL}:
        if may_arbitrate is None:
            may_arbitrate = _allowed_staff(actor, complaint, Action.COMPLAINTS_ARBITRATE)
        if not may_arbitrate:
            return "FORBIDDEN_SCOPE"
        if (
            command == CaseCommandType.ASSIGN_APPEAL
            and dispute.appeal.original_decision.actor_id == actor.pk
        ):
            return "CONFLICT_OF_INTEREST"
        return None
    if dispute.assigned_to_id != actor.pk:
        return "NOT_ASSIGNED"
    if hasattr(dispute, "appeal"):
        if TRANSITIONS[command][1] not in TERMINAL_CASES:
            return "WRONG_STATE"
        if may_arbitrate is None:
            may_arbitrate = _allowed_staff(actor, complaint, Action.COMPLAINTS_ARBITRATE)
        if not may_arbitrate:
            return "FORBIDDEN_SCOPE"
    return None


def _transition(request, complaint, data):
    actor = request.user
    dispute = complaint.dispute
    command = data["command"]
    unavailable = command_unavailable(actor, complaint, command)
    if unavailable == "WRONG_STATE":
        raise _invalid_transition()
    if unavailable:
        raise _forbidden()
    if command == CaseCommandType.REASSIGN:
        assigned = _assigned_user(actor, complaint, data.get("assignee_id"))
        if assigned.pk == dispute.assigned_to_id:
            raise _invalid_transition()
        _advance(complaint, actor, command, assigned_to=assigned, reason=data["reason"])
        return

    _, status = TRANSITIONS[command]
    if command == CaseCommandType.ASSIGN:
        assigned = _assigned_user(actor, complaint, data.get("assignee_id"))
        _advance(
            complaint,
            actor,
            command,
            status=status,
            assigned_to=assigned,
            reason=data["reason"],
        )
        return

    if command == CaseCommandType.ASSIGN_APPEAL:
        appeal = dispute.appeal
        appeal.status = CaseAppealStatus.IN_REVIEW
        appeal.save(update_fields=["status"])
        _advance(
            complaint,
            actor,
            command,
            status=status,
            assigned_to=actor,
            reason=data["reason"],
        )
        return

    if hasattr(dispute, "appeal"):
        appeal = dispute.appeal
        # An upheld appeal changes the original decision. A rejected appeal keeps it.
        appeal.status = (
            CaseAppealStatus.REJECTED
            if status == appeal.original_decision.status
            else CaseAppealStatus.UPHELD
        )
        appeal.decided_at = timezone.now()
        appeal.save(update_fields=["status", "decided_at"])

    fields = {}
    if data.get("invite_respondent"):
        if complaint.target_type not in RESPONDENT_TARGETS or complaint.reported_user_id is None:
            raise _invalid_transition()
        fields["respondent_visible_at"] = dispute.respondent_visible_at or timezone.now()
    action = _advance(
        complaint,
        actor,
        command,
        status=status,
        reason=data["reason"],
        participant_note=data.get("participant_note", ""),
        **fields,
    )
    if status == CaseStatus.RESOLUTION_PROPOSED:
        ResolutionOffer.objects.create(action=action)
    elif status in TERMINAL_CASES:
        ResolutionOffer.objects.filter(
            action__dispute=dispute, status=ResolutionStatus.PROPOSED
        ).update(status=ResolutionStatus.WITHDRAWN)


def administer_complaint(request, complaint_id, *, key, expected, data):
    actor = request.user
    command = data["command"]
    action = (
        Action.COMPLAINTS_ARBITRATE
        if command in {CaseCommandType.REASSIGN, CaseCommandType.ASSIGN_APPEAL}
        else Action.COMPLAINTS_REVIEW
    )

    def lookup():
        get_user_model().objects.select_for_update(no_key=True).get(pk=actor.pk)
        require_recent_mfa(request)
        query = staff_complaints(actor).filter(
            pk__in=staff_complaints(actor, action=action).values("pk")
        )
        return _lookup_complaint(query, complaint_id, lock=True)

    complaint = None

    def authorize():
        nonlocal complaint
        complaint = lookup()

    def apply():
        _require_version(complaint.dispute, expected)
        _transition(request, complaint, data)
        record_admin_action(
            request, f"complaints.{command.lower()}", "Complaint", complaint.pk, data["reason"]
        )
        return complaint

    return _execute(
        actor,
        key,
        command,
        {"complaint_id": complaint_id, "expected": expected, **data},
        apply,
        authorize=authorize,
    )


def _participant_command(actor, complaint_id, key, expected, kind, data, apply):
    complaint = None

    def authorize():
        nonlocal complaint
        complaint = get_participant_complaint(actor, complaint_id, lock=True)

    def operation():
        _require_version(complaint.dispute, expected)
        apply(complaint)
        return complaint

    return _execute(
        actor,
        key,
        kind,
        {"complaint_id": complaint_id, "expected": expected, **data},
        operation,
        authorize=authorize,
    )


def add_statement(actor, complaint_id, *, key, expected, body):
    def apply(complaint):
        if complaint.dispute.status not in STATEMENT_STATUSES:
            raise _invalid_transition()
        action = _advance(complaint, actor, "STATEMENT")
        CaseStatement.objects.create(action=action, body=body)

    return _participant_command(
        actor, complaint_id, key, expected, "STATEMENT", {"body": body}, apply
    )


def respond_to_resolution(actor, complaint_id, *, key, expected, accept):
    def apply(complaint):
        if actor.pk != complaint.reporter_id:
            raise _forbidden()
        dispute = complaint.dispute
        if dispute.status != CaseStatus.RESOLUTION_PROPOSED:
            raise _invalid_transition()
        offer = latest_offer(dispute)
        if offer is None or offer.status != ResolutionStatus.PROPOSED:
            raise _invalid_transition()
        offer.status = ResolutionStatus.ACCEPTED if accept else ResolutionStatus.DECLINED
        offer.responded_at = timezone.now()
        offer.save(update_fields=["status", "responded_at"])
        _advance(complaint, actor, "RESOLUTION_RESPONSE", status=CaseStatus.IN_REVIEW)

    return _participant_command(
        actor, complaint_id, key, expected, "RESOLUTION_RESPONSE", {"accept": accept}, apply
    )


def may_appeal(dispute):
    return (
        dispute.status in TERMINAL_CASES
        and not hasattr(dispute, "appeal")
        and dispute.updated_at >= timezone.now() - APPEAL_WINDOW
    )


def submit_appeal(actor, complaint_id, *, key, expected, statement):
    def apply(complaint):
        dispute = complaint.dispute
        if not may_appeal(dispute):
            raise _invalid_transition()
        original = dispute.actions.get(version=dispute.version)
        action = _advance(
            complaint,
            actor,
            "SUBMIT_APPEAL",
            status=CaseStatus.APPEALED,
            deadline_at=_deadline(complaint.priority),
        )
        CaseAppeal.objects.create(
            dispute=dispute, action=action, original_decision=original, statement=statement
        )

    return _participant_command(
        actor, complaint_id, key, expected, "SUBMIT_APPEAL", {"statement": statement}, apply
    )
