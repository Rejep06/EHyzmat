from collections.abc import Mapping

from drf_spectacular.utils import OpenApiExample, extend_schema, extend_schema_view
from rest_framework.exceptions import NotFound
from rest_framework.views import APIView

from hyzmat.catalog.models import AssignmentMode, Workflow
from hyzmat.core.errors import DomainError
from hyzmat.core.views import ErrorEnvelopeSerializer
from hyzmat.delivery import serializers as delivery_dto
from hyzmat.delivery import services as delivery_services
from hyzmat.delivery.models import DeliveryAgreement
from hyzmat.geo.http import IDEMPOTENCY_KEY, PAGE_PARAMS, command_key, versioned_response
from hyzmat.home_services import services as home_services
from hyzmat.taxi import offers as taxi_offers
from hyzmat.taxi import services as taxi_services
from hyzmat.taxi.models import TaxiAgreement

from . import serializers as dto
from .api_http import (
    ETAG,
    ORDER_MUTATION_HEADERS,
    command_args,
    order_page,
    receipt,
    run_command,
    validated,
)
from .appointment_serializers import (
    AppointmentMixedOrderPageSerializer,
    AppointmentOrderListItemSerializer,
    AppointmentOrderSummarySerializer,
)
from .models import Order
from .queries import (
    agreement_history,
    event_history,
    get_visible_order,
    order_snapshot,
    visible_orders,
)

READ_ERRORS = {
    400: ErrorEnvelopeSerializer,
    401: ErrorEnvelopeSerializer,
    403: ErrorEnvelopeSerializer,
    404: ErrorEnvelopeSerializer,
}
CREATE_ERRORS = {**READ_ERRORS, 409: ErrorEnvelopeSerializer, 429: ErrorEnvelopeSerializer}
COMMAND_ERRORS = {
    **CREATE_ERRORS,
    412: ErrorEnvelopeSerializer,
    428: ErrorEnvelopeSerializer,
}
ORDER_RECEIPT = {200: dto.OrderCommandReceiptSerializer, **COMMAND_ERRORS}


class OrderCollectionView(APIView):
    @extend_schema(
        operation_id="listMyOrders",
        tags=["orders"],
        parameters=[*PAGE_PARAMS, dto.OrderListFiltersSerializer],
        responses={
            200: dto.AnyOrderVariant(
                "MyOrderPage",
                [
                    dto.OrderPageSerializer,
                    dto.MixedOrderPageSerializer,
                    delivery_dto.DeliveryMixedOrderPageSerializer,
                    AppointmentMixedOrderPageSerializer,
                ],
            ),
            **READ_ERRORS,
        },
        description="Orders visible to the customer, assigned executor or current invitee.",
    )
    def get(self, request):
        filters = dto.OrderListFiltersSerializer(data=request.query_params)
        filters.is_valid(raise_exception=True)
        criteria = dict(filters.validated_data)
        role = criteria.pop("role", None)
        queryset = (
            visible_orders(request.user)
            .filter(**criteria)
            .select_related("delivery", "appointment")
        )
        if role:
            queryset = queryset.filter(viewer_role=role)
        return order_page(
            request,
            queryset,
            sort_field="created_at",
            serializer=AppointmentOrderListItemSerializer,
            reverse=True,
        )

    @extend_schema(
        operation_id="createHomeServiceOrder",
        tags=["orders"],
        parameters=[IDEMPOTENCY_KEY, ETAG],
        request=dto.AnyOrderVariant(
            "CreateOrder",
            [
                dto.CreateHomeServiceOrderSerializer,
                dto.CreateTaxiOrderSerializer,
                delivery_dto.CreateDeliveryOrderSerializer,
            ],
        ),
        responses={201: dto.OrderCommandReceiptSerializer, **CREATE_ERRORS},
        examples=[
            OpenApiExample(
                "Diagnostic-only visit",
                value={
                    "category_id": "8d2fb788-3dd8-4fc3-ad64-2fc47accc8f0",
                    "city_id": "d4114792-7400-4677-a0ac-2f0bd1602766",
                    "assignment_mode": "FIRST_AVAILABLE",
                    "pricing_model": "DIAGNOSTIC_THEN_QUOTE",
                    "detail": {"description": "Проверить протечку", "address": "Тестовый адрес"},
                    "terms": {"diagnostic_fee_minor": 5000, "currency": "TMT"},
                },
                request_only=True,
            ),
            OpenApiExample(
                "Quick taxi request",
                value={
                    "workflow": "TAXI",
                    "category_id": "8d2fb788-3dd8-4fc3-ad64-2fc47accc8f0",
                    "city_id": "d4114792-7400-4677-a0ac-2f0bd1602766",
                    "detail": {
                        "pickup": {
                            "address": "Точка посадки",
                            "latitude": 37.96,
                            "longitude": 58.33,
                        },
                        "dropoff": {"address": "Место назначения"},
                        "passenger_count": 2,
                    },
                    "terms": {"amount_minor": 3000, "currency": "TMT"},
                },
                request_only=True,
            ),
        ],
        description=(
            "Create a customer-owned draft with client-approved version 1. "
            "Taxi requests use workflow TAXI. Omit assignment_mode for quick search or use "
            "BIDDING to request offers. Publish the draft to open or schedule dispatch. "
            "Use workflow DELIVERY for a parcel and confirm that the recipient has been "
            "informed about use of their contact details. "
            "Idempotent replays return the original receipt and ETag."
        ),
    )
    def post(self, request):
        from .commands import create

        serializer = dto.CreateHomeServiceOrderSerializer
        if isinstance(request.data, Mapping):
            workflow = request.data.get("workflow")
            if workflow == Workflow.TAXI:
                serializer = dto.CreateTaxiOrderSerializer
            elif workflow == Workflow.DELIVERY:
                serializer = delivery_dto.CreateDeliveryOrderSerializer
        result = run_command(
            request,
            create,
            actor=request.user,
            idempotency_key=str(command_key(request)),
            **validated(serializer, request),
        )
        return receipt(result, status=201)


class OrderDetailView(APIView):
    @extend_schema(
        operation_id="getOrder",
        tags=["orders"],
        parameters=[ETAG],
        responses={
            200: dto.AnyOrderVariant(
                "OrderDetail",
                [
                    dto.HomeServiceOrderSerializer,
                    dto.TaxiOrderSerializer,
                    delivery_dto.DeliveryOrderSerializer,
                    AppointmentOrderSummarySerializer,
                ],
            ),
            **READ_ERRORS,
        },
        description=(
            "Private snapshot with available actions. Candidates see their own invitation "
            "and a structured summary. The exact route and free-text fields are restricted "
            "to the customer and assigned executor in this search round."
        ),
    )
    def get(self, request, order_id):
        order = get_visible_order(order_id, request.user)
        if order.workflow == Workflow.APPOINTMENT:
            return versioned_response(
                AppointmentOrderSummarySerializer(order).data, order.status_version
            )
        serializer = {
            Workflow.HOME_SERVICE: dto.HomeServiceOrderSerializer,
            Workflow.TAXI: dto.TaxiOrderSerializer,
            Workflow.DELIVERY: delivery_dto.DeliveryOrderSerializer,
        }[order.workflow]
        data = serializer(order_snapshot(order, request.user)).data
        return versioned_response(data, order.status_version)


class OrderHistoryView(APIView):
    @extend_schema(
        operation_id="listOrderEvents",
        tags=["orders"],
        parameters=PAGE_PARAMS,
        responses={200: dto.OrderHistoryPageSerializer, **READ_ERRORS},
        description="Chronological participant history. Event payloads omit private notes.",
    )
    def get(self, request, order_id):
        order = get_visible_order(order_id, request.user, participants_only=True)
        return order_page(
            request,
            event_history(order, request.user),
            sort_field="occurred_at",
            serializer=dto.OrderHistoryEventSerializer,
        )


class OrderAgreementCollectionView(APIView):
    @extend_schema(
        operation_id="listOrderAgreements",
        tags=["orders"],
        parameters=[*PAGE_PARAMS, ETAG],
        responses={
            200: dto.AnyOrderVariant(
                "AgreementHistoryPage",
                [
                    dto.OrderAgreementPageSerializer,
                    dto.TaxiAgreementPageSerializer,
                    delivery_dto.DeliveryAgreementPageSerializer,
                ],
            ),
            **READ_ERRORS,
        },
        description=(
            "Participant-only immutable revisions. The ETag is the parent order version. "
            "The current approved revision is referenced by active_agreement_version on the order."
        ),
    )
    def get(self, request, order_id):
        order = get_visible_order(order_id, request.user, participants_only=True)
        serializer = {
            Workflow.HOME_SERVICE: dto.OrderAgreementSerializer,
            Workflow.TAXI: dto.TaxiAgreementSerializer,
            Workflow.DELIVERY: delivery_dto.DeliveryAgreementSerializer,
            Workflow.APPOINTMENT: dto.OrderAgreementSerializer,
        }[order.workflow]
        response = order_page(
            request,
            agreement_history(order, request.user),
            sort_field="version",
            serializer=serializer,
        )
        response["ETag"] = f'"{order.status_version}"'
        return response

    @extend_schema(
        operation_id="proposeOrderAgreement",
        tags=["orders"],
        parameters=ORDER_MUTATION_HEADERS,
        request=dto.AnyOrderVariant(
            "ProposeAgreement",
            [dto.ProposeOrderAgreementSerializer, dto.ProposeTaxiAgreementSerializer],
        ),
        responses=ORDER_RECEIPT,
        description=(
            "Create a new terms revision. It becomes active only after the other party "
            "accepts it. Taxi amendments can change the fare and route. Pickup remains fixed "
            "once the trip has started. A repair estimate after diagnostics requires "
            "a diagnostic report."
        ),
    )
    def post(self, request, order_id):
        # Validate the public request shape before looking up a workflow. The domain
        # checks participant access after replay lookup, including former assignees.
        home_terms = isinstance(request.data, Mapping) and "scope" in request.data
        if home_terms:
            workflow = Workflow.HOME_SERVICE
            command, serializer = (
                home_services.propose_agreement,
                dto.ProposeOrderAgreementSerializer,
            )
        else:
            workflow = Workflow.TAXI
            command, serializer = (
                taxi_services.propose_agreement,
                dto.ProposeTaxiAgreementSerializer,
            )
        terms = validated(serializer, request)
        actual_workflow = (
            Order.objects.filter(pk=order_id).values_list("workflow", flat=True).first()
        )
        if actual_workflow is not None and actual_workflow != workflow:
            get_visible_order(order_id, request.user, participants_only=True)
            raise DomainError("BAD_REQUEST", "Поля условий не соответствуют типу заказа.")
        result = run_command(
            request,
            command,
            order_id=order_id,
            terms=terms,
            **command_args(request),
        )
        return receipt(result)


class AgreementDecisionView(APIView):
    accept = False

    def post(self, request, agreement_id):
        validated(dto.OrderInputSerializer, request)
        command = home_services.resolve_agreement
        if TaxiAgreement.objects.filter(pk=agreement_id).exists():
            command = taxi_services.resolve_agreement
        elif DeliveryAgreement.objects.filter(pk=agreement_id).exists():
            command = delivery_services.resolve_agreement
        result = run_command(
            request,
            command,
            agreement_id=agreement_id,
            accept=self.accept,
            **command_args(request),
        )
        return receipt(result)


@extend_schema_view(
    post=extend_schema(
        operation_id="acceptOrderAgreement",
        tags=["orders"],
        parameters=ORDER_MUTATION_HEADERS,
        request=None,
        responses=ORDER_RECEIPT,
    )
)
class AgreementAcceptView(AgreementDecisionView):
    accept = True


@extend_schema_view(
    post=extend_schema(
        operation_id="rejectOrderAgreement",
        tags=["orders"],
        parameters=ORDER_MUTATION_HEADERS,
        request=None,
        responses=ORDER_RECEIPT,
    )
)
class AgreementRejectView(AgreementDecisionView):
    pass


class OrderTransitionView(APIView):
    action = ""
    input_serializer = dto.OrderInputSerializer

    def get_input_serializer(self, data):
        return self.input_serializer

    def post(self, request, order_id):
        from . import commands

        result = run_command(
            request,
            getattr(commands, self.action),
            order_id,
            **command_args(request),
            **validated(self.get_input_serializer(request.data), request),
        )
        return receipt(result)


def transition_schema(operation_id, request=None, *, description=None):
    return extend_schema_view(
        post=extend_schema(
            operation_id=operation_id,
            tags=["orders"],
            parameters=ORDER_MUTATION_HEADERS,
            request=request,
            responses=ORDER_RECEIPT,
            description=description,
        )
    )


class TaxiOfferCollectionView(APIView):
    @extend_schema(
        operation_id="listTaxiOffers",
        tags=["orders"],
        parameters=[*PAGE_PARAMS, ETAG],
        responses={200: dto.TaxiOfferPageSerializer, **READ_ERRORS},
        description=(
            "List current-round taxi offers. The passenger sees competing offers. "
            "A driver can see only their own offer. The ETag is the parent order version."
        ),
    )
    def get(self, request, order_id):
        order = get_visible_order(order_id, request.user)
        if order.workflow != Workflow.TAXI or order.assignment_mode != AssignmentMode.BIDDING:
            raise NotFound()
        response = order_page(
            request,
            taxi_offers.offers_for(order, request.user),
            sort_field="created_at",
            serializer=dto.TaxiOfferSerializer,
        )
        response["ETag"] = f'"{order.status_version}"'
        return response

    @extend_schema(
        operation_id="makeTaxiOffer",
        tags=["orders"],
        parameters=ORDER_MUTATION_HEADERS,
        request=dto.MakeTaxiOfferSerializer,
        responses=ORDER_RECEIPT,
        description=(
            "An invited driver offers a fare in TMT minor units and their estimated pickup time "
            "in seconds. Use the agreement_version from your invitation. The offer expires, "
            "and the passenger must select it to assign the driver."
        ),
    )
    def post(self, request, order_id):
        return receipt(
            run_command(
                request,
                taxi_offers.make_offer,
                order_id=order_id,
                **command_args(request),
                **validated(dto.MakeTaxiOfferSerializer, request),
            )
        )


class SelectTaxiOfferView(APIView):
    @extend_schema(
        operation_id="selectTaxiOffer",
        tags=["orders"],
        parameters=ORDER_MUTATION_HEADERS,
        request=dto.SelectTaxiOfferSerializer,
        responses=ORDER_RECEIPT,
        description=(
            "The passenger chooses an unexpired current-round offer using its ID and "
            "agreement_version. Successful selection assigns the driver at the offered fare."
        ),
    )
    def post(self, request, order_id):
        return receipt(
            run_command(
                request,
                taxi_offers.select_offer,
                order_id=order_id,
                **command_args(request),
                **validated(dto.SelectTaxiOfferSerializer, request),
            )
        )


@transition_schema(
    "publishOrder",
    dto.PublishOrderSerializer,
    description=(
        "DIRECT requires a public executor profile UUID. FIRST_AVAILABLE opens invitations. "
        "Taxi BIDDING opens offers, and future taxi reservations queue dispatch."
    ),
)
class PublishOrderView(OrderTransitionView):
    action = "publish"
    input_serializer = dto.PublishOrderSerializer


@transition_schema(
    "acceptOrderInvitation",
    dto.AcceptOrderInvitationSerializer,
    description=(
        "Accept the offered terms version and search round. A concurrent losing command "
        "returns a controlled conflict."
    ),
)
class AcceptOrderView(OrderTransitionView):
    action = "accept_order"
    input_serializer = dto.AcceptOrderInvitationSerializer


@transition_schema("declineOrderInvitation", dto.DeclineOrderInvitationSerializer)
class DeclineInvitationView(OrderTransitionView):
    action = "decline_invitation"
    input_serializer = dto.DeclineOrderInvitationSerializer


@transition_schema("cancelOrder", dto.CancelOrderSerializer)
class CancelOrderView(OrderTransitionView):
    action = "cancel"
    input_serializer = dto.CancelOrderSerializer


@transition_schema(
    "reopenOrderSearch",
    dto.AnyOrderVariant(
        "ReopenSearch", [dto.ReopenOrderSearchSerializer, dto.ReopenTaxiOrderSearchSerializer]
    ),
    description=(
        "Start an explicit new round and invalidate old invitations. Taxi passengers may change "
        "the fare, schedule, or assignment mode. Omit schedule to keep the current window."
    ),
)
class ReopenOrderSearchView(OrderTransitionView):
    action = "reopen_search"
    input_serializer = dto.ReopenOrderSearchSerializer

    def get_input_serializer(self, data):
        if isinstance(data, Mapping) and (
            data.get("assignment_mode") == AssignmentMode.BIDDING
            or {"amount_minor", "schedule"}.intersection(data)
        ):
            return dto.ReopenTaxiOrderSearchSerializer
        return super().get_input_serializer(data)


@transition_schema("markOrderEnRoute")
class OrderEnRouteView(OrderTransitionView):
    action = "en_route"


@transition_schema("markOrderArrived")
class OrderArriveView(OrderTransitionView):
    action = "arrive"


@transition_schema("startOrderWork")
class OrderStartView(OrderTransitionView):
    action = "start"


@transition_schema(
    "completeOrderWork",
    dto.AnyOrderVariant(
        "CompleteOrderCommand", [dto.CompleteOrderSerializer, dto.CompleteTaxiOrderSerializer]
    ),
    description=(
        "Complete work or finish a taxi trip. A taxi driver can record a reason and optionally "
        "a reported fare for an early end. The reported fare does not change approved terms."
    ),
)
class OrderCompleteView(OrderTransitionView):
    action = "complete"
    input_serializer = dto.CompleteOrderSerializer

    def get_input_serializer(self, data):
        if isinstance(data, Mapping) and {"early_end_reason", "reported_amount_minor"}.intersection(
            data
        ):
            return dto.CompleteTaxiOrderSerializer
        return super().get_input_serializer(data)


@transition_schema(
    "confirmOrderCompletion",
    dto.ConfirmOrderCompletionSerializer,
    description="The customer may confirm completion or report a problem with a note.",
)
class ConfirmOrderCompletionView(OrderTransitionView):
    action = "confirm_completion"
    input_serializer = dto.ConfirmOrderCompletionSerializer
