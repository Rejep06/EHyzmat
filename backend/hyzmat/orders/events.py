from collections.abc import Iterable
from contextlib import contextmanager
from contextvars import ContextVar
from uuid import UUID, uuid4

from .models import OrderEvent

_correlation_id: ContextVar[UUID | None] = ContextVar("order_command_correlation", default=None)


@contextmanager
def order_correlation(correlation_id: UUID | None = None):
    token = _correlation_id.set(correlation_id or _correlation_id.get() or uuid4())
    try:
        yield
    finally:
        _correlation_id.reset(token)


def record_event(
    order,
    event_type: str,
    *,
    actor=None,
    entity_id: UUID | None = None,
    entity_version: int | None = None,
    payload: dict | None = None,
    recipients: Iterable[UUID] | None = None,
    private_note: str = "",
):
    from hyzmat.notifications.events import enqueue_event

    entity_id = entity_id or order.pk
    entity_version = entity_version if entity_version is not None else order.status_version
    correlation_id = _correlation_id.get() or uuid4()
    payload = {} if payload is None else payload
    if recipients is None:
        recipients = [
            order.client_id,
            *order.assignments.filter(released_at__isnull=True).values_list(
                "executor_id", flat=True
            ),
        ]
    outbox = enqueue_event(
        event_type,
        entity_id=entity_id,
        entity_version=entity_version,
        recipients=recipients,
        payload=payload,
        order_id=order.pk,
        actor_id=actor.pk if actor is not None else None,
        correlation_id=correlation_id,
    )
    return OrderEvent.objects.create(
        id=outbox.pk,
        order=order,
        type=event_type,
        entity_id=entity_id,
        entity_version=entity_version,
        order_version=order.status_version,
        actor=actor,
        source="ACTOR" if actor is not None else "WORKER",
        correlation_id=correlation_id,
        occurred_at=outbox.occurred_at,
        payload=payload,
        private_note=private_note,
    )
