from django.db.models import Case, Exists, OuterRef, Q, Value, When
from django.shortcuts import get_object_or_404
from django.utils import timezone

from hyzmat.access_control.authorization import restricted_actions, restricted_user_exists
from hyzmat.catalog.models import AssignmentMode, Workflow
from hyzmat.core.errors import DomainError
from hyzmat.delivery import projections as delivery_projections
from hyzmat.executors.models import ExecutorProfile
from hyzmat.home_services.models import AgreementKind, HomeServicePhase
from hyzmat.home_services.services import CHANGEABLE_STATUSES
from hyzmat.taxi.models import OfferStatus
from hyzmat.taxi.services import CHANGEABLE_STATUSES as TAXI_CHANGEABLE_STATUSES

from .models import Invitation, InvitationStatus, Order, OrderAssignment, OrderStatus

CLIENT = "CLIENT"
EXECUTOR = "EXECUTOR"
INVITED_EXECUTOR = "INVITED_EXECUTOR"


def _assignments_for_round(order_id, number):
    return OrderAssignment.objects.filter(order_id=order_id, search_round__number=number)


def _active_invitations_for_round(order_id, number):
    return Invitation.objects.filter(
        order_id=order_id,
        search_round__number=number,
        search_round__closed_at__isnull=True,
        status=InvitationStatus.PENDING,
        expires_at__gt=timezone.now(),
    )


def visible_orders(actor):
    if not actor or not actor.is_authenticated or not actor.is_active:
        return Order.objects.none()
    from hyzmat.appointments.booking import visible_bookings

    appointment = Q(workflow=Workflow.APPOINTMENT)
    booking_access = Exists(visible_bookings(actor).filter(order_id=OuterRef("pk")))
    assigned = _assignments_for_round(OuterRef("pk"), OuterRef("search_round")).filter(
        executor_id=actor.pk
    )
    invited = _active_invitations_for_round(OuterRef("pk"), OuterRef("search_round")).filter(
        executor_id=actor.pk
    )
    return (
        Order.objects.filter(
            Q(workflow__in=(Workflow.HOME_SERVICE, Workflow.TAXI, Workflow.DELIVERY))
            | (appointment & Q(booking_access))
        )
        .annotate(
            viewer_role=Case(
                When(client_id=actor.pk, then=Value(CLIENT)),
                When(appointment | Q(Exists(assigned)), then=Value(EXECUTOR)),
                When(
                    Exists(invited)
                    & ~restricted_user_exists(
                        "executor.orders.accept",
                        user_id=actor.pk,
                        region_id=OuterRef("city__region_id"),
                        category_id=OuterRef("category_id"),
                    )
                    & ~restricted_user_exists(
                        "orders.create",
                        user_id=OuterRef("client_id"),
                        region_id=OuterRef("city__region_id"),
                        category_id=OuterRef("category_id"),
                    ),
                    status__in=(OrderStatus.SEARCHING, OrderStatus.NEGOTIATING),
                    then=Value(INVITED_EXECUTOR),
                ),
            )
        )
        .filter(viewer_role__isnull=False)
    )


def get_visible_order(order_id, actor, *, participants_only=False):
    queryset = visible_orders(actor)
    if participants_only:
        queryset = queryset.exclude(viewer_role=INVITED_EXECUTOR)
    return get_object_or_404(
        queryset.select_related(
            "home_service", "taxi", "delivery", "appointment", "city", "category_config"
        ),
        pk=order_id,
    )


def _participant_order_ids(actor):
    return visible_orders(actor).exclude(viewer_role=INVITED_EXECUTOR).values("pk")


def _agreements_for(order):
    if order.workflow == Workflow.TAXI:
        return order.taxi_agreements
    if order.workflow == Workflow.DELIVERY:
        return order.delivery_agreements
    return order.agreements


def agreement_history(order, actor):
    if order.workflow == Workflow.APPOINTMENT:
        return order.agreements.none()
    queryset = _agreements_for(order).filter(order_id__in=_participant_order_ids(actor))
    if order.viewer_role == EXECUTOR:
        round_ = order.search_rounds.get(number=order.search_round)
        queryset = queryset.filter(version__gte=round_.agreement_version)
        if order.workflow == Workflow.TAXI:
            queryset = queryset.filter(
                Q(offer__isnull=True) | Q(offer__invitation__executor_id=actor.pk)
            )
    if order.workflow == Workflow.TAXI:
        return queryset.prefetch_related("acceptances")
    if order.workflow == Workflow.DELIVERY:
        return queryset.select_related("order__delivery").prefetch_related("acceptances")
    return queryset.prefetch_related("line_items", "acceptances")


def event_history(order, actor):
    queryset = order.events.filter(order_id__in=_participant_order_ids(actor))
    if order.viewer_role == EXECUTOR and order.workflow != Workflow.APPOINTMENT:
        round_ = order.search_rounds.get(number=order.search_round)
        queryset = queryset.filter(occurred_at__gte=round_.started_at)
        if order.workflow == Workflow.TAXI:
            queryset = queryset.filter(~Q(type="offer.created") | Q(actor_id=actor.pk))
    return queryset


def _client_actions(order):
    status = order.status
    actions = ["publish"] if status == OrderStatus.DRAFT else []
    if status in {
        OrderStatus.DRAFT,
        OrderStatus.SEARCHING,
        OrderStatus.ASSIGNED,
        OrderStatus.EN_ROUTE,
        OrderStatus.ARRIVED,
        OrderStatus.EXPIRED,
    }:
        actions.append("cancel")
    if status in {
        OrderStatus.SEARCHING,
        OrderStatus.ASSIGNED,
        OrderStatus.EN_ROUTE,
        OrderStatus.ARRIVED,
        OrderStatus.EXPIRED,
    } or (status == OrderStatus.CANCELLED and order.search_round > 0):
        actions.append("reopen-search")
    if status == OrderStatus.AWAITING_CONFIRMATION:
        actions.append("confirm-completion")
    return actions


def _executor_actions(order, pending):
    status, phase = order.status, order.home_service.phase
    actions = []
    if status in {OrderStatus.ASSIGNED, OrderStatus.EN_ROUTE, OrderStatus.ARRIVED}:
        actions.append("cancel")
    if status == OrderStatus.ASSIGNED:
        actions.append("en-route")
    if status in {OrderStatus.ASSIGNED, OrderStatus.EN_ROUTE}:
        actions.append("arrive")
    if pending is None:
        if status == OrderStatus.ARRIVED or (
            status == OrderStatus.IN_PROGRESS and phase == HomeServicePhase.WORK_APPROVED
        ):
            actions.append("start")
        if status == OrderStatus.IN_PROGRESS and phase in {
            HomeServicePhase.DIAGNOSTICS_IN_PROGRESS,
            HomeServicePhase.DIAGNOSTICS_COMPLETE,
            HomeServicePhase.WORK_IN_PROGRESS,
        }:
            actions.append("complete")
    return actions


def _order_actions(order, actor, active, pending):
    from .matching import verify_candidate

    role, status = order.viewer_role, order.status
    if role == INVITED_EXECUTOR:
        try:
            verify_candidate(order, actor, timezone.now())
        except DomainError:
            return ["decline"]
        return ["accept", "decline"]

    actions = _client_actions(order) if role == CLIENT else _executor_actions(order, pending)
    blocked = restricted_actions(
        actor,
        {"orders.create", "orders.agreements.propose", "orders.agreements.respond"},
        region_id=order.city.region_id,
        category_id=order.category_id,
    )
    if "orders.create" in blocked:
        actions = [action for action in actions if action not in {"publish", "reopen-search"}]
    if status in CHANGEABLE_STATUSES and active:
        phase = order.home_service.phase
        can_propose = active.kind == AgreementKind.WORK or (
            role == EXECUTOR
            and phase
            in {HomeServicePhase.DIAGNOSTICS_IN_PROGRESS, HomeServicePhase.DIAGNOSTICS_COMPLETE}
        )
        if can_propose and pending is None and "orders.agreements.propose" not in blocked:
            actions.append("propose-agreement")
        if pending and "orders.agreements.respond" not in blocked:
            if not pending.acceptances.filter(side=role).exists():
                actions.append("accept-agreement")
            actions.append("reject-agreement")
    return actions


def _taxi_actions(order, actor, active, pending, invitation):
    from .matching import verify_candidate

    role, status = order.viewer_role, order.status
    now = timezone.now()
    if role == INVITED_EXECUTOR:
        if invitation is None:
            return []
        try:
            verify_candidate(order, actor, now, executor_service_id=invitation.executor_service_id)
        except DomainError:
            return ["decline"]
        if order.assignment_mode == AssignmentMode.BIDDING:
            return ["decline"] if hasattr(invitation, "taxi_offer") else ["make-offer", "decline"]
        return ["accept", "decline"]

    if role == CLIENT:
        actions = _client_actions(order)
        if status == OrderStatus.NEGOTIATING:
            actions.extend(("cancel", "reopen-search"))
            if order.invitations.filter(
                search_round__number=order.search_round,
                search_round__closed_at__isnull=True,
                search_round__expires_at__gt=now,
                status=InvitationStatus.PENDING,
                expires_at__gt=now,
                taxi_offer__status=OfferStatus.OPEN,
                taxi_offer__expires_at__gt=now,
            ).exists():
                actions.append("select-offer")
    else:
        actions = (
            ["cancel"] if status in TAXI_CHANGEABLE_STATUSES - {OrderStatus.IN_PROGRESS} else []
        )
        next_action = {
            OrderStatus.ASSIGNED: "en-route",
            OrderStatus.EN_ROUTE: "arrive",
            OrderStatus.ARRIVED: "start",
            OrderStatus.IN_PROGRESS: "complete",
        }.get(status)
        if next_action and (pending is None or next_action in {"en-route", "arrive", "complete"}):
            actions.append(next_action)

    if (
        role == CLIENT
        and status == OrderStatus.CANCELLED
        and order.search_round == 0
        and order.events.filter(type="order.published").exists()
    ):
        actions.append("reopen-search")

    blocked = restricted_actions(
        actor,
        {"orders.create", "orders.agreements.propose", "orders.agreements.respond"},
        region_id=order.city.region_id,
        category_id=order.category_id,
    )
    if "orders.create" in blocked:
        actions = [action for action in actions if action not in {"publish", "reopen-search"}]
    if status in TAXI_CHANGEABLE_STATUSES and active:
        if pending is None and "orders.agreements.propose" not in blocked:
            actions.append("propose-agreement")
        if (
            pending
            and "orders.agreements.respond" not in blocked
            and not pending.acceptances.filter(side=role).exists()
        ):
            actions.extend(("accept-agreement", "reject-agreement"))
    return actions


def _detail_projection(detail, participant):
    return {
        "service_kind": detail.service_kind,
        "phase": detail.phase,
        "description": detail.description if participant else None,
        "address": detail.address if participant else None,
        "landmark": detail.landmark if participant else None,
        "cleaning_type": detail.cleaning_type if participant else None,
        "approximate_area_sq_m": detail.approximate_area_sq_m,
        "rooms_count": detail.rooms_count,
        "additional_tasks": detail.additional_tasks if participant else [],
        "provide_supplies": detail.provide_supplies,
        "diagnostic_report": detail.diagnostic_report if participant else None,
        "completion_report": detail.completion_report if participant else None,
        "completion_note": detail.completion_note if participant else None,
        "diagnostics_only_completed": detail.diagnostics_only_completed,
    }


def route_area(point):
    latitude, longitude = point.get("latitude"), point.get("longitude")
    if latitude is None or longitude is None:
        return None
    return {"latitude": round(latitude, 2), "longitude": round(longitude, 2)}


def _taxi_detail_projection(detail, participant):
    return {
        "passenger_count": detail.passenger_count,
        "luggage_count": detail.luggage_count,
        "pickup_area": route_area(detail.pickup),
        "dropoff_area": route_area(detail.dropoff),
        **{
            field: getattr(detail, field) if participant else None
            for field in (
                "pickup",
                "dropoff",
                "comment",
                "en_route_at",
                "arrived_at",
                "started_at",
                "ended_at",
                "cancelled_at",
                "cancel_reason",
                "early_end_reason",
                "completion_report",
                "trip_outcome",
                "reported_amount_minor",
                "settled_amount_minor",
            )
        },
        "driver": (detail.driver_snapshot or None) if participant else None,
        "vehicle": (detail.vehicle_snapshot or None) if participant else None,
    }


def _invitation_projection(invitation, terms, *, home_service):
    if invitation is None:
        return None
    summary = {
        "search_round": invitation.search_round.number,
        "agreement_version": invitation.agreement_version,
        "expires_at": invitation.expires_at,
        "amount_minor": terms.amount_minor if terms else None,
    }
    if home_service:
        summary.update(
            kind=terms.kind if terms else None,
            diagnostic_fee_minor=terms.snapshot["diagnostic_fee_minor"] if terms else None,
            work_amount_minor=terms.snapshot["work_amount_minor"] if terms else None,
        )
    return summary


def order_snapshot(order, actor):
    from hyzmat.communications.attachments import list_order_photos

    participant = order.viewer_role != INVITED_EXECUTOR
    taxi = order.workflow == Workflow.TAXI
    delivery = order.workflow == Workflow.DELIVERY
    owner = order.viewer_role == CLIENT
    courier = (
        delivery
        and order.viewer_role == EXECUTOR
        and delivery_projections.active_courier(order, actor)
    )
    private = (owner or courier) if delivery else participant
    versions = {order.active_agreement_version, order.pending_agreement_version} - {None}
    invitation = None
    if not participant:
        invitation = (
            _active_invitations_for_round(order.id, order.search_round)
            .filter(executor_id=actor.pk)
            .select_related("search_round")
            .first()
        )
        if invitation:
            versions.add(invitation.agreement_version)
    agreements = {
        agreement.version: agreement
        for agreement in _agreements_for(order).filter(version__in=versions)
    }
    active = agreements.get(order.active_agreement_version)
    pending = agreements.get(order.pending_agreement_version)
    invite_terms = agreements.get(invitation.agreement_version) if invitation else None
    executor_profile_id = None
    if participant and taxi:
        executor_profile_id = order.taxi.driver_snapshot.get("profile_id")
    elif participant:
        executor_id = (
            _assignments_for_round(order.id, order.search_round)
            .order_by("-assigned_at", "-pk")
            .values_list("executor_id", flat=True)
            .first()
        )
        if executor_id:
            executor_profile_id = (
                ExecutorProfile.objects.filter(user_id=executor_id)
                .values_list("pk", flat=True)
                .first()
            )

    common = {
        **{
            field: getattr(order, field)
            for field in (
                "id",
                "public_number",
                "workflow",
                "status",
                "status_version",
                "search_round",
                "assignment_mode",
                "pricing_model",
                "category_id",
                "city_id",
                "service_area_id",
                "scheduled_at",
                "scheduled_until",
                "created_at",
                "updated_at",
                "viewer_role",
            )
        },
        "executor_profile_id": executor_profile_id,
        "active_agreement_version": order.active_agreement_version if participant else None,
        "active_amount_minor": active.amount_minor if participant and active else None,
        "pending_agreement_version": order.pending_agreement_version if participant else None,
        "catalog_config_version": (
            order.category_config.version if participant and order.category_config_id else None
        ),
        "custom_fields": order.custom_fields if private else None,
        "currency": "TMT",
        "invitation": _invitation_projection(
            invitation, invite_terms, home_service=order.workflow == Workflow.HOME_SERVICE
        ),
    }
    if taxi:
        return {
            **common,
            "detail": _taxi_detail_projection(order.taxi, participant),
            "dispatch_at": order.dispatch_at,
            "pending_amount_minor": pending.amount_minor if participant and pending else None,
            "available_actions": [action for action in _taxi_actions(order, actor, active, pending, invitation)
                                  if action != "reopen-search" or not order.taxi.pricing_snapshot],
        }
    if delivery:
        terms = active or pending or invite_terms
        return {
            **common,
            "detail": delivery_projections.detail_projection(order, private=private, owner=owner),
            "payer": terms.snapshot["payer"] if terms else None,
            "pending_amount_minor": pending.amount_minor if private and pending else None,
            "return_amount_minor": active.return_amount_minor if active else None,
            "return_payer": active.snapshot["return_payer"] if active else None,
            "available_actions": delivery_projections.actions_for(
                order,
                actor,
                owner=owner,
                courier=courier,
                participant=participant,
                pending=pending,
                invitation=invitation,
                client_actions=_client_actions(order) if owner else [],
            ),
        }
    return {
        **common,
        "detail": _detail_projection(order.home_service, participant),
        "completion_outcome": order.completion_outcome if participant else None,
        "completion_due_at": order.completion_due_at if participant else None,
        "photos": list_order_photos(order, actor) if participant else [],
        "available_actions": (
            _order_actions(order, actor, active, pending) if participant or invitation else []
        ),
    }
