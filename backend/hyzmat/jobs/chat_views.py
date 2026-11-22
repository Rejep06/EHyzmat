from uuid import UUID

from drf_spectacular.utils import extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.communications.views import PAGE_PARAMS, page, validated
from hyzmat.core.views import ErrorEnvelopeSerializer

from . import chat
from . import chat_serializers as dto

TAGS = ("job conversations",)
ERRORS = {400: ErrorEnvelopeSerializer, 401: ErrorEnvelopeSerializer, 404: ErrorEnvelopeSerializer}


class JobConversationsView(APIView):
    @extend_schema(
        operation_id="listJobConversations",
        tags=TAGS,
        parameters=PAGE_PARAMS,
        responses={200: dto.JobConversationPageSerializer, **ERRORS},
    )
    def get(self, request):
        return page(
            request, chat.list_job_conversations(request.user), dto.JobConversationSerializer
        )


class JobConversationView(APIView):
    @extend_schema(
        operation_id="getJobConversation",
        tags=TAGS,
        responses={200: dto.JobConversationSerializer, **ERRORS},
    )
    def get(self, request, conversation_id):
        conversation = chat.get_job_conversation(request.user, conversation_id)
        return Response(dto.JobConversationSerializer(conversation).data)


class JobMessagesView(APIView):
    @extend_schema(
        operation_id="listJobConversationMessages",
        tags=TAGS,
        parameters=PAGE_PARAMS,
        responses={200: dto.JobMessagePageSerializer, **ERRORS},
    )
    def get(self, request, conversation_id):
        conversation = chat.get_job_conversation(request.user, conversation_id)
        return page(
            request,
            conversation.messages.all(),
            dto.JobMessageSerializer,
            key="sequence",
            **chat.receipt_context(conversation, request.user),
        )

    @extend_schema(
        operation_id="sendJobConversationMessage",
        tags=TAGS,
        request=dto.JobMessageCreateSerializer,
        responses={
            200: dto.JobMessageSerializer,
            201: dto.JobMessageSerializer,
            **ERRORS,
            409: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
        description="Send a text message. Reuse client_message_id to replay the same message.",
    )
    def post(self, request, conversation_id):
        message, created = chat.send_job_message(
            request.user,
            conversation_id,
            **validated(dto.JobMessageCreateSerializer, request),
            correlation_id=UUID(request.request_id),
        )
        context = chat.receipt_context(message.conversation, request.user)
        return Response(
            dto.JobMessageSerializer(message, context=context).data, status=201 if created else 200
        )


class JobReceiptsView(APIView):
    @extend_schema(
        operation_id="updateJobConversationReceipts",
        tags=TAGS,
        request=dto.JobReceiptsInputSerializer,
        responses={200: dto.JobReceiptsSerializer, **ERRORS},
        description="Record cumulative delivery and read acknowledgements for this conversation.",
    )
    def put(self, request, conversation_id):
        membership = chat.update_job_receipts(
            request.user, conversation_id, **validated(dto.JobReceiptsInputSerializer, request)
        )
        return Response(dto.JobReceiptsSerializer(membership).data)
