import re
from uuid import UUID

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.communications.views import PAGE_PARAMS, page, validated
from hyzmat.core.errors import DomainError
from hyzmat.core.views import ErrorEnvelopeSerializer
from hyzmat.geo.http import IDEMPOTENCY_KEY, command_key, versioned_response

from . import serializers as dto
from . import services

TAGS = ["audio calls"]
ERRORS = {status: ErrorEnvelopeSerializer for status in (400, 401, 403, 404, 409, 429, 503)}
ETAG = OpenApiParameter("ETag", str, OpenApiParameter.HEADER, response=[200, 201], required=True)
CALL_VERSION = OpenApiParameter(
    "If-Match",
    str,
    OpenApiParameter.HEADER,
    required=True,
    description='Current quoted call version, e.g. "2".',
)


def _context(request):
    if request.auth is None:
        raise AuthenticationFailed("A mobile device session is required.")
    return {"user": request.user, "device_id": request.auth.device_id}


def _version(request):
    header = request.headers.get("If-Match")
    if header is None:
        raise DomainError(
            "PRECONDITION_REQUIRED", "Передайте версию звонка в If-Match.", status_code=428
        )
    if not re.fullmatch(r'"[1-9][0-9]{0,9}"', header):
        raise DomainError("BAD_REQUEST", "Передайте версию звонка в кавычках.")
    return int(header[1:-1])


def _detail(request, call, status=200):
    response = versioned_response(
        dto.CallSerializer(call, context=_context(request)).data,
        call.version,
        status=status,
    )
    response["Cache-Control"] = "no-store"
    return response


class CallsView(APIView):
    @extend_schema(
        operation_id="listAudioCalls",
        tags=TAGS,
        parameters=PAGE_PARAMS,
        responses={200: dto.CallPageSerializer, **ERRORS},
        description="History for the authenticated participant. Get a call for current state.",
    )
    def get(self, request):
        response = page(
            request,
            services.visible_calls(request.user).select_related(*services.CALL_RELATED),
            dto.CallSerializer,
            **_context(request),
        )
        response["Cache-Control"] = "no-store"
        return response

    @extend_schema(
        operation_id="inviteAudioCall",
        tags=TAGS,
        parameters=[IDEMPOTENCY_KEY, ETAG],
        request=dto.CallInviteSerializer,
        responses={200: dto.CallSerializer, 201: dto.CallSerializer, **ERRORS},
        description=(
            "Invite the other current participant of an assigned order. Replay the same UUID "
            "idempotency key from the same device. A TURN route must be configured."
        ),
    )
    def post(self, request):
        context = _context(request)
        data = validated(dto.CallInviteSerializer, request)
        call, created = services.invite(
            **context,
            conversation_id=data["conversation_id"],
            key=command_key(request),
            correlation_id=UUID(request.request_id),
        )
        return _detail(request, call, status=201 if created else 200)


class CallView(APIView):
    @extend_schema(
        operation_id="getAudioCall",
        tags=TAGS,
        parameters=[ETAG],
        responses={200: dto.CallSerializer, **ERRORS},
    )
    def get(self, request, call_id):
        return _detail(request, services.get_call(request.user, call_id))


class CallActionsView(APIView):
    @extend_schema(
        operation_id="actOnAudioCall",
        tags=TAGS,
        parameters=[IDEMPOTENCY_KEY, CALL_VERSION, ETAG],
        request=dto.CallActionInputSerializer,
        responses={
            200: dto.CallSerializer,
            412: ErrorEnvelopeSerializer,
            428: ErrorEnvelopeSerializer,
            **ERRORS,
        },
        description=(
            "ACCEPT pins the callee device. After relay negotiation, both devices must report "
            "MEDIA_CONNECTED. An identical replay returns the current call."
        ),
    )
    def post(self, request, call_id):
        context = _context(request)
        data = validated(dto.CallActionInputSerializer, request)
        call = services.apply_action(
            **context,
            call_id=call_id,
            key=command_key(request),
            action=data["action"],
            version=_version(request),
            correlation_id=UUID(request.request_id),
        )
        return _detail(request, call)


class CallRelayView(APIView):
    @extend_schema(
        operation_id="createAudioCallRelayCredentials",
        tags=TAGS,
        request=None,
        responses={200: dto.CallRelaySerializer, **ERRORS},
        description=(
            "Issue short-lived TURN credentials to the selected device of a current accepted call. "
            "Apply ice_transport_policy=relay. Connect the pinned devices to "
            "/ws/v1/calls/{call_id}/signals with a bearer token for SDP and relay candidates."
        ),
    )
    def post(self, request, call_id):
        credentials = services.relay_credentials(**_context(request), call_id=call_id)
        response = Response(
            dto.CallRelaySerializer(
                {
                    "ice_servers": [credentials],
                    "ice_transport_policy": "relay",
                    "expires_at": credentials.expires_at,
                }
            ).data
        )
        response["Cache-Control"] = "no-store"
        return response
