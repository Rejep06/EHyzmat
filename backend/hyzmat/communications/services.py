from datetime import timedelta

from django.db import transaction
from django.db.models import OuterRef
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.access_control.authorization import is_restricted, restricted_user_exists
from hyzmat.core.errors import DomainError

from .attachments import attach_message_photo
from .models import Conversation, ConversationParticipant, Message, MessageKind

MESSAGES_PER_MINUTE = 40


@transaction.atomic
def create_order_conversation(assignment):
    conversation, created = Conversation.objects.get_or_create(assignment=assignment)
    if created:
        ConversationParticipant.objects.bulk_create(
            [
                ConversationParticipant(conversation=conversation, user_id=user_id)
                for user_id in (assignment.order.client_id, assignment.executor_id)
            ]
        )
    return conversation


def accessible_conversations(user):
    if not user or not user.is_authenticated or not user.is_active:
        return Conversation.objects.none()
    return (
        Conversation.objects.filter(participants__user=user)
        .filter(
            ~restricted_user_exists(
                "chat.use",
                user_id=user.pk,
                region_id=OuterRef("assignment__order__city__region_id"),
                category_id=OuterRef("assignment__order__category_id"),
            )
        )
        .select_related("assignment")
    )


def get_conversation(user, conversation_id):
    conversation = accessible_conversations(user).filter(pk=conversation_id).first()
    if conversation is None:
        raise NotFound()
    return conversation


def _lock_conversation(user, conversation_id):
    from hyzmat.orders.models import Order

    order_id = (
        accessible_conversations(user)
        .filter(pk=conversation_id)
        .values_list("assignment__order_id", flat=True)
        .first()
    )
    if order_id is None:
        raise NotFound()

    # Assignment transitions lock Order before releasing its conversation.
    Order.objects.select_for_update().get(pk=order_id)
    conversation = (
        accessible_conversations(user)
        .select_for_update(of=("self",))
        .select_related("assignment__order__city")
        .filter(pk=conversation_id)
        .first()
    )
    if conversation is None:
        raise NotFound()
    return conversation


def messages_for(conversation):
    return conversation.messages.select_related("attachment").defer("attachment__local_content")


@transaction.atomic
def send_message(
    user, conversation_id, *, client_message_id, text="", attachment_id=None, correlation_id=None
):
    from hyzmat.notifications.events import enqueue_event

    conversation = _lock_conversation(user, conversation_id)
    existing = (
        messages_for(conversation).filter(sender=user, client_message_id=client_message_id).first()
    )
    if existing:
        attachment = getattr(existing, "attachment", None)
        if existing.text != text or getattr(attachment, "pk", None) != attachment_id:
            raise DomainError(
                "IDEMPOTENCY_CONFLICT",
                "Этот идентификатор уже использован для другого сообщения.",
                status_code=409,
            )
        return existing, False

    if conversation.assignment.released_at is not None:
        raise DomainError("INVALID_TRANSITION", "Чат закрыт для отправки.", status_code=409)
    if not text and attachment_id is None:
        raise DomainError("BAD_REQUEST", "Укажите текст сообщения или фотографию.")
    order = conversation.assignment.order
    if attachment_id and is_restricted(
        user, "uploads.create", region_id=order.city.region_id, category_id=order.category_id
    ):
        raise DomainError("FORBIDDEN_SCOPE", "Фотографии недоступны.", status_code=403)

    recent = conversation.messages.filter(
        sender=user, created_at__gt=timezone.now() - timedelta(minutes=1)
    )
    if recent.count() >= MESSAGES_PER_MINUTE:
        raise DomainError(
            "RATE_LIMITED", "Превышен лимит сообщений.", status_code=429, retryable=True
        )
    conversation.last_sequence += 1
    conversation.save(update_fields=["last_sequence"])
    message = Message.objects.create(
        conversation=conversation,
        sender=user,
        client_message_id=client_message_id,
        sequence=conversation.last_sequence,
        kind=MessageKind.IMAGE if attachment_id else MessageKind.TEXT,
        text=text,
    )
    attach_message_photo(message, user, attachment_id)
    enqueue_event(
        "message.created",
        entity_id=message.pk,
        entity_version=1,
        recipients=list(conversation.participants.values_list("user_id", flat=True)),
        payload={"conversation_id": str(conversation.pk)},
        order_id=conversation.assignment.order_id,
        conversation_id=conversation.pk,
        actor_id=user.pk,
        correlation_id=correlation_id,
    )
    return message, True


@transaction.atomic
def update_receipts(user, conversation_id, *, delivered_message_id=None, read_message_id=None):
    conversation = _lock_conversation(user, conversation_id)
    membership = conversation.participants.get(user=user)
    ids = {value for value in (delivered_message_id, read_message_id) if value is not None}
    positions = dict(conversation.messages.filter(pk__in=ids).values_list("id", "sequence"))
    if ids != positions.keys():
        raise NotFound()
    delivered = positions.get(delivered_message_id, 0)
    read = positions.get(read_message_id, 0)
    membership.delivered_sequence = max(membership.delivered_sequence, delivered, read)
    membership.read_sequence = max(membership.read_sequence, read)
    membership.save(update_fields=["delivered_sequence", "read_sequence"])
    return membership


def receipt_context(conversation, user):
    members = conversation.participants.all()
    own = None
    peer = None
    for member in members:
        if member.user_id == user.pk:
            own = member
        else:
            peer = member
    return {"actor_id": user.pk, "own": own, "peer": peer}
