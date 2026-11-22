import json
import logging
from datetime import timedelta
from hashlib import blake2b

from django.db import connection, transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.access_control.authorization import is_restricted, restricted_user_exists
from hyzmat.accounts.models import AuthSession, User
from hyzmat.communications.services import _lock_conversation, accessible_conversations
from hyzmat.core.errors import DomainError
from hyzmat.notifications.events import enqueue_event
from hyzmat.orders.models import Order, OrderStatus

from . import providers
from .models import (
    LIVE_CALLS,
    SIGNALING_CALLS,
    Call,
    CallAction,
    CallCommand,
    CallEndReason,
    CallSignal,
    CallStatus,
    SignalKind,
)

INVITE_TIMEOUT = timedelta(seconds=45)
MEDIA_TIMEOUT = timedelta(seconds=45)
CALLABLE_ORDERS = (
    OrderStatus.ASSIGNED,
    OrderStatus.EN_ROUTE,
    OrderStatus.ARRIVED,
    OrderStatus.IN_PROGRESS,
    OrderStatus.AWAITING_CONFIRMATION,
)
PENDING = (CallStatus.INVITE, CallStatus.RINGING)
CALL_RELATED = ("conversation__assignment__order__city", "caller", "callee")
logger = logging.getLogger(__name__)


def visible_calls(user):
    chat_scope = accessible_conversations(user).filter(pk=OuterRef("conversation_id"))
    return Call.objects.filter(
        Q(caller=user) | Q(callee=user),
        Exists(chat_scope),
        ~restricted_user_exists(
            "calls.use",
            user_id=user.pk,
            region_id=OuterRef("conversation__assignment__order__city__region_id"),
            category_id=OuterRef("conversation__assignment__order__category_id"),
        ),
    )


def _actor_may_call(user, order):
    return user.is_active and not any(
        is_restricted(user, action, region_id=order.city.region_id, category_id=order.category_id)
        for action in ("calls.use", "chat.use")
    )


def _active_device_sessions(now):
    return AuthSession.objects.filter(
        revoked_at__isnull=True,
        expires_at__gt=now,
        device__revoked_at__isnull=True,
        refresh_family__isnull=False,
        refresh_family__revoked_at__isnull=True,
    )


def _participant_devices_active(call):
    devices = {call.caller_device_id}
    if call.callee_device_id is not None:
        devices.add(call.callee_device_id)
    return _active_device_sessions(timezone.now()).filter(device_id__in=devices).count() == len(
        devices
    )


def _blocked_reason(call):
    assignment = call.conversation.assignment
    order = assignment.order
    if (
        assignment.released_at is not None
        or order.status not in CALLABLE_ORDERS
        or not _actor_may_call(call.caller, order)
        or not _actor_may_call(call.callee, order)
        or not _participant_devices_active(call)
    ):
        return CallEndReason.PARTICIPANT_UNAVAILABLE
    if not providers.available():
        return CallEndReason.PROVIDER_UNAVAILABLE
    return None


def _publish(call, actor_id=None, correlation_id=None):
    enqueue_event(
        "call.updated",
        entity_id=call.pk,
        entity_version=call.version,
        recipients=(call.caller_id, call.callee_id),
        order_id=call.conversation.assignment.order_id,
        conversation_id=call.conversation_id,
        actor_id=actor_id,
        correlation_id=correlation_id,
    )


def _conflict():
    return DomainError(
        "INVALID_TRANSITION", "Действие недоступно для этого звонка.", status_code=409
    )


def _key_conflict():
    return DomainError(
        "IDEMPOTENCY_CONFLICT", "Ключ уже использован с другими параметрами.", status_code=409
    )


def _lock_participants(*ids):
    with connection.cursor() as cursor:
        for user_id in sorted(ids):
            lock = blake2b(user_id.bytes, digest_size=8, person=b"hyzmat.calls").digest()
            cursor.execute(
                "SELECT pg_advisory_xact_lock(%s)", [int.from_bytes(lock, "big", signed=True)]
            )


def _recent_invites(caller_id, callee_id, now):
    recent = Call.objects.filter(caller_id=caller_id, created_at__gt=now - timedelta(minutes=1))
    return (
        recent.count() >= 4
        or recent.filter(callee_id=callee_id, created_at__gt=now - timedelta(seconds=12)).exists()
        or Call.objects.filter(
            callee_id=callee_id, created_at__gt=now - timedelta(minutes=1)
        ).count()
        >= 10
    )


@transaction.atomic
def invite(user, device_id, conversation_id, key, *, correlation_id=None):
    conversation = _lock_conversation(user, conversation_id)
    order = conversation.assignment.order
    participants = set(conversation.participants.values_list("user_id", flat=True))
    if (
        participants != {order.client_id, conversation.assignment.executor_id}
        or len(participants) != 2
    ):
        raise NotFound()
    callee_id = (participants - {user.pk}).pop()
    _lock_participants(user.pk, callee_id)

    if not _actor_may_call(user, order):
        raise DomainError("FORBIDDEN_SCOPE", "Звонки недоступны.", status_code=403)
    previous = Call.objects.filter(caller=user, invite_key=key).first()
    if previous is not None:
        if previous.conversation_id != conversation_id or previous.caller_device_id != device_id:
            raise _key_conflict()
        _advance(previous, timezone.now())
        return previous, False

    if conversation.assignment.released_at is not None or order.status not in CALLABLE_ORDERS:
        raise _conflict()
    if not providers.available():
        raise providers.unavailable()
    if not _actor_may_call(User.objects.get(pk=callee_id), order):
        raise _conflict()
    now = timezone.now()
    if _recent_invites(user.pk, callee_id, now):
        raise DomainError(
            "RATE_LIMITED", "Превышен лимит звонков.", status_code=429, retryable=True
        )
    for stale in Call.objects.filter(
        conversation=conversation, status__in=LIVE_CALLS, deadline_at__lte=now
    ).select_related(*CALL_RELATED):
        _advance(stale, now)
    if Call.objects.filter(
        Q(caller_id__in=participants) | Q(callee_id__in=participants),
        status__in=LIVE_CALLS,
        deadline_at__gt=now,
    ).exists():
        raise _conflict()
    call = Call.objects.create(
        conversation=conversation,
        caller=user,
        callee_id=callee_id,
        caller_device_id=device_id,
        invite_key=key,
        deadline_at=now + INVITE_TIMEOUT,
    )
    _publish(call, user.pk, correlation_id)
    return call, True


def actions_for(call, user, device_id):
    if call.status not in LIVE_CALLS or call.deadline_at <= timezone.now():
        return []
    if call.conversation.assignment.released_at is not None:
        return []
    if call.conversation.assignment.order.status not in CALLABLE_ORDERS:
        return []
    if not providers.available():
        return []
    if user.pk == call.caller_id:
        if call.caller_device_id != device_id:
            return []
        reported = call.caller_connected
    elif user.pk == call.callee_id:
        if call.status in PENDING:
            return ([CallAction.RING] if call.status == CallStatus.INVITE else []) + [
                CallAction.ACCEPT,
                CallAction.DECLINE,
            ]
        if call.callee_device_id != device_id:
            return []
        reported = call.callee_connected
    else:
        return []

    actions = [CallAction.END]
    if call.status in SIGNALING_CALLS:
        actions.append(CallAction.MEDIA_FAILED)
    if call.status == CallStatus.ACCEPTED and not reported:
        actions.append(CallAction.MEDIA_CONNECTED)
    return actions


def _finish(call, status, reason, now):
    call.status = status
    call.reason = reason
    call.ended_at = now
    call.signals.all().delete()
    if status == CallStatus.FAILED:
        message = json.dumps({"event": "calls.media.failed", "reason": reason})
        transaction.on_commit(lambda: logger.warning(message), robust=True)


def _save_transition(call, actor_id=None, correlation_id=None):
    call.version += 1
    call.save(
        update_fields=(
            "status",
            "version",
            "reason",
            "callee_device_id",
            "deadline_at",
            "ended_at",
            "caller_connected",
            "callee_connected",
            "updated_at",
        )
    )
    _publish(call, actor_id, correlation_id)


def _advance(call, now):
    if call.status not in LIVE_CALLS:
        return False
    blocked = _blocked_reason(call)
    if blocked:
        _finish(call, CallStatus.FAILED, blocked, now)
    elif call.deadline_at > now:
        return False
    elif call.status in PENDING:
        _finish(call, CallStatus.MISSED, CallEndReason.INVITE_TIMEOUT, now)
    elif call.status == CallStatus.ACCEPTED:
        _finish(call, CallStatus.FAILED, CallEndReason.MEDIA_UNAVAILABLE, now)
    else:
        _finish(call, CallStatus.ENDED, CallEndReason.DURATION_LIMIT, now)
    _save_transition(call)
    return True


def _lock_call(call_id, *, user=None):
    queryset = visible_calls(user) if user is not None else Call.objects.all()
    order_id = (
        queryset.filter(pk=call_id)
        .values_list("conversation__assignment__order_id", flat=True)
        .first()
    )
    if order_id is None:
        raise NotFound()
    Order.objects.select_for_update().get(pk=order_id)
    call = (
        queryset.select_related(*CALL_RELATED)
        .select_for_update(of=("self",))
        .filter(pk=call_id)
        .first()
    )
    if call is None:
        raise NotFound()
    return call


@transaction.atomic
def refresh_call(call_id, *, user=None):
    call = _lock_call(call_id, user=user)
    changed = _advance(call, timezone.now())
    return call, changed


def get_call(user, call_id):
    call = visible_calls(user).select_related(*CALL_RELATED).filter(pk=call_id).first()
    if call is None:
        raise NotFound()
    if call.status in LIVE_CALLS and (call.deadline_at <= timezone.now() or _blocked_reason(call)):
        call, _ = refresh_call(call_id, user=user)
    return call


def _apply(call, user, device_id, action, now):
    if _blocked_reason(call) or action not in actions_for(call, user, device_id):
        raise _conflict()
    if action == CallAction.RING:
        call.status = CallStatus.RINGING
    elif action == CallAction.ACCEPT:
        call.status = CallStatus.ACCEPTED
        call.callee_device_id = device_id
        call.deadline_at = now + MEDIA_TIMEOUT
    elif action == CallAction.MEDIA_CONNECTED:
        candidate_senders = set(
            call.signals.filter(kind=SignalKind.CANDIDATE, expires_at__gt=now)
            .values_list("sender_id", flat=True)
            .distinct()
        )
        if candidate_senders != {call.caller_id, call.callee_id}:
            raise _conflict()
        if user.pk == call.caller_id:
            call.caller_connected = True
        else:
            call.callee_connected = True
        if call.caller_connected and call.callee_connected:
            call.status = CallStatus.CONNECTED
            call.deadline_at = now + providers.CALL_DURATION
    elif action == CallAction.MEDIA_FAILED:
        _finish(call, CallStatus.FAILED, CallEndReason.MEDIA_UNAVAILABLE, now)
    else:
        reason = (
            CallEndReason.DECLINED
            if action == CallAction.DECLINE
            else CallEndReason.ENDED_BY_PARTICIPANT
        )
        _finish(call, CallStatus.ENDED, reason, now)


@transaction.atomic
def apply_action(user, device_id, call_id, key, action, version, *, correlation_id=None):
    call = _lock_call(call_id, user=user)
    previous = CallCommand.objects.filter(call=call, actor=user, key=key).first()
    if previous is not None:
        if (
            previous.action != action
            or previous.expected_version != version
            or previous.device_id != device_id
        ):
            raise _key_conflict()
        return call
    if call.version != version:
        raise DomainError(
            "STALE_VERSION",
            "Версия звонка изменилась.",
            status_code=412,
            fields={"version": call.version},
        )
    _apply(call, user, device_id, action, timezone.now())
    _save_transition(call, user.pk, correlation_id)
    CallCommand.objects.create(
        call=call, actor=user, key=key, device_id=device_id, action=action, expected_version=version
    )
    return call


def signaling_allowed(call, user, device_id):
    selected_device = call.caller_device_id if call.caller_id == user.pk else call.callee_device_id
    return (
        device_id == selected_device
        and call.status in SIGNALING_CALLS
        and call.deadline_at > timezone.now()
        and not _blocked_reason(call)
    )


def relay_credentials(user, device_id, call_id):
    call = get_call(user, call_id)
    if not providers.available():
        raise providers.unavailable()
    if call.status != CallStatus.ACCEPTED or not signaling_allowed(call, user, device_id):
        raise _conflict()
    try:
        # Retries during negotiation receive the same credential and cannot extend its life.
        return providers.current_provider().issue(
            call.pk, user.pk, call.deadline_at - MEDIA_TIMEOUT
        )
    except Exception as exc:
        logger.warning('{"event":"calls.relay.unavailable"}')
        raise providers.unavailable() from exc


def call_push_eligible(delivery):
    if not providers.available():
        return False
    call = (
        Call.objects.filter(
            pk=delivery.event.entity_id,
            callee_id=delivery.recipient_id,
            status=CallStatus.INVITE,
            version=delivery.event.entity_version,
            deadline_at__gt=timezone.now(),
            conversation__assignment__released_at__isnull=True,
            conversation__assignment__order__status__in=CALLABLE_ORDERS,
        )
        .select_related(*CALL_RELATED)
        .first()
    )
    return call is not None and not _blocked_reason(call)


def _blocked_call_query(now):
    devices = _active_device_sessions(now)
    blocked = (
        Q(deadline_at__lte=now)
        | Q(conversation__assignment__released_at__isnull=False)
        | ~Q(conversation__assignment__order__status__in=CALLABLE_ORDERS)
        | ~Q(caller__status=User.Status.ACTIVE, callee__status=User.Status.ACTIVE)
        | ~Q(Exists(devices.filter(device_id=OuterRef("caller_device_id"))))
        | (
            Q(callee_device_id__isnull=False)
            & ~Q(Exists(devices.filter(device_id=OuterRef("callee_device_id"))))
        )
    )
    for user_field in ("caller_id", "callee_id"):
        for action in ("chat.use", "calls.use"):
            blocked |= Q(
                restricted_user_exists(
                    action,
                    user_id=OuterRef(user_field),
                    region_id=OuterRef("conversation__assignment__order__city__region_id"),
                    category_id=OuterRef("conversation__assignment__order__category_id"),
                )
            )
    return blocked


def active_signaling_calls(user, device_id):
    calls = visible_calls(user)
    if not providers.available():
        return calls.none()
    return (
        calls.filter(status__in=SIGNALING_CALLS)
        .filter(
            Q(caller=user, caller_device_id=device_id) | Q(callee=user, callee_device_id=device_id)
        )
        .exclude(_blocked_call_query(timezone.now()))
    )


def advance_calls(*, limit=100):
    now = timezone.now()
    due = Call.objects.filter(status__in=LIVE_CALLS)
    if providers.available():
        due = due.filter(_blocked_call_query(now))
    changed = sum(
        refresh_call(call_id)[1]
        for call_id in list(due.order_by("deadline_at", "pk").values_list("id", flat=True)[:limit])
    )
    CallSignal.objects.filter(expires_at__lte=now).delete()
    return changed
