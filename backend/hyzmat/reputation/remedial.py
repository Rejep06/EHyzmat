from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.backends.postgresql.psycopg_any import DateTimeTZRange
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.access_control.authorization import restricted_actions
from hyzmat.cases.models import CasePriority, CaseReason, CaseStatus, Complaint
from hyzmat.catalog.models import Workflow
from hyzmat.core.errors import DomainError
from hyzmat.executors.services import has_verified_identity
from hyzmat.notifications.events import enqueue_event
from hyzmat.notifications.models import EventTopic
from hyzmat.orders.matching import lock_executor
from hyzmat.orders.models import CapacityReservation, Order, OrderStatus

from .commands import execute, expect_version
from .models import ACTIVE_VISIT_STATES, RemedialVisit, VisitState
from .reviews import final_executor_id

FINAL_CASE_STATES = (CaseStatus.RESOLVED, CaseStatus.REJECTED)
COMPLETION_GRACE = timedelta(hours=24)


def visible_visits(actor):
    return RemedialVisit.objects.filter(Q(order__client=actor) | Q(executor=actor))


def _invalid(message):
    return DomainError("INVALID_TRANSITION", message, status_code=409)


def _lock_parent(order_id):
    return get_object_or_404(
        Order.objects.select_for_update(no_key=True, of=("self",)).select_related("city", "client"),
        pk=order_id,
    )


def _permission(visit):
    scope = {"region_id": visit.order.city.region_id, "category_id": visit.order.category_id}
    if (
        not visit.executor.is_active
        or not visit.order.client.is_active
        or not has_verified_identity(visit.executor)
        or restricted_actions(
            visit.executor, {"executor.orders.accept", "remedial.perform"}, **scope
        )
        or restricted_actions(visit.order.client, {"orders.create", "remedial.accept"}, **scope)
    ):
        raise DomainError(
            "FORBIDDEN_SCOPE",
            "Исправление недоступно по ограничениям безопасности.",
            status_code=403,
        )


def _active_safety_case(visit):
    return (
        Complaint.objects.filter(order=visit.order, priority=CasePriority.SAFETY)
        .exclude(dispute__status__in=FINAL_CASE_STATES)
        .exists()
    )


def _check_case(visit):
    complaint = visit.complaint
    if (
        complaint.priority != CasePriority.STANDARD
        or complaint.dispute.status in FINAL_CASE_STATES
        or _active_safety_case(visit)
    ):
        raise _invalid("Дело недоступно для согласования визита.")


def _event(visit, actor=None):
    enqueue_event(
        EventTopic.REMEDIAL_UPDATED,
        order_id=visit.order_id,
        entity_id=visit.pk,
        entity_version=visit.version,
        recipients=(visit.order.client_id, visit.executor_id),
        actor_id=actor.pk if actor else None,
    )


def propose(*, actor, order_id, complaint_id, scope, starts_at, ends_at, order_version, key):
    from hyzmat.cases.services import get_participant_complaint

    def apply():
        order = _lock_parent(order_id)
        if order.workflow != Workflow.HOME_SERVICE or final_executor_id(order) != actor.pk:
            raise NotFound()
        expect_version(order.status_version, order_version)
        if order.status != OrderStatus.COMPLETED:
            raise _invalid("Предложение доступно после завершения исходного заказа.")
        now = timezone.now()
        deadline = now + timedelta(days=90)
        if not now < starts_at < ends_at <= deadline or ends_at - starts_at > timedelta(days=1):
            raise DomainError(
                "BAD_REQUEST", "Укажите будущий интервал до одного дня в пределах 90 дней."
            )
        complaint = get_participant_complaint(actor, complaint_id, lock=True)
        if (
            complaint.order_id != order.pk
            or complaint.reporter_id != order.client_id
            or complaint.reported_user_id != actor.pk
            or complaint.reason not in (CaseReason.GENERAL, CaseReason.SERVICE_QUALITY)
        ):
            raise NotFound()
        visit = RemedialVisit(
            order=order,
            complaint=complaint,
            executor=actor,
            scope=scope,
            starts_at=starts_at,
            ends_at=ends_at,
        )
        _permission(visit)
        _check_case(visit)
        if RemedialVisit.objects.filter(order=order, status__in=ACTIVE_VISIT_STATES).exists():
            raise _invalid("По этому заказу уже есть действующее предложение или визит.")
        visit.save()
        _event(visit, actor)
        return visit

    payload = {
        "order_id": order_id,
        "complaint_id": complaint_id,
        "scope": scope,
        "starts_at": starts_at.isoformat(),
        "ends_at": ends_at.isoformat(),
        "order_version": order_version,
    }
    return execute(actor, "visit.propose", key, payload, apply)


def _reserve(visit):
    visit.executor = lock_executor(visit.executor_id)
    _permission(visit)
    _check_case(visit)
    try:
        with transaction.atomic():
            CapacityReservation.objects.create(
                executor=visit.executor,
                remedial_visit=visit,
                period=DateTimeTZRange(visit.starts_at, visit.ends_at, bounds="[)"),
            )
    except IntegrityError as exc:
        if (
            getattr(getattr(exc.__cause__, "diag", None), "constraint_name", None)
            != "orders_no_overlapping_capacity"
        ):
            raise
        raise DomainError(
            "CALENDAR_CONFLICT", "У исполнителя занят выбранный интервал.", status_code=409
        ) from exc


def available_actions(visit, actor, now):
    if visit.status == VisitState.PROPOSED:
        if now >= visit.starts_at:
            return []
        return ["ACCEPT", "DECLINE"] if actor.pk == visit.order.client_id else ["CANCEL"]
    if visit.status == VisitState.ACCEPTED and now < visit.ends_at + COMPLETION_GRACE:
        actions = ["CANCEL"]
        if actor.pk == visit.order.client_id and now >= visit.starts_at:
            actions.append("COMPLETE")
        return actions
    return []


def advertised_actions(visit, actor):
    actions = available_actions(visit, actor, timezone.now())
    if "ACCEPT" in actions:
        try:
            _permission(visit)
            _check_case(visit)
        except DomainError:
            actions.remove("ACCEPT")
    return actions


def on_safety_hold(visit):
    if visit.status != VisitState.ACCEPTED:
        return False
    try:
        _permission(visit)
    except DomainError:
        return True
    return _active_safety_case(visit)


def _advance(visit, new_status, now, actor=None):
    if new_status == VisitState.ACCEPTED:
        _reserve(visit)
        visit.accepted_at = now
    else:
        CapacityReservation.objects.filter(remedial_visit=visit, released_at__isnull=True).update(
            released_at=now
        )
        visit.resolved_at = now
    visit.status = new_status
    visit.version += 1
    visit.save(update_fields=("status", "version", "accepted_at", "resolved_at", "updated_at"))
    _event(visit, actor)
    return visit


TRANSITIONS = {
    "ACCEPT": VisitState.ACCEPTED,
    "DECLINE": VisitState.DECLINED,
    "CANCEL": VisitState.CANCELLED,
    "COMPLETE": VisitState.COMPLETED,
}


def transition(*, actor, visit_id, action, version, key):
    from hyzmat.cases.services import get_participant_complaint

    def apply():
        visible = visible_visits(actor).filter(pk=visit_id)
        order_id = visible.values_list("order_id", flat=True).first()
        if order_id is None:
            raise NotFound()
        order = _lock_parent(order_id)
        visit = visible.select_for_update(of=("self",)).first()
        if visit is None:
            raise NotFound()
        expect_version(visit.version, version)
        now = timezone.now()
        if action not in available_actions(visit, actor, now):
            raise _invalid("Этот переход сейчас недоступен.")
        visit.order = order
        if action == "ACCEPT":
            visit.complaint = get_participant_complaint(actor, visit.complaint_id, lock=True)
        return _advance(visit, TRANSITIONS[action], now, actor)

    payload = {"visit_id": visit_id, "action": action, "version": version}
    return execute(actor, "visit.transition", key, payload, apply)


def _due(now):
    return Q(status=VisitState.PROPOSED, starts_at__lte=now) | Q(
        status=VisitState.ACCEPTED, ends_at__lte=now - COMPLETION_GRACE
    )


@transaction.atomic
def expire_due(*, limit=100):
    if not 1 <= limit <= 1000:
        raise ValueError("Worker batch size must be between 1 and 1000.")
    now = timezone.now()
    visits = list(
        RemedialVisit.objects.select_for_update(skip_locked=True, of=("self",))
        .filter(_due(now))
        .select_related("order")
        .order_by("starts_at", "pk")[:limit]
    )
    for visit in visits:
        _advance(visit, VisitState.EXPIRED, now)
    return len(visits)
