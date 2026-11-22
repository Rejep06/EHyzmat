import hashlib
import json

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from hyzmat.audit.services import record_admin_action
from hyzmat.core.errors import DomainError

from .authorization import require_permission
from .models import OWNER_ONLY_ACTIONS, Action, GrantCommand, Permission, Role, RoleGrant, Scope


def _command_hash(data):
    return hashlib.sha256(
        json.dumps(data, default=str, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _idempotent_command(request, operation, key, data):
    digest = _command_hash(data)
    command = (
        GrantCommand.objects.select_related("grant")
        .filter(actor=request.user, operation=operation, key=key)
        .first()
    )
    if command is not None and command.request_hash != digest:
        raise DomainError(
            "IDEMPOTENCY_CONFLICT", "Ключ уже использован с другими данными.", status_code=409
        )
    return command, digest


def _record_command(request, operation, key, digest, grant):
    GrantCommand.objects.create(
        actor=request.user, operation=operation, key=key, request_hash=digest, grant=grant
    )


def _validate_scope(role, region_id, category_id):
    if role == Role.REGIONAL_MANAGER and (region_id is None or category_id is not None):
        raise DomainError("BAD_REQUEST", "Региональному управляющему укажите только регион.")
    if role == Role.CATEGORY_MANAGER and (region_id is not None or category_id is None):
        raise DomainError("BAD_REQUEST", "Управляющему категорией укажите только категорию.")
    if (
        region_id is not None
        and not apps.get_model("geo", "Region").objects.filter(pk=region_id).exists()
    ):
        raise DomainError("BAD_REQUEST", "Неизвестный регион.")
    if (
        category_id is not None
        and not apps.get_model("catalog", "Category").objects.filter(pk=category_id).exists()
    ):
        raise DomainError("BAD_REQUEST", "Неизвестная категория.")


@transaction.atomic
def create_grant(request, *, key, data):
    users = get_user_model().objects
    users.select_for_update().get(pk=request.user.pk)
    require_permission(request.user, Action.GRANTS_MANAGE)
    if data["user_id"] == request.user.pk:
        raise DomainError("SELF_GRANT_FORBIDDEN", "Нельзя назначить себе грант.", status_code=403)
    data = {**data, "permissions": sorted(data["permissions"])}
    previous, digest = _idempotent_command(request, "create", key, data)
    if previous:
        return previous.grant, False

    role = data["role"]
    permissions = data["permissions"]
    region_id, category_id = data.get("region_id"), data.get("category_id")
    _validate_scope(role, region_id, category_id)
    if role == Role.SUPER_ADMIN or OWNER_ONLY_ACTIONS.intersection(permissions):
        raise DomainError(
            "FORBIDDEN_SCOPE", "Полномочие владельца не делегируется.", status_code=403
        )
    if role == Role.CATEGORY_MANAGER and any(code.startswith("jobs.") for code in permissions):
        raise DomainError("BAD_REQUEST", "Для модерации вакансий требуется отдельный грант.")
    user = users.select_for_update().filter(pk=data["user_id"]).first()
    if user is None:
        raise DomainError("NOT_FOUND", "Пользователь не найден.", status_code=404)

    now = timezone.now()
    expires_at = data.get("expires_at")
    if expires_at is not None and expires_at <= now:
        raise DomainError("BAD_REQUEST", "Укажите будущий срок окончания гранта.")
    scope, _ = Scope.objects.get_or_create(region_id=region_id, category_id=category_id)
    if role == Role.CATEGORY_MANAGER:
        existing = RoleGrant.objects.filter(scope=scope, role=role, revoked_at__isnull=True)
        existing.filter(expires_at__lte=now).update(revoked_at=now)
        if existing.exists():
            raise DomainError(
                "CATEGORY_MANAGER_EXISTS",
                "У категории уже есть действующий управляющий.",
                status_code=409,
            )
    grant = RoleGrant.objects.create(
        user=user,
        scope=scope,
        role=role,
        starts_at=now,
        expires_at=expires_at,
        granted_by=request.user,
        reason=data["reason"],
    )
    grant.permissions.add(*(Permission.objects.get_or_create(code=code)[0] for code in permissions))
    _record_command(request, "create", key, digest, grant)
    record_admin_action(request, "access.grant.create", "RoleGrant", grant.id, data["reason"])
    return grant, True


@transaction.atomic
def revoke_grant(request, *, grant_id, key, reason):
    get_user_model().objects.select_for_update().get(pk=request.user.pk)
    require_permission(request.user, Action.GRANTS_MANAGE)
    previous, digest = _idempotent_command(
        request, "revoke", key, {"grant_id": grant_id, "reason": reason}
    )
    grant = previous.grant if previous else RoleGrant.objects.filter(pk=grant_id).first()
    if grant is None:
        raise DomainError("NOT_FOUND", "Грант не найден.", status_code=404)
    if grant.user_id == request.user.pk:
        code = "FORBIDDEN_SCOPE" if grant.role == Role.SUPER_ADMIN else "SELF_GRANT_FORBIDDEN"
        raise DomainError(code, "Нельзя отозвать свой грант.", status_code=403)
    if previous:
        return previous.grant
    if grant.role == Role.SUPER_ADMIN:
        raise DomainError("FORBIDDEN_SCOPE", "Грант владельца нельзя отозвать.", status_code=403)
    get_user_model().objects.select_for_update().get(pk=grant.user_id)
    if grant.revoked_at is not None:
        raise DomainError("INVALID_TRANSITION", "Грант уже отозван.", status_code=409)
    grant.revoked_at = timezone.now()
    grant.revoked_by = request.user
    grant.save(update_fields=["revoked_at", "revoked_by"])
    _record_command(request, "revoke", key, digest, grant)
    record_admin_action(request, "access.grant.revoke", "RoleGrant", grant.id, reason)
    return grant
