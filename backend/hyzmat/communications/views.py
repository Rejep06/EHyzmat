from uuid import UUID

from django.core import signing
from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiRequest, extend_schema
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.core.errors import DomainError
from hyzmat.core.views import ErrorEnvelopeSerializer

from . import attachments, services
from . import serializers as dto

TAGS = ("conversations",)
UPLOAD_TAGS = ("private uploads",)
ERRORS = {400: ErrorEnvelopeSerializer, 401: ErrorEnvelopeSerializer, 404: ErrorEnvelopeSerializer}
PAGE_PARAMS = [
    OpenApiParameter("cursor", str, description="Opaque cursor for this collection and account."),
    OpenApiParameter("limit", {"type": "integer", "minimum": 1, "maximum": 100, "default": 25}),
]
CURSOR_SALT = "hyzmat.communications.cursor"


def page(request, queryset, serializer, *, key="pk", **context):
    scope = [request.path, str(request.user.pk)]
    try:
        limit = int(request.query_params.get("limit", 25))
        if not 1 <= limit <= 100:
            raise ValueError
        token = request.query_params.get("cursor")
        if token is not None:
            cursor = signing.loads(token, salt=CURSOR_SALT)
            if cursor["scope"] != scope:
                raise ValueError
            after = UUID(cursor["last"]) if key == "pk" else int(cursor["last"])
            queryset = queryset.filter(**{f"{key}__gt": after})
    except (signing.BadSignature, TypeError, KeyError, ValueError) as exc:
        raise DomainError("BAD_REQUEST", "Некорректные параметры страницы.") from exc

    rows = list(queryset.order_by(key)[: limit + 1])
    cursor = None
    if len(rows) > limit:
        rows.pop()
        cursor = signing.dumps(
            {"last": str(getattr(rows[-1], key)), "scope": scope}, salt=CURSOR_SALT
        )
    return Response(
        {
            "results": serializer(rows, many=True, context=context).data,
            "next_cursor": cursor,
        }
    )


def validated(serializer, request):
    form = serializer(data=request.data)
    form.is_valid(raise_exception=True)
    return form.validated_data


class ConversationsView(APIView):
    @extend_schema(
        operation_id="listConversations",
        tags=TAGS,
        parameters=PAGE_PARAMS,
        responses={200: dto.ConversationPageSerializer, **ERRORS},
    )
    def get(self, request):
        return page(
            request, services.accessible_conversations(request.user), dto.ConversationSerializer
        )


class ConversationView(APIView):
    @extend_schema(
        operation_id="getConversation",
        tags=TAGS,
        responses={200: dto.ConversationSerializer, **ERRORS},
    )
    def get(self, request, conversation_id):
        conversation = services.get_conversation(request.user, conversation_id)
        return Response(dto.ConversationSerializer(conversation).data)


class MessagesView(APIView):
    @extend_schema(
        operation_id="listConversationMessages",
        tags=TAGS,
        parameters=PAGE_PARAMS,
        responses={200: dto.MessagePageSerializer, **ERRORS},
    )
    def get(self, request, conversation_id):
        conversation = services.get_conversation(request.user, conversation_id)
        return page(
            request,
            services.messages_for(conversation),
            dto.MessageSerializer,
            key="sequence",
            **services.receipt_context(conversation, request.user),
        )

    @extend_schema(
        operation_id="sendConversationMessage",
        tags=TAGS,
        request=dto.MessageCreateSerializer,
        responses={
            200: dto.MessageSerializer,
            201: dto.MessageSerializer,
            **ERRORS,
            403: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
            503: ErrorEnvelopeSerializer,
        },
        description=(
            "Use the same client_message_id to replay a send. "
            "Delivery and read flags represent the recipient's acknowledgements."
        ),
    )
    def post(self, request, conversation_id):
        data = validated(dto.MessageCreateSerializer, request)
        message, created = services.send_message(
            request.user,
            conversation_id,
            **data,
            correlation_id=UUID(request.request_id),
        )
        context = services.receipt_context(message.conversation, request.user)
        return Response(
            dto.MessageSerializer(message, context=context).data, status=201 if created else 200
        )


class ReceiptsView(APIView):
    @extend_schema(
        operation_id="updateConversationReceipts",
        tags=TAGS,
        request=dto.ReceiptsInputSerializer,
        responses={200: dto.ReceiptsSerializer, **ERRORS},
        description=(
            "Cumulative acknowledgements through a message in this conversation. "
            "Reading implies delivery and acknowledgements cannot move backwards."
        ),
    )
    def put(self, request, conversation_id):
        membership = services.update_receipts(
            request.user, conversation_id, **validated(dto.ReceiptsInputSerializer, request)
        )
        return Response(dto.ReceiptsSerializer(membership).data)


class UploadsView(APIView):
    parser_classes = (MultiPartParser,)

    @extend_schema(
        operation_id="uploadPrivatePhoto",
        tags=UPLOAD_TAGS,
        request=OpenApiRequest(
            dto.AttachmentUploadSerializer,
            encoding={"file": {"contentType": "image/jpeg, image/png"}},
        ),
        responses={
            200: dto.AttachmentSerializer,
            201: dto.AttachmentSerializer,
            **ERRORS,
            403: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            413: ErrorEnvelopeSerializer,
            415: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
            503: ErrorEnvelopeSerializer,
        },
        description=(
            "JPEG or PNG, up to 5 MiB. "
            "Stage 2 storage must be explicitly enabled in development or test."
        ),
    )
    def post(self, request):
        attachments.require_local_storage()
        attachments.throttle_upload(request.user)
        try:
            size = int(request.headers.get("Content-Length") or 0)
        except ValueError as exc:
            raise DomainError("BAD_REQUEST", "Некорректный размер запроса.") from exc
        if size > attachments.MAX_BYTES + 64 * 1024:
            raise DomainError(
                "PAYLOAD_TOO_LARGE", "Размер запроса превышает лимит.", status_code=413
            )
        data = validated(dto.AttachmentUploadSerializer, request)
        photo, created = attachments.create_upload(
            request.user, data["client_upload_id"], data["file"]
        )
        return Response(dto.AttachmentSerializer(photo).data, status=201 if created else 200)


class UploadContentView(APIView):
    def perform_content_negotiation(self, request, force=False):
        # Binary success responses bypass DRF rendering. Errors are JSON.
        return self.get_renderers()[0], "application/json"

    @extend_schema(
        operation_id="downloadPrivatePhoto",
        tags=UPLOAD_TAGS,
        responses={
            (200, "image/jpeg"): OpenApiTypes.BINARY,
            (200, "image/png"): OpenApiTypes.BINARY,
            401: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            503: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request, attachment_id):
        photo = attachments.downloadable_photo(request.user, attachment_id)
        extension = "png" if photo.content_type == "image/png" else "jpg"
        response = HttpResponse(photo.local_content, content_type=photo.content_type)
        response["Content-Disposition"] = f'attachment; filename="photo.{extension}"'
        response["Cache-Control"] = "no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response
