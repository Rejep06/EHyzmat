from collections.abc import Iterable
from datetime import UTC
from uuid import UUID

from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.utils import timezone

from .models import (
    APPLICATION_TOPICS,
    CONVERSATION_TOPICS,
    JOB_TOPICS,
    PRIVATE_TOPICS,
    VACANCY_TOPICS,
    EventDelivery,
    EventTopic,
    OutboxEvent,
)

DELIVERY_LOCK = 0x48595A4D41544556


def _payload(topic, order_id, conversation_id, vacancy_id) -> dict[str, str]:
    if topic in CONVERSATION_TOPICS:
        if conversation_id is None:
            raise ValueError("This event requires a conversation scope.")
        return {"conversation_id": str(conversation_id)}
    if conversation_id is not None:
        raise ValueError("This event does not carry a conversation scope.")
    if topic in {
        EventTopic.OFFER_CREATED,
        EventTopic.AGREEMENT_PROPOSED,
        EventTopic.AGREEMENT_ACCEPTED,
        EventTopic.COVERAGE_UPDATED,
    }:
        return {"order_id": str(order_id)}
    if topic in APPLICATION_TOPICS:
        return {"vacancy_id": str(vacancy_id)}
    return {}


def enqueue_event(
    topic: str,
    *,
    entity_id: UUID,
    entity_version: int,
    recipients: Iterable[UUID],
    payload: dict | None = None,
    order_id: UUID | None = None,
    vacancy_id: UUID | None = None,
    application_id: UUID | None = None,
    conversation_id: UUID | None = None,
    actor_id: UUID | None = None,
    correlation_id: UUID | None = None,
) -> OutboxEvent:
    if not connection.in_atomic_block:
        raise RuntimeError("Outbox events must be enqueued in the business transaction.")
    if topic not in EventTopic.values or entity_version < 1:
        raise ValueError("Unsupported event topic or version.")
    if order_id is None and topic.startswith("order."):
        order_id = entity_id
    if topic in JOB_TOPICS:
        if (
            order_id is not None
            or vacancy_id is None
            or ((topic in VACANCY_TOPICS) != (application_id is None))
        ):
            raise ValueError("Invalid job event scope.")
    elif topic in PRIVATE_TOPICS:
        if any(value is not None for value in (order_id, vacancy_id, application_id)):
            raise ValueError("Private events require an independent scope.")
    elif order_id is None or vacancy_id is not None or application_id is not None:
        raise ValueError("An order scope is required.")
    expected_payload = _payload(topic, order_id, conversation_id, vacancy_id)
    if (
        payload is not None
        and {key: str(value) for key, value in payload.items()} != expected_payload
    ):
        raise ValueError("The event payload contains fields outside its contract.")
    recipient_ids = sorted(set(recipients), key=str)
    if topic == EventTopic.ENTITLEMENTS_CHANGED and recipient_ids != [entity_id]:
        raise ValueError("Entitlement events are private to the affected account.")
    return OutboxEvent.objects.create(
        topic=topic,
        entity_id=entity_id,
        entity_version=entity_version,
        order_id=order_id,
        vacancy_id=vacancy_id,
        application_id=application_id,
        conversation_id=conversation_id,
        actor_id=actor_id,
        correlation_id=correlation_id,
        recipient_ids=recipient_ids,
    )


def event_envelope(event: OutboxEvent) -> dict:
    return {
        "event_id": str(event.pk),
        "type": event.topic,
        "schema_version": 1,
        "entity_id": str(event.entity_id),
        "entity_version": event.entity_version,
        "occurred_at": event.occurred_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "payload": _payload(event.topic, event.order_id, event.conversation_id, event.vacancy_id),
    }


@transaction.atomic
def publish_pending(*, limit: int = 50) -> int:
    from hyzmat.core.telemetry import outbox_batch

    from .push import enqueue_push_deliveries

    # Serialize allocation/commit of the inbox sequence so a cursor cannot skip a
    # lower sequence number that becomes visible after a later delivery.
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_xact_lock(%s)", [DELIVERY_LOCK])
        if not cursor.fetchone()[0]:
            return 0

    events = list(
        OutboxEvent.objects.select_for_update()
        .filter(published_at__isnull=True)
        .order_by("occurred_at", "id")[:limit]
    )
    if not events:
        return 0
    recipients = set(
        get_user_model()
        .objects.filter(pk__in={recipient for event in events for recipient in event.recipient_ids})
        .values_list("pk", flat=True)
    )
    deliveries = [
        EventDelivery(event=event, recipient_id=recipient)
        for event in events
        for recipient in event.recipient_ids
        if recipient in recipients
    ]
    EventDelivery.objects.bulk_create(deliveries, ignore_conflicts=True)
    event_ids = [event.pk for event in events]
    enqueue_push_deliveries(event_ids)
    published_at = timezone.now()
    OutboxEvent.objects.filter(pk__in=event_ids).update(published_at=published_at)
    outbox_batch(
        oldest_at=events[0].occurred_at,
        published_at=published_at,
        events=len(events),
        delivery_targets=len(deliveries),
    )
    return len(events)
