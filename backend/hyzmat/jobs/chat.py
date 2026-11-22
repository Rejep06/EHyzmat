from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import OuterRef, Q
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.access_control.authorization import restricted_user_exists
from hyzmat.core.errors import DomainError

from .application_models import JobApplication, JobApplicationStatus
from .chat_models import (
    MAX_JOB_MESSAGE_LENGTH,
    JobConversation,
    JobConversationParticipant,
    JobMessage,
)
from .vacancy_models import EmployerStatus, Vacancy

CHAT_ACTION = "chat.use"
MESSAGES_PER_MINUTE = 40
READ_ONLY_STATES = (JobApplicationStatus.WITHDRAWN, JobApplicationStatus.REJECTED)


@transaction.atomic
def create_job_conversation(application):
    conversation, created = JobConversation.objects.get_or_create(application=application)
    if created:
        JobConversationParticipant.objects.bulk_create(
            [
                JobConversationParticipant(conversation=conversation, user_id=user_id)
                for user_id in (application.candidate_id, application.vacancy.employer.owner_id)
            ]
        )
    return conversation


def accessible_job_conversations(user):
    if not user or not user.is_authenticated or not user.is_active:
        return JobConversation.objects.none()
    active = get_user_model().Status.ACTIVE
    return JobConversation.objects.filter(
        Q(application__candidate=user, application__candidate__status=active)
        | Q(
            application__vacancy__employer__owner=user,
            application__vacancy__employer__owner__status=active,
        ),
        participants__user=user,
    ).filter(~_blocked(user.pk))


def _blocked(user_id):
    region = OuterRef("application__vacancy__region_id")
    return (
        Q(restricted_user_exists(CHAT_ACTION, user_id=user_id, region_id=region))
        | Q(restricted_user_exists("jobs.chat.use", user_id=user_id, region_id=region))
        | Q(restricted_user_exists("jobs.applications.read", user_id=user_id, region_id=region))
    )


def list_job_conversations(user):
    active = get_user_model().Status.ACTIVE
    return (
        accessible_job_conversations(user)
        .select_related("application")
        .annotate(
            can_send=(
                ~Q(application__status__in=READ_ONLY_STATES)
                & ~Q(application__vacancy__employer__status=EmployerStatus.SUSPENDED)
                & Q(
                    application__candidate__status=active,
                    application__vacancy__employer__owner__status=active,
                )
                & ~_blocked(OuterRef("application__candidate_id"))
                & ~_blocked(OuterRef("application__vacancy__employer__owner_id"))
            )
        )
    )


def get_job_conversation(user, conversation_id):
    conversation = list_job_conversations(user).filter(pk=conversation_id).first()
    if conversation is None:
        raise NotFound()
    return conversation


def _lock_conversation(user, conversation_id):
    context = (
        accessible_job_conversations(user)
        .filter(pk=conversation_id)
        .values_list("application__vacancy_id", "application_id")
        .first()
    )
    if context is None:
        raise NotFound()
    vacancy_id, application_id = context
    # Application changes take the vacancy lock first, including withdrawal.
    Vacancy.objects.select_for_update(no_key=True).get(pk=vacancy_id)
    JobApplication.objects.select_for_update(no_key=True).get(pk=application_id)
    conversation = (
        list_job_conversations(user)
        .select_for_update(of=("self",), no_key=True)
        .filter(pk=conversation_id)
        .first()
    )
    if conversation is None:
        raise NotFound()
    return conversation


@transaction.atomic
def send_job_message(user, conversation_id, *, client_message_id, text, correlation_id=None):
    from hyzmat.notifications.events import enqueue_event

    if not isinstance(text, str) or not 1 <= len(text.strip()) <= MAX_JOB_MESSAGE_LENGTH:
        raise DomainError("BAD_REQUEST", "Укажите текст сообщения допустимой длины.")
    text = text.strip()
    conversation = _lock_conversation(user, conversation_id)
    existing = conversation.messages.filter(
        sender=user, client_message_id=client_message_id
    ).first()
    if existing:
        if existing.text != text:
            raise DomainError(
                "IDEMPOTENCY_CONFLICT",
                "Этот идентификатор уже использован для другого сообщения.",
                status_code=409,
            )
        return existing, False
    if not conversation.can_send:
        raise DomainError("INVALID_TRANSITION", "Чат закрыт для отправки.", status_code=409)

    recent = conversation.messages.filter(
        sender=user, created_at__gt=timezone.now() - timedelta(minutes=1)
    )
    if recent.count() >= MESSAGES_PER_MINUTE:
        raise DomainError(
            "RATE_LIMITED", "Превышен лимит сообщений.", status_code=429, retryable=True
        )
    conversation.last_sequence += 1
    conversation.save(update_fields=["last_sequence"])
    message = JobMessage.objects.create(
        conversation=conversation,
        sender=user,
        client_message_id=client_message_id,
        sequence=conversation.last_sequence,
        text=text,
    )
    enqueue_event(
        "job.message.created",
        entity_id=message.pk,
        entity_version=1,
        recipients=conversation.participants.values_list("user_id", flat=True),
        vacancy_id=conversation.application.vacancy_id,
        application_id=conversation.application_id,
        conversation_id=conversation.pk,
        actor_id=user.pk,
        correlation_id=correlation_id,
    )
    return message, True


@transaction.atomic
def update_job_receipts(user, conversation_id, *, delivered_message_id=None, read_message_id=None):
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
    own, peer = None, None
    for member in conversation.participants.all():
        if member.user_id == user.pk:
            own = member
        else:
            peer = member
    return {
        "actor_id": user.pk,
        "candidate_id": conversation.application.candidate_id,
        "own": own,
        "peer": peer,
    }
