from django.db import transaction
from django.db.models import BigIntegerField, Exists, F, OuterRef, Value
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from hyzmat.access_control.access_reason import parse_access_purpose
from hyzmat.access_control.admin_scope import (
    ADMIN_PAGE_PARAMETERS,
    paginate_admin,
    require_scoped_action,
)
from hyzmat.access_control.authentication import require_recent_mfa
from hyzmat.access_control.authorization import has_permission, scoped_queryset
from hyzmat.access_control.models import Action
from hyzmat.access_control.views import CSRF, ERROR, AdminView
from hyzmat.audit.models import AuditEvent
from hyzmat.audit.services import record_admin_action, record_sensitive_access
from hyzmat.cases.models import CaseStatus
from hyzmat.cases.services import _lookup_complaint, staff_complaints
from hyzmat.catalog.models import Workflow
from hyzmat.geo.http import versioned_response
from hyzmat.taxi_tracking.models import TaxiPoint
from hyzmat.taxi_tracking.services import _shared_assignments, point_payload

from . import admin_serializers as dto
from . import commands
from .api_http import ETAG, ORDER_MUTATION_HEADERS, command_args, receipt, run_command, validated
from .models import Order, OrderAssignment
from .serializers import OrderCommandReceiptSerializer

TAG = ["admin-orders"]
READ_ERRORS = {400: ERROR, 401: ERROR, 403: ERROR, 404: ERROR}
CASE_CLOSED = (CaseStatus.RESOLVED, CaseStatus.REJECTED)


def scoped_orders(user, action=Action.ORDERS_ADMIN_READ):
    return scoped_queryset(
        Order.objects.filter(workflow__in=dto.OPERATIONAL_WORKFLOWS),
        user,
        action,
        region_field="city__region_id",
        category_field="category_id",
    )


def _list_projection(queryset):
    return queryset.select_related("city").annotate(
        assigned=Exists(
            OrderAssignment.objects.filter(order_id=OuterRef("pk"), released_at__isnull=True)
        )
    )


def _scoped_order(request, order_id, action=Action.ORDERS_ADMIN_READ):
    require_scoped_action(request.user, action)
    return get_object_or_404(_list_projection(scoped_orders(request.user, action)), pk=order_id)


def _active_assignment(order):
    return order.assignments.filter(released_at__isnull=True).first()


def _events(order):
    return order.events.all()


def _terms(order):
    no_return = Value(None, output_field=BigIntegerField())
    if order.workflow == Workflow.HOME_SERVICE:
        return order.agreements.annotate(return_amount_minor=no_return)
    if order.workflow == Workflow.DELIVERY:
        return order.delivery_agreements.all()
    return order.taxi_agreements.annotate(kind=Value("TRIP"), return_amount_minor=no_return)


def _complaints(user, order):
    return staff_complaints(user).filter(
        order=order, region_id=order.city.region_id, category_id=order.category_id
    )


def _case(request, order, case_id, *, assigned, lock=False):
    queryset = _complaints(request.user, order)
    if assigned:
        queryset = queryset.filter(dispute__assigned_to=request.user).exclude(
            dispute__status__in=CASE_CLOSED
        )
    return _lookup_complaint(queryset, case_id, lock=lock)


def _escalations(cases):
    return AuditEvent.objects.filter(
        action=Action.ORDERS_ADMIN_ESCALATE,
        target_type="Complaint",
        target_id__in=cases.values("pk"),
    )


def _can(user, order, action):
    return has_permission(
        user, action, region_id=order.city.region_id, category_id=order.category_id
    )


def _available_actions(user, order, cases):
    live = cases.filter(dispute__isnull=False).exclude(dispute__status__in=CASE_CLOSED)
    available = []
    if (
        _can(user, order, Action.ORDERS_ADMIN_ESCALATE)
        and live.exclude(pk__in=_escalations(cases).values("target_id")).exists()
    ):
        available.append("ESCALATE")
    if live.filter(dispute__assigned_to=user).exists():
        if _can(user, order, Action.ORDERS_ADMIN_CONTACTS_READ):
            available.append("READ_CONTACTS")
        if order.workflow == Workflow.TAXI and _can(user, order, Action.ORDERS_ADMIN_TRACKING_READ):
            available.append("READ_TRACKING")
    return available


def _order_detail(request, order):
    fields = dict(phase=None, outcome=None, service_kind=None, passenger_count=None)
    if order.workflow == Workflow.TAXI:
        taxi = getattr(order, "taxi", None)
        if taxi:
            fields.update(outcome=taxi.trip_outcome, passenger_count=taxi.passenger_count)
    elif order.workflow == Workflow.DELIVERY:
        delivery = getattr(order, "delivery", None)
        if delivery:
            fields.update(phase=delivery.phase, outcome=delivery.outcome)
    else:
        home = getattr(order, "home_service", None)
        if home:
            fields.update(phase=home.phase, service_kind=home.service_kind)
    cases = _complaints(request.user, order)
    return {
        "id": order.pk,
        "workflow": order.workflow,
        "status": order.status,
        "category_id": order.category_id,
        "assigned": order.assigned,
        "updated_at": order.updated_at,
        **fields,
        "status_version": order.status_version,
        "city": order.city,
        "public_number": order.public_number,
        "road_eta_seconds": None,
        "scheduled_at": order.scheduled_at,
        "scheduled_until": order.scheduled_until,
        "active_agreement_version": order.active_agreement_version,
        "pending_agreement_version": order.pending_agreement_version,
        "assignment": _active_assignment(order),
        "latest_events": _events(order).order_by("-occurred_at", "-id")[:20],
        "latest_terms": _terms(order).order_by("-version", "-id")[:20],
        "escalations": _escalations(cases).order_by("-created_at", "-id")[:20],
        "available_actions": _available_actions(request.user, order, cases),
    }


class AdminOrderListView(AdminView):
    @extend_schema(
        operation_id="adminListOrders",
        tags=TAG,
        parameters=[dto.AdminOrderFilterSerializer],
        responses={200: dto.AdminOrderPageSerializer, **READ_ERRORS},
        description="Operational orders for Taxi, Delivery and Home Service inside current grants.",
    )
    def get(self, request):
        require_scoped_action(request.user, Action.ORDERS_ADMIN_READ)
        filters = dto.AdminOrderFilterSerializer(data=request.query_params)
        filters.is_valid(raise_exception=True)
        names = {
            "workflow": "workflow",
            "region_id": "city__region_id",
            "category_id": "category_id",
            "status": "status",
            "updated_from": "updated_at__gte",
            "updated_to": "updated_at__lt",
        }
        queryset = _list_projection(scoped_orders(request.user)).filter(
            **{names[key]: val for key, val in filters.validated_data.items() if key in names}
        )
        rows, cursor = paginate_admin(request, queryset, ordering=("-updated_at", "-id"))
        return Response(dto.AdminOrderPageSerializer({"results": rows, "next_cursor": cursor}).data)


class AdminOrderDetailView(AdminView):
    @extend_schema(
        operation_id="adminGetOrder",
        tags=TAG,
        parameters=[ETAG],
        responses={200: dto.AdminOrderDetailSerializer, **READ_ERRORS},
        description="Scoped order details with recent safe history and nullable road ETA.",
    )
    def get(self, request, order_id):
        order = _scoped_order(request, order_id)
        return versioned_response(
            dto.AdminOrderDetailSerializer(_order_detail(request, order)).data,
            order.status_version,
        )


class AdminOrderEventsView(AdminView):
    @extend_schema(
        operation_id="adminListOrderEvents",
        tags=TAG,
        parameters=ADMIN_PAGE_PARAMETERS,
        responses={200: dto.AdminOrderEventPageSerializer, **READ_ERRORS},
        description="Safe event envelopes with no payload, actor, text or notes.",
    )
    def get(self, request, order_id):
        order = _scoped_order(request, order_id)
        rows, cursor = paginate_admin(request, _events(order), ordering=("-occurred_at", "-id"))
        return Response(
            dto.AdminOrderEventPageSerializer({"results": rows, "next_cursor": cursor}).data
        )


class AdminOrderTermsView(AdminView):
    @extend_schema(
        operation_id="adminListOrderTerms",
        tags=TAG,
        parameters=ADMIN_PAGE_PARAMETERS,
        responses={200: dto.AdminOrderTermPageSerializer, **READ_ERRORS},
        description="Immutable term versions and aggregate amounts in TMT minor units.",
    )
    def get(self, request, order_id):
        order = _scoped_order(request, order_id)
        rows, cursor = paginate_admin(request, _terms(order), ordering=("-version", "-id"))
        return Response(
            dto.AdminOrderTermPageSerializer({"results": rows, "next_cursor": cursor}).data
        )


@transaction.atomic
def _escalate(request, order_id, case_id, reason, *, actor, expected_version, idempotency_key):
    order = _scoped_order(request, order_id, Action.ORDERS_ADMIN_ESCALATE)
    _scoped_order(request, order_id)
    _case(request, order, case_id, assigned=False)
    require_recent_mfa(request)

    def operation():
        locked = commands.lock_order(order_id)
        _scoped_order(request, order_id, Action.ORDERS_ADMIN_ESCALATE)
        _scoped_order(request, order_id)
        require_recent_mfa(request)
        commands.expect_version(locked, expected_version)
        case = _case(request, locked, case_id, assigned=False, lock=True)
        if (
            case.dispute.status in CASE_CLOSED
            or _escalations(_complaints(actor, locked)).filter(target_id=case.pk).exists()
        ):
            raise commands.invalid_transition()
        record_admin_action(request, Action.ORDERS_ADMIN_ESCALATE, "Complaint", case.pk, reason)
        commands.bump_order(locked)
        _scoped_order(request, order_id, Action.ORDERS_ADMIN_ESCALATE)
        _scoped_order(request, order_id)
        _case(request, locked, case_id, assigned=False)
        require_recent_mfa(request)
        return locked

    result = commands.execute_command(
        actor=actor,
        command=Action.ORDERS_ADMIN_ESCALATE,
        idempotency_key=idempotency_key,
        payload={
            "order_id": order_id,
            "case_id": case_id,
            "reason": reason,
            "version": expected_version,
        },
        operation=operation,
    )
    if result.replayed:
        order = _scoped_order(request, order_id, Action.ORDERS_ADMIN_ESCALATE)
        _scoped_order(request, order_id)
        _case(request, order, case_id, assigned=False)
        require_recent_mfa(request)
    return result


class AdminOrderEscalateView(AdminView):
    @extend_schema(
        operation_id="adminEscalateOrder",
        tags=TAG,
        parameters=[CSRF, *ORDER_MUTATION_HEADERS],
        request=dto.AdminOrderCaseReasonSerializer,
        responses={
            200: OrderCommandReceiptSerializer,
            **READ_ERRORS,
            409: ERROR,
            412: ERROR,
            428: ERROR,
        },
        description=(
            "Record one escalation to a scoped existing open complaint. "
            "Preserves terms and order state."
        ),
    )
    def post(self, request, order_id):
        return receipt(
            run_command(
                request,
                _escalate,
                request,
                order_id,
                **validated(dto.AdminOrderCaseReasonSerializer, request),
                **command_args(request),
            )
        )


def _contacts(order):
    contacts = [{"role": "CLIENT", "phone": order.client.phone}]
    assignment = _active_assignment(order)
    if assignment is not None:
        contacts.append({"role": "EXECUTOR", "phone": assignment.executor.phone})
    delivery = getattr(order, "delivery", None)
    if delivery:
        for role, contact in (("SENDER", delivery.sender), ("RECIPIENT", delivery.recipient)):
            phone = contact.get("phone") if isinstance(contact, dict) else None
            if isinstance(phone, str) and phone:
                contacts.append({"role": role, "phone": phone})
    return {"contacts": contacts}


def _tracking(order):
    now = timezone.now()
    point = (
        TaxiPoint.objects.filter(
            assignment__in=_shared_assignments().filter(order=order),
            driver_id=F("assignment__executor_id"),
            expires_at__gt=now,
        )
        .order_by("-captured_at", "-received_at", "-id")
        .first()
    )
    return {"position": point_payload(point, now)}


class AdminOrderPrivateView(AdminView):
    action = None
    projection = None
    serializer = None

    @transaction.atomic
    def post(self, request, order_id):
        data = parse_access_purpose(request, dto.AdminOrderProtectedReadSerializer)
        order = _scoped_order(request, order_id, self.action)
        _scoped_order(request, order_id)
        case = _case(request, order, data["case_id"], assigned=True, lock=True)
        require_recent_mfa(request)
        if self.action == Action.ORDERS_ADMIN_TRACKING_READ and order.workflow != Workflow.TAXI:
            raise NotFound()
        payload = self.projection(order)
        _scoped_order(request, order_id, self.action)
        _scoped_order(request, order_id)
        _case(request, order, case.pk, assigned=True)
        require_recent_mfa(request)
        record_sensitive_access(
            request, self.action, "Order", order.pk, reason=data["reason"], case_id=case.pk
        )
        return Response(self.serializer(payload).data, headers={"Cache-Control": "no-store"})


class AdminOrderContactsView(AdminOrderPrivateView):
    action = Action.ORDERS_ADMIN_CONTACTS_READ
    projection = staticmethod(_contacts)
    serializer = dto.AdminOrderContactsSerializer

    @extend_schema(
        operation_id="adminReadOrderContacts",
        tags=TAG,
        parameters=[CSRF],
        request=dto.AdminOrderProtectedReadSerializer,
        responses={200: dto.AdminOrderContactsSerializer, **READ_ERRORS},
        description="Audited contact read for an assigned open case. Requires recent MFA.",
    )
    def post(self, request, order_id):
        return super().post(request, order_id)


class AdminOrderTrackingView(AdminOrderPrivateView):
    action = Action.ORDERS_ADMIN_TRACKING_READ
    projection = staticmethod(_tracking)
    serializer = dto.AdminOrderTrackingSerializer

    @extend_schema(
        operation_id="adminReadOrderTracking",
        tags=TAG,
        parameters=[CSRF],
        request=dto.AdminOrderProtectedReadSerializer,
        responses={200: dto.AdminOrderTrackingSerializer, **READ_ERRORS},
        description=(
            "Audited latest unexpired live taxi position for an assigned open case. "
            "Requires recent MFA."
        ),
    )
    def post(self, request, order_id):
        return super().post(request, order_id)
