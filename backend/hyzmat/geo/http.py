import json
from hashlib import sha256
from uuid import UUID

from django.core import signing
from drf_spectacular.utils import OpenApiParameter
from rest_framework.response import Response

from hyzmat.core.errors import DomainError

PAGE_PARAMS = [
    OpenApiParameter(
        "cursor", str, description="Opaque cursor from the same collection and filters."
    ),
    OpenApiParameter(
        "limit",
        {"type": "integer", "minimum": 1, "maximum": 100, "default": 25},
        description="Maximum items to return.",
    ),
]
IF_MATCH = OpenApiParameter(
    "If-Match", str, OpenApiParameter.HEADER, required=True, description='Quoted version, e.g. "1".'
)
IDEMPOTENCY_KEY = OpenApiParameter(
    "Idempotency-Key",
    {"type": "string", "format": "uuid"},
    OpenApiParameter.HEADER,
    required=True,
    description="Stable UUID for safe command retries.",
)


def check_version(request, version: int) -> None:
    if request.headers.get("If-Match") != f'"{version}"':
        raise DomainError(
            "STALE_VERSION",
            "Версия объекта изменилась или отсутствует If-Match.",
            status_code=412,
            fields={"version": version},
        )


def command_key(request) -> UUID:
    try:
        return UUID(request.headers.get("Idempotency-Key", ""))
    except ValueError:
        raise DomainError("BAD_REQUEST", "Требуется UUID в Idempotency-Key.") from None


def versioned_response(data, version: int, *, status: int = 200):
    return Response(data, status=status, headers={"ETag": f'"{version}"'})


def collection_response(request, queryset, serializer, **context):
    try:
        limit = int(request.query_params.get("limit", 25))
        if not 1 <= limit <= 100:
            raise ValueError
    except ValueError:
        raise DomainError("BAD_REQUEST", "Размер страницы должен быть от 1 до 100.") from None

    filters = {
        key: values
        for key, values in request.query_params.lists()
        if key not in {"cursor", "limit"}
    }
    scope = sha256(
        json.dumps(
            [request.path, str(getattr(request.user, "pk", "")), filters], sort_keys=True
        ).encode()
    ).hexdigest()
    token = request.query_params.get("cursor")
    if token:
        try:
            cursor = signing.loads(token, salt="hyzmat.collection")
            if cursor["scope"] != scope:
                raise ValueError
            queryset = queryset.filter(pk__gt=UUID(cursor["pk"]))
        except (signing.BadSignature, KeyError, TypeError, ValueError):
            raise DomainError("BAD_REQUEST", "Недействительный курсор списка.") from None

    rows = list(queryset.order_by("pk")[: limit + 1])
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = signing.dumps(
            {"scope": scope, "pk": str(rows[-1].pk)}, salt="hyzmat.collection", compress=True
        )
    return Response(
        {
            "results": serializer(rows, many=True, context={"request": request, **context}).data,
            "next_cursor": next_cursor,
        }
    )


def localized_name(obj, request) -> str:
    candidates = []
    header = request.headers.get("Accept-Language", "") if request else ""
    for position, item in enumerate(header.split(",", 20)):
        language, *parameters = item.strip().lower().split(";")
        code = language.split("-", 1)[0]
        if code not in {"ru", "tk"}:
            continue
        quality = 1.0
        for parameter in parameters:
            key, _, value = parameter.strip().partition("=")
            if key == "q":
                try:
                    quality = float(value)
                except ValueError:
                    quality = 0
        if 0 < quality <= 1:
            candidates.append((quality, -position, code))
    locale = max(candidates, default=(0, 0, "ru"))[2]
    return getattr(obj, f"name_{locale}")
