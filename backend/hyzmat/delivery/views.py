from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework.exceptions import NotFound
from rest_framework.views import APIView

from hyzmat.catalog.models import Workflow
from hyzmat.geo.http import PAGE_PARAMS, versioned_response
from hyzmat.orders.api_http import (
    ETAG,
    ORDER_MUTATION_HEADERS,
    command_args,
    order_page,
    receipt,
    run_command,
    validated,
)
from hyzmat.orders.queries import get_visible_order
from hyzmat.orders.serializers import OrderInputSerializer
from hyzmat.orders.views import COMMAND_ERRORS, ORDER_RECEIPT, READ_ERRORS

from . import proofs, services
from . import serializers as dto
from .projections import active_courier
from .proof_models import ProofStage


def delivery_command(operation_id, request=None, *, description=None):
    return extend_schema_view(
        post=extend_schema(
            operation_id=operation_id,
            tags=["delivery"],
            request=request,
            parameters=ORDER_MUTATION_HEADERS,
            responses=ORDER_RECEIPT,
            description=description,
        )
    )


def delivery_collection(operation_id, response, *, description=None):
    return extend_schema_view(
        get=extend_schema(
            operation_id=operation_id,
            tags=["delivery"],
            parameters=[*PAGE_PARAMS, ETAG],
            responses={200: response, **READ_ERRORS},
            description=description,
        )
    )


def _participant_order(order_id, actor):
    order = get_visible_order(order_id, actor, participants_only=True)
    if order.workflow != Workflow.DELIVERY:
        raise NotFound()
    return order


class DeliveryCommandView(APIView):
    action = ""
    command_module = services
    input_serializer = OrderInputSerializer
    stage = None

    def post(self, request, order_id, **kwargs):
        if self.stage is not None:
            kwargs["stage"] = self.stage
        result = run_command(
            request,
            getattr(self.command_module, self.action),
            order_id=order_id,
            **kwargs,
            **validated(self.input_serializer, request),
            **command_args(request),
        )
        return receipt(result)


class DeliveryCollectionView(APIView):
    output_serializer = None
    sort_field = "created_at"

    def get(self, request, order_id):
        order = _participant_order(order_id, request.user)
        response = order_page(
            request,
            self.get_queryset(order, request.user),
            sort_field=self.sort_field,
            serializer=self.output_serializer,
        )
        response["ETag"] = f'"{order.status_version}"'
        return response


@delivery_collection(
    "listDeliveryProofCodes",
    dto.DeliveryActiveChallengePageSerializer,
    description="Active challenge identifiers for the sender and the currently assigned courier.",
)
class DeliveryProofCodesView(DeliveryCollectionView):
    output_serializer = dto.DeliveryActiveChallengeSerializer
    sort_field = "issued_at"

    def get_queryset(self, order, actor):
        return proofs.active_challenges_for(order, actor)

    @extend_schema(
        operation_id="issueDeliveryProofCode",
        tags=["delivery"],
        request=dto.DeliveryIssueCodeSerializer,
        parameters=ORDER_MUTATION_HEADERS,
        responses={
            200: dto.DeliveryIssuedCodeSerializer,
            201: dto.DeliveryIssuedCodeSerializer,
            **COMMAND_ERRORS,
        },
        description=(
            "The order sender issues a separate short-lived code for pickup, handover or return. "
            "The initial response contains the code. The sender privately shares a handover "
            "code with the recipient, who can confirm physical receipt without an account. "
            "A retry returns the receipt with a null code."
        ),
    )
    def post(self, request, order_id):
        result = run_command(
            request,
            proofs.issue_code,
            order_id=order_id,
            **validated(dto.DeliveryIssueCodeSerializer, request),
            **command_args(request),
        )
        return versioned_response(
            dto.DeliveryIssuedCodeSerializer(result).data,
            result.status_version,
            status=200 if result.replayed else 201,
        )


class DeliverySubmitProofView(DeliveryCommandView):
    action = "submit_code"
    command_module = proofs
    input_serializer = dto.DeliverySubmitCodeSerializer


@delivery_command(
    "confirmDeliveryPickup",
    dto.DeliverySubmitCodeSerializer,
    description="Confirm that the assigned courier received custody at pickup.",
)
class DeliveryPickupProofView(DeliverySubmitProofView):
    stage = ProofStage.PICKUP


@delivery_command(
    "confirmDeliveryHandover",
    dto.DeliverySubmitCodeSerializer,
    description="Record the recipient's handover code and complete the delivery as DELIVERED.",
)
class DeliveryHandoverProofView(DeliverySubmitProofView):
    stage = ProofStage.HANDOVER


@delivery_command(
    "confirmDeliveryReturn",
    dto.DeliverySubmitCodeSerializer,
    description="Record the sender's return code and complete the shipment as RETURNED.",
)
class DeliveryReturnProofView(DeliverySubmitProofView):
    stage = ProofStage.RETURN


@delivery_collection(
    "listDeliveryConfirmations",
    dto.DeliveryConfirmationPageSerializer,
    description="Confirmed custody steps with an explicit CODE or ALTERNATIVE method.",
)
class DeliveryConfirmationsView(DeliveryCollectionView):
    output_serializer = dto.DeliveryConfirmationSerializer
    sort_field = "confirmed_at"

    def get_queryset(self, order, actor):
        return proofs.confirmed_proofs_for(order, actor)


@delivery_collection("listDeliveryAlternativeProofs", dto.DeliveryAlternativePageSerializer)
@delivery_command(
    "requestDeliveryAlternativeProof",
    dto.DeliveryAlternativeInputSerializer,
    description=(
        "The assigned courier records the reason and evidence for manual confirmation. "
        "The custody step advances after the sender approves the request."
    ),
)
class DeliveryAlternativeProofsView(DeliveryCollectionView, DeliveryCommandView):
    output_serializer = dto.DeliveryAlternativeSerializer
    sort_field = "requested_at"
    action = "request_alternative"
    command_module = proofs
    input_serializer = dto.DeliveryAlternativeInputSerializer

    def get_queryset(self, order, actor):
        return proofs.alternatives_for(order, actor).select_related("assignment")


@delivery_command(
    "reviewDeliveryAlternativeProof",
    dto.DeliveryAlternativeReviewSerializer,
    description="The sender records a manual decision and its reason for the proposed evidence.",
)
class DeliveryAlternativeReviewView(DeliveryCommandView):
    action = "review_alternative"
    command_module = proofs
    input_serializer = dto.DeliveryAlternativeReviewSerializer


@delivery_command(
    "markDeliveryInTransit",
    description="The courier starts or resumes transport after pickup or a contact attempt.",
)
class DeliveryInTransitView(DeliveryCommandView):
    action = "mark_in_transit"


@delivery_collection("listDeliveryContactAttempts", dto.DeliveryContactAttemptPageSerializer)
@delivery_command("recordDeliveryContactAttempt", dto.DeliveryContactAttemptInputSerializer)
class DeliveryContactAttemptsView(DeliveryCollectionView, DeliveryCommandView):
    output_serializer = dto.DeliveryContactAttemptSerializer
    sort_field = "occurred_at"
    action = "record_contact_attempt"
    input_serializer = dto.DeliveryContactAttemptInputSerializer

    def get_queryset(self, order, actor):
        if order.client_id != actor.pk and not active_courier(order, actor):
            raise NotFound()
        return order.delivery_contact_attempts.select_related("agreement")


@delivery_command(
    "markDeliveryRecipientUnavailable",
    dto.DeliveryUnavailableSerializer,
    description="Record that the recipient is unavailable after a failed contact attempt.",
)
class DeliveryRecipientUnavailableView(DeliveryCommandView):
    action = "mark_recipient_unavailable"
    input_serializer = dto.DeliveryUnavailableSerializer


@delivery_command(
    "proposeDeliveryReturn",
    dto.DeliveryReturnRequestSerializer,
    description=(
        "Propose return to the original pickup point with a reason and optional direct fee. "
        "The other party confirms the new agreement before return begins."
    ),
)
class DeliveryReturnRequestView(DeliveryCommandView):
    action = "propose_return"
    input_serializer = dto.DeliveryReturnRequestSerializer


class DeliveryAmendAgreementView(APIView):
    @extend_schema(
        operation_id="proposeDeliveryAmendment",
        tags=["delivery"],
        request=dto.DeliveryAmendAgreementSerializer,
        parameters=ORDER_MUTATION_HEADERS,
        responses=ORDER_RECEIPT,
        description=(
            "Propose a new delivery destination, recipient or direct fee. "
            "The other party confirms the revision through the agreement API. "
            "An approved change replaces the proof challenges for the prior terms."
        ),
    )
    def post(self, request, order_id):
        return receipt(
            run_command(
                request,
                services.propose_agreement,
                order_id=order_id,
                terms=validated(dto.DeliveryAmendAgreementSerializer, request),
                **command_args(request),
            )
        )


@delivery_collection("listDeliveryIncidents", dto.DeliveryIncidentPageSerializer)
@delivery_command(
    "reportDeliveryIncident",
    dto.DeliveryIncidentInputSerializer,
    description="Record a lost or damaged shipment and preserve its custody history.",
)
class DeliveryIncidentsView(DeliveryCollectionView, DeliveryCommandView):
    output_serializer = dto.DeliveryIncidentSerializer
    sort_field = "occurred_at"
    action = "report_incident"
    input_serializer = dto.DeliveryIncidentInputSerializer

    def get_queryset(self, order, actor):
        incidents = order.delivery_incidents.select_related("agreement")
        if order.client_id != actor.pk and not active_courier(order, actor):
            return incidents.filter(actor=actor)
        return incidents
