from django.db.models import Exists, OuterRef, Q
from django.db.models.functions import Now
from django.utils import timezone

from hyzmat.core.errors import DomainError

from .models import Restriction, RestrictionKind, RoleGrant
from .sanction_policy import blocked_by_sanction, sanction_action_filter


def _active(queryset, *, now=None):
    if now is None:
        now = timezone.now()
    return queryset.filter(starts_at__lte=now, revoked_at__isnull=True).filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=now)
    )


def _grants(user, action, *, roles=None, now=None):
    grants = _active(RoleGrant.objects.filter(user=user, permissions__code=action), now=now)
    if roles is not None:
        grants = grants.filter(role__in=roles)
    return grants


def _restrictions(user_id, actions, *, now=None):
    return _active(
        Restriction.objects.filter(user_id=user_id).filter(
            Q(kind=RestrictionKind.ACCOUNT)
            | Q(kind=RestrictionKind.ACTION, action__in=actions)
            | sanction_action_filter(actions)
            | (
                Q(kind=RestrictionKind.SERVICE_AREA)
                & ~Q(scope__region_id__isnull=True, scope__category_id__isnull=True)
            )
        ),
        now=now,
    )


def _matching_restrictions(actions, *, user_id, region_id=None, category_id=None):
    region = Q(scope__region_id__isnull=True)
    category = Q(scope__category_id__isnull=True)
    if region_id is not None:
        region |= Q(scope__region_id=region_id)
    if category_id is not None:
        category |= Q(scope__category_id=category_id)
    return _restrictions(user_id, actions).filter(region, category)


def restricted_user_exists(action, *, user_id, region_id=None, category_id=None):
    return Exists(
        _matching_restrictions(
            (action,), user_id=user_id, region_id=region_id, category_id=category_id
        )
    )


def is_restricted(user, action, *, region_id=None, category_id=None):
    if not user or not user.is_authenticated:
        return False
    return _matching_restrictions(
        (action,), user_id=user.pk, region_id=region_id, category_id=category_id
    ).exists()


def restricted_actions(user, actions, *, region_id=None, category_id=None):
    if not user or not user.is_authenticated:
        return set()
    actions = set(actions)
    restrictions = _matching_restrictions(
        actions, user_id=user.pk, region_id=region_id, category_id=category_id
    ).values_list("kind", "action", "sanction", "jobs_scope")
    blocked = set()
    for kind, action, sanction, jobs_scope in restrictions:
        if kind in (RestrictionKind.ACCOUNT, RestrictionKind.SERVICE_AREA):
            return actions
        if kind == RestrictionKind.ACTION:
            blocked.add(action)
        else:
            blocked.update(
                code for code in actions if blocked_by_sanction(sanction, jobs_scope, code)
            )
    return blocked


def has_active_staff_grant(user):
    return user.is_active and _active(RoleGrant.objects.filter(user=user)).exists()


def has_permission(user, action, *, region_id=None, category_id=None, roles=None):
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if is_restricted(user, action, region_id=region_id, category_id=category_id):
        return False
    return any(
        (region is None or region == region_id) and (category is None or category == category_id)
        for region, category in _grants(user, action, roles=roles).values_list(
            "scope__region_id", "scope__category_id"
        )
    )


def require_permission(user, action, *, region_id=None, category_id=None, roles=None):
    if not has_permission(user, action, region_id=region_id, category_id=category_id, roles=roles):
        raise DomainError("FORBIDDEN_SCOPE", "Недостаточно полномочий.", status_code=403)


def _scope_match(dimension, object_field):
    match = Q(**{f"scope__{dimension}__isnull": True})
    if object_field is not None:
        match |= Q(**{f"scope__{dimension}": OuterRef(object_field)})
    return match


def scoped_queryset(queryset, user, action, *, region_field=None, category_field=None, roles=None):
    if not user or not user.is_authenticated or not user.is_active:
        return queryset.none()

    exact_scope = _scope_match("region_id", region_field) & _scope_match(
        "category_id", category_field
    )
    active_grants = _grants(user, action, roles=roles, now=Now()).filter(exact_scope)
    restrictions = _restrictions(user.pk, (action,), now=Now()).filter(exact_scope)
    return queryset.filter(Exists(active_grants), ~Exists(restrictions))
