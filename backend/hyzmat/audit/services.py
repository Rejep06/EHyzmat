from django.db import transaction

from .models import AccessLog, AdminAction, AuditEvent
from .scopes import capture_scope


def record_event(action, target_type, target_id, *, actor=None, request_id=None, scope=None):
    region_id, category_id = capture_scope(target_type, target_id) if scope is None else scope
    return AuditEvent.objects.create(
        actor=actor,
        action=action,
        target_type=target_type,
        target_id=target_id,
        request_id=request_id,
        region_id=region_id,
        category_id=category_id,
    )


@transaction.atomic
def record_admin_action(request, action, target_type, target_id, reason=""):
    event = record_event(
        action,
        target_type,
        target_id,
        actor=request.user,
        request_id=getattr(request, "request_id", None),
    )
    return AdminAction.objects.create(event=event, reason=reason)


@transaction.atomic
def record_sensitive_access(request, action, target_type, target_id, *, reason, case_id):
    if not reason.strip() or case_id is None:
        raise ValueError("Sensitive access requires a case and a reason.")
    event = record_event(
        action,
        target_type,
        target_id,
        actor=request.user,
        request_id=getattr(request, "request_id", None),
    )
    return AccessLog.objects.create(
        event=event,
        reason=reason,
        purpose=getattr(request, "access_purpose", ""),
        case_id=case_id,
    )
