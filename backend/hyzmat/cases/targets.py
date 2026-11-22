from django.contrib.auth import get_user_model
from django.db.models import Exists, OuterRef, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.appointments.booking_models import AppointmentBooking
from hyzmat.catalog.models import Category, Workflow
from hyzmat.core.errors import DomainError
from hyzmat.geo.models import Region
from hyzmat.jobs.application_models import JobApplication
from hyzmat.jobs.vacancies import viewed_vacancies
from hyzmat.jobs.vacancy_models import Vacancy, VacancyView
from hyzmat.orders.models import Order, OrderAssignment, OrderStatus

from .models import CaseTarget

HISTORY_LIMIT = 25


def _timeline(events, project):
    return [project(event) for event in reversed(list(events[:HISTORY_LIMIT]))]


def _order_target(actor, target_id):
    appointment_access = AppointmentBooking.objects.filter(order_id=OuterRef("pk")).filter(
        Q(order__client=actor)
        | Q(service__branch__provider__owner=actor)
        | Q(resource__executor=actor)
    )
    assigned = OrderAssignment.objects.filter(
        order_id=OuterRef("pk"), search_round__number=OuterRef("search_round"), executor=actor
    )
    appointment = Q(workflow=Workflow.APPOINTMENT)
    orders = Order.objects.exclude(status=OrderStatus.DRAFT).filter(
        (appointment & Q(Exists(appointment_access)))
        | (~appointment & (Q(client=actor) | Q(Exists(assigned))))
    )
    order = get_object_or_404(
        orders.select_related("city").select_for_update(of=("self",)), pk=target_id
    )
    if order.workflow == Workflow.APPOINTMENT:
        booking = get_object_or_404(
            AppointmentBooking.objects.select_related("service__branch__provider", "resource"),
            order=order,
        )
        owner_id = booking.service.branch.provider.owner_id
        if actor.pk not in (order.client_id, owner_id, booking.resource.executor_id):
            raise NotFound()
        other = owner_id if actor.pk == order.client_id else order.client_id
    else:
        executor = (
            order.assignments.filter(search_round__number=order.search_round)
            .order_by("-assigned_at", "-pk")
            .values_list("executor_id", flat=True)
            .first()
        )
        if actor.pk not in (order.client_id, executor):
            raise NotFound()
        other = executor if actor.pk == order.client_id else order.client_id
    scope = {
        "order": order,
        "region_id": order.city.region_id,
        "category_id": order.category_id,
        "reported_user_id": other if other != actor.pk else None,
    }
    context = {
        "version": order.status_version,
        "status": order.status,
        "history": _timeline(
            order.events.order_by("-occurred_at", "-pk"),
            lambda event: {
                "type": event.type,
                "version": event.order_version,
                "occurred_at": event.occurred_at.isoformat(),
            },
        ),
    }
    return scope, context


def _vacancy_target(actor, target_id):
    # A saved view or own application permits reporting an expired/closed advert.
    previously_seen = VacancyView.objects.filter(vacancy_id=OuterRef("pk"), viewer=actor)
    previously_applied = JobApplication.objects.filter(vacancy_id=OuterRef("pk"), candidate=actor)
    vacancies = Vacancy.objects.exclude(employer__owner=actor).filter(
        Q(pk__in=viewed_vacancies(actor).values("pk"))
        | Q(Exists(previously_seen))
        | Q(Exists(previously_applied))
    )
    vacancy = get_object_or_404(
        vacancies.select_related("employer").select_for_update(of=("self",)), pk=target_id
    )
    return (
        {
            "vacancy": vacancy,
            "region_id": vacancy.region_id,
            "reported_user_id": vacancy.employer.owner_id,
        },
        {
            "version": vacancy.version,
            "status": vacancy.status,
            "publication_revision": vacancy.revision,
        },
    )


def _application_target(actor, target_id):
    # Case reporting survives a jobs read restriction, subject to actual participation.
    application = get_object_or_404(
        JobApplication.objects.filter(Q(candidate=actor) | Q(vacancy__employer__owner=actor))
        .select_related("vacancy__employer")
        .select_for_update(of=("self",)),
        pk=target_id,
    )
    vacancy = application.vacancy
    other = (
        vacancy.employer.owner_id
        if actor.pk == application.candidate_id
        else application.candidate_id
    )
    return (
        {
            "vacancy": vacancy,
            "application": application,
            "region_id": vacancy.region_id,
            "reported_user_id": other,
        },
        {
            "status": application.status,
            "version": application.version,
            "history": _timeline(
                application.status_events.order_by("-version"),
                lambda event: {
                    "status": event.status,
                    "version": event.version,
                    "occurred_at": event.created_at.isoformat(),
                },
            ),
        },
    )


def complaint_target(actor, target, target_id, region_id):
    if target != CaseTarget.CATEGORY and region_id is not None:
        raise DomainError("BAD_REQUEST", "Регион указывается только для жалобы на категорию.")
    if target == CaseTarget.ORDER:
        return _order_target(actor, target_id)
    if target == CaseTarget.JOB_APPLICATION:
        return _application_target(actor, target_id)
    if target == CaseTarget.VACANCY:
        return _vacancy_target(actor, target_id)
    if target == CaseTarget.CATEGORY:
        category = get_object_or_404(Category.objects.filter(is_published=True), pk=target_id)
        if region_id is not None:
            get_object_or_404(Region, pk=region_id)
        return {"category": category, "region_id": region_id}, {"version": category.version}
    if target == CaseTarget.ACCOUNT:
        other = get_object_or_404(get_user_model().objects.exclude(pk=actor.pk), pk=target_id)
        return {"reported_user": other}, {}
    raise DomainError("BAD_REQUEST", "Неизвестный тип предмета жалобы.")


def stamped_context(context):
    return {**context, "captured_at": timezone.now().isoformat()}
