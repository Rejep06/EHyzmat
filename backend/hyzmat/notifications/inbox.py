from uuid import UUID

from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from hyzmat.access_control.authorization import restricted_user_exists
from hyzmat.appointments.booking_models import AppointmentBooking, BookingStatus
from hyzmat.catalog.models import Workflow
from hyzmat.core.errors import DomainError
from hyzmat.orders.models import OrderAssignment

from .events import event_envelope
from .models import APPLICATION_TOPICS, PRIVATE_TOPICS, VACANCY_TOPICS, EventDelivery, EventTopic


def deliveries_for(user):
    from hyzmat.access_control.models import Restriction
    from hyzmat.calls.services import visible_calls
    from hyzmat.cases.services import visible_complaints
    from hyzmat.communications.services import accessible_conversations
    from hyzmat.insurance.services import visible_coverages
    from hyzmat.jobs.applications import visible_applications
    from hyzmat.jobs.chat import accessible_job_conversations
    from hyzmat.jobs.vacancy_models import Vacancy
    from hyzmat.orders.queries import visible_orders
    from hyzmat.reputation.models import RemedialVisit

    if not user or not user.is_authenticated or not user.is_active:
        return EventDelivery.objects.none()
    conversation_scope = accessible_conversations(user).filter(
        pk=OuterRef("event__conversation_id")
    )
    call_scope = visible_calls(user).filter(
        pk=OuterRef("event__entity_id"),
        conversation_id=OuterRef("event__conversation_id"),
        conversation__assignment__order_id=OuterRef("event__order_id"),
    )
    complaint_scope = visible_complaints(user).filter(pk=OuterRef("event__entity_id"))
    restriction_scope = Restriction.objects.filter(pk=OuterRef("event__entity_id"), user=user)
    coverage_scope = visible_coverages(user).filter(
        pk=OuterRef("event__entity_id"), order_id=OuterRef("event__order_id")
    )
    remedial_scope = RemedialVisit.objects.filter(
        Q(order__client=user) | Q(executor=user),
        pk=OuterRef("event__entity_id"),
        order_id=OuterRef("event__order_id"),
    )
    order_scope = visible_orders(user).filter(pk=OuterRef("event__order_id"))
    previous_staff = OrderAssignment.objects.filter(
        order_id=OuterRef("event__order_id"),
        order__workflow=Workflow.APPOINTMENT,
        executor=user,
    ).filter(
        ~restricted_user_exists(
            "appointments.read",
            user_id=user.pk,
            region_id=OuterRef("order__city__region_id"),
            category_id=OuterRef("order__category_id"),
        )
    )
    current_reminder = AppointmentBooking.objects.filter(
        pk=OuterRef("event__entity_id"),
        order_id=OuterRef("event__order_id"),
        version=OuterRef("event__entity_version"),
        status=BookingStatus.CONFIRMED,
        starts_at__gt=timezone.now(),
    )
    application_scope = visible_applications(user).filter(
        pk=OuterRef("event__application_id"), vacancy_id=OuterRef("event__vacancy_id")
    )
    vacancy_scope = (
        Vacancy.objects.filter(pk=OuterRef("event__vacancy_id"))
        .filter(
            Q(employer__owner=user)
            | Q(Exists(visible_applications(user).filter(vacancy_id=OuterRef("pk"))))
        )
        .filter(
            ~restricted_user_exists(
                "jobs.vacancies.read", user_id=user.pk, region_id=OuterRef("region_id")
            )
        )
    )
    job_conversation_scope = accessible_job_conversations(user).filter(
        pk=OuterRef("event__conversation_id"),
        application_id=OuterRef("event__application_id"),
        application__vacancy_id=OuterRef("event__vacancy_id"),
    )
    return (
        EventDelivery.objects.filter(recipient=user)
        .filter(
            Q(event__topic=EventTopic.MESSAGE_CREATED) & Q(Exists(conversation_scope))
            | Q(event__topic=EventTopic.CALL_UPDATED) & Q(Exists(call_scope))
            | (
                Q(event__conversation_id__isnull=True)
                & ~Q(
                    event__topic__in=(
                        *PRIVATE_TOPICS,
                        EventTopic.REMEDIAL_UPDATED,
                        EventTopic.COVERAGE_UPDATED,
                    )
                )
                & Q(Exists(order_scope))
            )
            | Q(event__topic=EventTopic.APPOINTMENT_RESCHEDULED) & Q(Exists(previous_staff))
            | Q(event__topic__in=APPLICATION_TOPICS) & Q(Exists(application_scope))
            | Q(event__topic__in=VACANCY_TOPICS) & Q(Exists(vacancy_scope))
            | Q(event__topic=EventTopic.JOB_MESSAGE_CREATED) & Q(Exists(job_conversation_scope))
            | Q(event__topic=EventTopic.COMPLAINT_UPDATED) & Q(Exists(complaint_scope))
            | Q(event__topic=EventTopic.RESTRICTION_UPDATED) & Q(Exists(restriction_scope))
            | Q(event__topic=EventTopic.REMEDIAL_UPDATED) & Q(Exists(remedial_scope))
            | Q(event__topic=EventTopic.COVERAGE_UPDATED) & Q(Exists(coverage_scope))
            | Q(event__topic=EventTopic.ENTITLEMENTS_CHANGED, event__entity_id=user.pk)
        )
        .filter(~Q(event__topic=EventTopic.APPOINTMENT_REMINDER) | Q(Exists(current_reminder)))
        .select_related("event")
        .order_by("pk")
    )


def delivery_position(user, event_id: UUID | None) -> int:
    if event_id is None:
        return 0
    position = (
        EventDelivery.objects.filter(recipient=user, event_id=event_id)
        .values_list("pk", flat=True)
        .first()
    )
    if position is None:
        raise DomainError("BAD_REQUEST", "Недействительный курсор событий.")
    return position


def read_deliveries(user, position: int, *, limit: int) -> list[tuple[int, dict]]:
    return [
        (delivery.pk, event_envelope(delivery.event))
        for delivery in deliveries_for(user).filter(pk__gt=position)[:limit]
    ]
