import json

from django.shortcuts import get_object_or_404
from drf_spectacular.extensions import OpenApiSerializerExtension
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.parsers import BaseParser
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.core.errors import DomainError
from hyzmat.core.views import ErrorEnvelopeSerializer
from hyzmat.geo.http import IDEMPOTENCY_KEY, PAGE_PARAMS, collection_response, command_key
from hyzmat.orders.api_http import validated

from . import cards
from .models import SavedCardBrand

TAGS = ["saved card descriptors"]
ERROR = ErrorEnvelopeSerializer
CACHE_CONTROL = OpenApiParameter(
    "Cache-Control", str, OpenApiParameter.HEADER, response=[200, 201, 204], required=True
)
MAX_BODY_BYTES = 512


def _unique_fields(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError
    return result


class CardJSONParser(BaseParser):
    media_type = "application/json"

    def parse(self, stream, media_type=None, parser_context=None):
        body = stream.read(MAX_BODY_BYTES + 1)
        if len(body) > MAX_BODY_BYTES:
            raise DomainError("PAYLOAD_TOO_LARGE", "Размер запроса слишком велик.", status_code=413)
        try:
            return json.loads(body.decode("utf-8"), object_pairs_hook=_unique_fields)
        except (ValueError, RecursionError):
            raise DomainError("BAD_REQUEST", "Требуется корректный JSON.") from None


class SavedCardCreate(serializers.Serializer):
    brand = serializers.ChoiceField(choices=SavedCardBrand)
    last4 = serializers.RegexField(
        r"^[0-9]{4}\Z", trim_whitespace=False, min_length=4, max_length=4
    )

    def to_internal_value(self, data):
        if (
            not isinstance(data, dict)
            or set(data) != {"brand", "last4"}
            or not isinstance(data["brand"], str)
            or not isinstance(data["last4"], str)
        ):
            raise DomainError("BAD_REQUEST", "Укажите только тип и последние четыре цифры.")
        fields = super().to_internal_value(data)
        fields["last4"] = int(fields["last4"])
        return fields


class SavedCardCreateSchema(OpenApiSerializerExtension):
    target_class = SavedCardCreate

    def map_serializer(self, auto_schema, direction):
        schema = super().map_serializer(auto_schema, direction)
        schema["additionalProperties"] = False
        schema["properties"]["last4"]["pattern"] = "^[0-9]{4}$"
        return schema


class SavedCardInfo(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    brand = serializers.ChoiceField(choices=SavedCardBrand, read_only=True)
    last4 = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()
    ready_to_pay = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField(read_only=True)

    @extend_schema_field({"type": "string", "pattern": "^[0-9]{4}$"})
    def get_last4(self, descriptor):
        return f"{descriptor.last4:04d}"

    @extend_schema_field({"type": "string", "const": "METADATA_ONLY"})
    def get_status(self, descriptor):
        return "METADATA_ONLY"

    @extend_schema_field({"type": "boolean", "const": False})
    def get_ready_to_pay(self, descriptor):
        return False


class SavedCardPage(serializers.Serializer):
    results = SavedCardInfo(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


def _private(response):
    response["Cache-Control"] = "private, no-store"
    return response


class SavedCardCollectionView(APIView):
    parser_classes = (CardJSONParser,)

    @extend_schema(
        operation_id="listSavedCardDescriptors",
        tags=TAGS,
        parameters=[*PAGE_PARAMS, CACHE_CONTROL],
        responses={200: SavedCardPage, 400: ERROR, 401: ERROR},
    )
    def get(self, request):
        return _private(
            collection_response(request, cards.own_descriptors(request.user), SavedCardInfo)
        )

    @extend_schema(
        operation_id="createSavedCardDescriptor",
        tags=TAGS,
        summary="Store a private display descriptor for a card",
        description=(
            "The client submits brand and the last four digits only. This metadata does not "
            "verify, tokenize, or attach a card to a payment provider. Reusing the key returns "
            "the original record while active. A deleted record cannot be recreated with its "
            "previous key during the deletion receipt window of at least 24 hours."
        ),
        parameters=[IDEMPOTENCY_KEY, CACHE_CONTROL],
        request=SavedCardCreate,
        responses={
            200: SavedCardInfo,
            201: SavedCardInfo,
            400: ERROR,
            401: ERROR,
            403: ERROR,
            409: ERROR,
            413: ERROR,
            415: ERROR,
            429: ERROR,
        },
    )
    def post(self, request):
        data = validated(SavedCardCreate, request)
        descriptor, created = cards.save_descriptor(request.user, key=command_key(request), **data)
        return _private(Response(SavedCardInfo(descriptor).data, status=201 if created else 200))


class SavedCardDetailView(APIView):
    @extend_schema(
        operation_id="getSavedCardDescriptor",
        tags=TAGS,
        parameters=[CACHE_CONTROL],
        responses={200: SavedCardInfo, 401: ERROR, 404: ERROR},
    )
    def get(self, request, card_id):
        descriptor = get_object_or_404(cards.own_descriptors(request.user), pk=card_id)
        return _private(Response(SavedCardInfo(descriptor).data))

    @extend_schema(
        operation_id="deleteSavedCardDescriptor",
        tags=TAGS,
        description=(
            "Erase the card metadata. The owner may retry deletion for at least 24 hours. "
            "A different account always receives 404."
        ),
        parameters=[CACHE_CONTROL],
        responses={204: None, 401: ERROR, 404: ERROR},
    )
    def delete(self, request, card_id):
        cards.delete_descriptor(request.user, card_id)
        return _private(Response(status=204))
