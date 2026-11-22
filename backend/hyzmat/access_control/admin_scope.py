import json
from hashlib import sha256

from django.core import signing
from django.db.models import Q
from django.utils import timezone
from django.utils.crypto import salted_hmac
from drf_spectacular.utils import OpenApiParameter

from hyzmat.core.errors import DomainError

from .authorization import _active, _grants, is_restricted
from .models import Restriction, RoleGrant

ADMIN_PAGE_PARAMETERS = [
    OpenApiParameter("cursor", str, description="Cursor bound to access revision and filters."),
    OpenApiParameter("limit", {"type": "integer", "minimum": 1, "maximum": 100, "default": 40}),
]
CURSOR_SALT = "hyzmat.admin.cursor.v1"


def _boundaries(record):
    return {
        "region_id": record.scope.region_id if record.scope_id else None,
        "category_id": record.scope.category_id if record.scope_id else None,
        "valid_from": record.starts_at,
        "valid_until": record.expires_at,
    }


def access_snapshot(user):
    """Project only a staff member's effective rules, including their active limits."""
    now = timezone.now()
    grants = (
        _active(RoleGrant.objects.filter(user=user), now=now)
        .select_related("scope")
        .prefetch_related("permissions")
        .order_by("pk")
    )
    rules = [
        {
            "grant_id": grant.pk,
            "role": grant.role,
            "actions": sorted(permission.code for permission in grant.permissions.all()),
            **_boundaries(grant),
        }
        for grant in grants
    ]
    active_restrictions = (
        _active(Restriction.objects.filter(user=user), now=now)
        .select_related("scope")
        .order_by("pk")
    )
    restrictions = [
        {
            "restriction_id": restriction.pk,
            "kind": restriction.kind,
            "action": restriction.action or None,
            "sanction": restriction.sanction or None,
            "jobs_scope": restriction.jobs_scope,
            **_boundaries(restriction),
        }
        for restriction in active_restrictions
    ]
    revision = salted_hmac(
        "hyzmat.admin.access.v1",
        json.dumps([user.pk, rules, restrictions], default=str, sort_keys=True),
        algorithm="sha256",
    ).hexdigest()
    return {"access_revision": revision, "rules": rules, "restrictions": restrictions}


def access_revision(user):
    return access_snapshot(user)["access_revision"]


def require_scoped_action(user, action, *, roles=None):
    """Require the capability globally or within some scope; rows still need scoped_queryset."""
    if (
        not user
        or not user.is_authenticated
        or not user.is_active
        or is_restricted(user, action)
        or not _grants(user, action, roles=roles).exists()
    ):
        raise DomainError("FORBIDDEN_SCOPE", "Недостаточно полномочий.", status_code=403)


def _cursor_value(row, field):
    for section in field.split("__"):
        row = getattr(row, section)
    return str(row)


def _seek(fields, ordering, position):
    prefix = Q()
    window = Q(pk__in=[])
    for field, sort_key, value in zip(fields, ordering, position, strict=True):
        lookup = "lt" if sort_key.startswith("-") else "gt"
        window |= prefix & Q(**{f"{field}__{lookup}": value})
        prefix &= Q(**{field: value})
    return window


def paginate_admin(
    request,
    queryset,
    *,
    ordering=("-created_at", "-id"),
    default_limit=40,
    max_limit=100,
    revision=None,
):
    """Seek by non-null sort keys ending in a stable unique field."""
    try:
        limit = int(request.query_params.get("limit", default_limit))
        if not 1 <= limit <= max_limit:
            raise ValueError
    except (TypeError, ValueError):
        raise DomainError(
            "BAD_REQUEST", f"Размер страницы должен быть от 1 до {max_limit}."
        ) from None

    filters = {key: values for key, values in request.query_params.lists() if key != "cursor"}
    context = [
        str(request.user.pk),
        revision or access_revision(request.user),
        request.path,
        ordering,
        filters,
    ]
    context_hash = sha256(json.dumps(context, sort_keys=True).encode()).hexdigest()
    fields = [field.lstrip("-") for field in ordering]
    token = request.query_params.get("cursor")
    if token is not None:
        try:
            if len(token) > 4096:
                raise ValueError
            cursor = signing.loads(token, salt=CURSOR_SALT)
            if cursor["context"] != context_hash:
                raise ValueError
            queryset = queryset.filter(_seek(fields, ordering, cursor["position"]))
        except (signing.BadSignature, KeyError, TypeError, ValueError):
            raise DomainError("BAD_REQUEST", "Недействительный курсор списка.") from None
    rows = list(queryset.order_by(*ordering)[: limit + 1])
    if len(rows) <= limit:
        return rows, None
    rows = rows[:limit]
    cursor = signing.dumps(
        {
            "context": context_hash,
            "position": [_cursor_value(rows[-1], field) for field in fields],
        },
        salt=CURSOR_SALT,
        compress=True,
    )
    return rows, cursor
