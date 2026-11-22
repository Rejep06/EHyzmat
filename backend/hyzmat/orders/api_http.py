import json
import re
from hashlib import sha256
from uuid import UUID

from django.core import signing
from django.core.exceptions import ValidationError
from django.db.models import Q
from drf_spectacular.utils import OpenApiParameter
from rest_framework.response import Response

from hyzmat.core.errors import DomainError
from hyzmat.geo.http import IDEMPOTENCY_KEY, command_key, versioned_response

ETAG = OpenApiParameter(
    "ETag",
    str,
    OpenApiParameter.HEADER,
    response=[200, 201],
    required=True,
    description="Quoted order status version.",
)
ORDER_VERSION = OpenApiParameter(
    "If-Match",
    str,
    OpenApiParameter.HEADER,
    required=True,
    description='Quoted order status version from GET, e.g. "3".',
)
ORDER_MUTATION_HEADERS = [IDEMPOTENCY_KEY, ORDER_VERSION, ETAG]


def order_version(request) -> int:
    header = request.headers.get("If-Match")
    if header is None:
        raise DomainError(
            "PRECONDITION_REQUIRED", "Передайте версию заказа в If-Match.", status_code=428
        )
    if not re.fullmatch(r'"[1-9][0-9]{0,9}"', header):
        raise DomainError("BAD_REQUEST", "Передайте одну версию заказа в кавычках.")
    return int(header[1:-1])


def validated(serializer_class, request):
    serializer = serializer_class(data=request.data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def command_args(request) -> dict:
    return {
        "actor": request.user,
        "expected_version": order_version(request),
        "idempotency_key": str(command_key(request)),
    }


def run_command(request, command, *args, **kwargs):
    from .events import order_correlation

    request_id = getattr(request, "request_id", None)
    with order_correlation(UUID(request_id) if request_id else None):
        return command(*args, **kwargs)


def receipt(result, *, status=200):
    from .serializers import OrderCommandReceiptSerializer

    return versioned_response(
        OrderCommandReceiptSerializer(result).data, result.status_version, status=status
    )


def order_page(request, queryset, *, sort_field, serializer, reverse=False):
    """Return a bound keyset cursor ordered by a model field and primary key."""
    try:
        limit = int(request.query_params.get("limit", 25))
        if not 1 <= limit <= 100:
            raise ValueError
    except ValueError:
        raise DomainError("BAD_REQUEST", "Размер страницы должен быть от 1 до 100.") from None

    filters = {
        name: values
        for name, values in request.query_params.lists()
        if name not in {"cursor", "limit"}
    }
    scope = sha256(
        json.dumps([request.path, str(request.user.pk), filters], sort_keys=True).encode()
    ).hexdigest()
    cursor = request.query_params.get("cursor")
    if cursor:
        try:
            payload = signing.loads(cursor, salt="hyzmat.orders.collection")
            if payload["scope"] != scope:
                raise ValueError
            value = queryset.model._meta.get_field(sort_field).to_python(payload["value"])
            pk = UUID(payload["pk"])
        except (signing.BadSignature, ValidationError, KeyError, TypeError, ValueError):
            raise DomainError("BAD_REQUEST", "Недействительный курсор списка.") from None
        op = "lt" if reverse else "gt"
        queryset = queryset.filter(
            Q(**{f"{sort_field}__{op}": value}) | Q(**{sort_field: value, f"pk__{op}": pk})
        )

    direction = "-" if reverse else ""
    rows = list(queryset.order_by(f"{direction}{sort_field}", f"{direction}pk")[: limit + 1])
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1]
        next_cursor = signing.dumps(
            {"scope": scope, "value": str(getattr(last, sort_field)), "pk": str(last.pk)},
            salt="hyzmat.orders.collection",
            compress=True,
        )
    return Response(
        {
            "results": serializer(rows, many=True, context={"request": request}).data,
            "next_cursor": next_cursor,
        }
    )
