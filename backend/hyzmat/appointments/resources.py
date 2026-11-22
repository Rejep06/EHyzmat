from dataclasses import dataclass
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.access_control.authorization import is_restricted
from hyzmat.billing.entitlements import standard_access_filter
from hyzmat.catalog.models import AssignmentMode, Category, PricingModel, Workflow
from hyzmat.core.errors import DomainError
from hyzmat.executors.models import ExecutorService
from hyzmat.executors.services import _eligible_services
from hyzmat.geo.models import City
from hyzmat.orders.commands import _command_lock, _digest

from .models import (
    AppointmentBranch,
    AppointmentManagementCommand,
    AppointmentProvider,
    AppointmentService,
    AppointmentStaffResource,
    ProviderKind,
    StaffServicePermission,
)

MANAGE_ACTION = "appointments.manage"


def _eligible_appointment_services(owner, city, category, *, now):
    return _eligible_services(
        ExecutorService.objects.filter(
            profile__user_id=owner,
            city_id=city,
            category_id=category,
            is_active=True,
            pricing_model=PricingModel.FIXED,
            service_area_id__isnull=True,
        ),
        now=now,
    )


def public_services(*, now=None, require_entitlement=True):
    now = now or timezone.now()
    permitted_provider = _eligible_appointment_services(
        OuterRef("branch__provider__owner_id"),
        OuterRef("branch__city_id"),
        OuterRef("category_id"),
        now=now,
    )
    if require_entitlement:
        permitted_provider = permitted_provider.filter(
            standard_access_filter("profile__user_id", now=now)
        )
    return AppointmentService.objects.filter(
        Exists(permitted_provider),
        is_active=True,
        branch__is_active=True,
        branch__provider__is_active=True,
        category__workflow=Workflow.APPOINTMENT,
        category__current_config__assignment_modes__contains=[AssignmentMode.DIRECT],
    ).select_related("branch__city", "branch__provider", "category__current_config")


def eligible_resources(service, *, now=None, retained_resource_id=None):
    now = now or timezone.now()
    qualified_staff = _eligible_appointment_services(
        OuterRef("executor_id"), service.branch.city_id, service.category_id, now=now
    )
    queryset = (
        AppointmentStaffResource.objects.filter(
            branch_id=service.branch_id,
            is_active=True,
            service_permissions__service=service,
        )
        .filter(
            Exists(qualified_staff)
            | Q(executor_id__isnull=True, branch__provider__kind=ProviderKind.ORGANIZATION)
        )
        .select_related("executor")
        .order_by("pk")
    )
    entitled = standard_access_filter("executor_id", now=now)
    if entitled:
        # An unlinked salon resource operates under its provider's access.
        entitled |= Q(executor_id__isnull=True)
        if retained_resource_id is not None:
            entitled |= Q(pk=retained_resource_id)
        queryset = queryset.filter(entitled)
    return queryset


def _require_access(actor, *, region_id=None, category_id=None):
    if not actor or not actor.is_authenticated or not actor.is_active:
        raise DomainError("AUTH_REQUIRED", "Требуется вход в аккаунт.", status_code=401)
    if is_restricted(actor, MANAGE_ACTION, region_id=region_id, category_id=category_id):
        raise DomainError("FORBIDDEN_SCOPE", "Управление расписанием недоступно.", status_code=403)


def owned_providers(actor):
    return AppointmentProvider.objects.filter(owner=actor)


def require_provider_owner(actor, provider_id, *, lock=False):
    queryset = owned_providers(actor)
    if lock:
        queryset = queryset.select_for_update(no_key=True)
    provider = queryset.filter(pk=provider_id).first()
    if provider is None:
        raise NotFound()
    _require_access(actor)
    return provider


def lock_branch(branch_id):
    branch = (
        AppointmentBranch.objects.select_for_update(of=("self",), no_key=True)
        .select_related("city", "provider__owner")
        .filter(pk=branch_id)
        .first()
    )
    if branch is None:
        raise NotFound()
    return branch


def require_branch_owner(actor, branch_id, *, lock=False):
    queryset = AppointmentBranch.objects.filter(provider__owner=actor).select_related(
        "city", "provider__owner"
    )
    if lock:
        queryset = queryset.select_for_update(of=("self",), no_key=True)
    branch = queryset.filter(pk=branch_id).first()
    if branch is None:
        raise NotFound()
    _require_access(actor, region_id=branch.city.region_id)
    return branch


def _owned_branch_object(model, actor, object_id, *, lock=False):
    obj = (
        model.objects.filter(branch__provider__owner=actor, pk=object_id)
        .select_related("branch__city", "branch__provider")
        .first()
    )
    if obj is None:
        raise NotFound()
    branch = require_branch_owner(actor, obj.branch_id, lock=lock)
    if lock:
        obj.refresh_from_db()
    obj.branch = branch
    _require_access(
        actor, region_id=branch.city.region_id, category_id=getattr(obj, "category_id", None)
    )
    return obj


def require_staff_owner(actor, staff_id, *, lock=False):
    return _owned_branch_object(AppointmentStaffResource, actor, staff_id, lock=lock)


def require_service_owner(actor, service_id, *, lock=False):
    return _owned_branch_object(AppointmentService, actor, service_id, lock=lock)


def _active_visits(**scope):
    from .booking_models import AppointmentBooking

    return AppointmentBooking.objects.filter(
        status__in=(
            AppointmentBooking.Status.CONFIRMED,
            AppointmentBooking.Status.CHECKED_IN,
            AppointmentBooking.Status.IN_SERVICE,
        ),
        **scope,
    )


def _check_no_active_visits(**scope):
    if _active_visits(**scope).exists():
        raise DomainError(
            "CALENDAR_CONFLICT",
            "Сначала перенесите или отмените действующие записи.",
            status_code=409,
        )


def _require_version(expected_version, obj):
    if expected_version != f'"{obj.version}"':
        raise DomainError(
            "STALE_VERSION",
            "Версия объекта изменилась или отсутствует If-Match.",
            status_code=412,
            fields={"version": obj.version},
        )


def _update_record(obj, values):
    changed = {field: value for field, value in values.items() if getattr(obj, field) != value}
    if changed:
        for field, value in changed.items():
            setattr(obj, field, value)
        obj.version += 1
        obj.save(update_fields=[*changed, "version"])
    return obj


def check_timezone(value):
    try:
        if value != "UTC" and "/" not in value:
            raise ValueError()
        ZoneInfo(value)
    except (ValueError, ZoneInfoNotFoundError):
        raise DomainError("BAD_REQUEST", "Укажите действительный часовой пояс IANA.") from None
    return value


def _check_policy(*, min_lead_minutes, horizon_days, cancel_notice_minutes):
    if max(min_lead_minutes, cancel_notice_minutes) >= horizon_days * 1440:
        raise DomainError("BAD_REQUEST", "Интервалы должны быть меньше горизонта записи.")


@dataclass(frozen=True)
class ManagementResult:
    object_id: UUID
    version: int
    replayed: bool = False


@transaction.atomic
def execute_management(*, actor, command, key, payload, operation):
    _require_access(actor)
    _command_lock("appointments.management", actor.pk, command, key)
    digest = _digest(payload)
    previous = AppointmentManagementCommand.objects.filter(
        actor=actor, command=command, key=key
    ).first()
    if previous is not None:
        if previous.payload_digest != digest:
            raise DomainError(
                "IDEMPOTENCY_CONFLICT",
                "Ключ уже использован с другими параметрами.",
                status_code=409,
            )
        return ManagementResult(previous.object_id, previous.object_version, replayed=True)
    obj = operation()
    AppointmentManagementCommand.objects.create(
        actor=actor,
        command=command,
        key=key,
        payload_digest=digest,
        object_id=obj.pk,
        object_version=obj.version,
    )
    return ManagementResult(obj.pk, obj.version)


def create_provider(actor, **values):
    _require_access(actor)
    return AppointmentProvider.objects.create(owner=actor, **values)


def update_provider(actor, provider_id, expected_version, **values):
    provider = require_provider_owner(actor, provider_id, lock=True)
    _require_version(expected_version, provider)
    if values.get("is_active") is False and provider.is_active:
        # Booking and branch-level edits lock branch rows. Hold them while checking all visits.
        list(
            provider.branches.select_for_update(no_key=True)
            .order_by("pk")
            .values_list("pk", flat=True)
        )
        _check_no_active_visits(service__branch__provider=provider)
    return _update_record(provider, values)


def create_branch(actor, provider_id, *, city_id, **values):
    provider = require_provider_owner(actor, provider_id, lock=True)
    city = City.objects.filter(pk=city_id).first()
    if city is None:
        raise NotFound()
    _require_access(actor, region_id=city.region_id)
    branch = AppointmentBranch(provider=provider, city=city, **values)
    check_timezone(branch.timezone)
    _check_policy(
        min_lead_minutes=branch.min_lead_minutes,
        horizon_days=branch.horizon_days,
        cancel_notice_minutes=branch.cancel_notice_minutes,
    )
    branch.save()
    return branch


def update_branch(actor, branch_id, expected_version, **values):
    branch = require_branch_owner(actor, branch_id, lock=True)
    _require_version(expected_version, branch)
    if "timezone" in values:
        check_timezone(values["timezone"])
    _check_policy(
        **{
            field: values.get(field, getattr(branch, field))
            for field in ("min_lead_minutes", "horizon_days", "cancel_notice_minutes")
        }
    )
    if any(
        field in values and values[field] != getattr(branch, field)
        for field in ("timezone", "address")
    ) or (values.get("is_active") is False and branch.is_active):
        _check_no_active_visits(service__branch=branch)
    previous_version = branch.version
    _update_record(branch, values)
    if branch.version != previous_version:
        branch.services.update(version=F("version") + 1)
    return branch


def create_staff(actor, branch_id, *, link_self=False, **values):
    branch = require_branch_owner(actor, branch_id, lock=True)
    executor = actor if link_self or branch.provider.kind == ProviderKind.INDIVIDUAL else None
    if executor is not None and branch.resources.filter(executor=executor).exists():
        raise DomainError("CONFLICT", "Аккаунт уже связан с ресурсом филиала.", status_code=409)
    return AppointmentStaffResource.objects.create(branch=branch, executor=executor, **values)


def update_staff(actor, staff_id, expected_version, **values):
    resource = require_staff_owner(actor, staff_id, lock=True)
    _require_version(expected_version, resource)
    if values.get("is_active") is False and resource.is_active:
        _check_no_active_visits(resource=resource)
    return _update_record(resource, values)


def create_service(actor, branch_id, *, category_id, **values):
    branch = require_branch_owner(actor, branch_id, lock=True)
    _require_access(actor, region_id=branch.city.region_id, category_id=category_id)
    category = Category.objects.filter(pk=category_id, workflow=Workflow.APPOINTMENT).first()
    if category is None:
        raise NotFound()
    return AppointmentService.objects.create(branch=branch, category=category, **values)


def update_service(actor, service_id, expected_version, **values):
    service = require_service_owner(actor, service_id, lock=True)
    _require_version(expected_version, service)
    if values.get("is_active") is False and service.is_active:
        _check_no_active_visits(service=service)
    return _update_record(service, values)


def replace_staff_permissions(actor, service_id, expected_version, *, staff_ids):
    service = require_service_owner(actor, service_id, lock=True)
    _require_version(expected_version, service)
    staff_ids = set(staff_ids)
    if service.branch.resources.filter(pk__in=staff_ids).count() != len(staff_ids):
        raise NotFound()
    current = set(service.staff_permissions.values_list("resource_id", flat=True))
    removed, added = current - staff_ids, staff_ids - current
    if removed:
        _check_no_active_visits(service=service, resource_id__in=removed)
        service.staff_permissions.filter(resource_id__in=removed).delete()
    if added:
        StaffServicePermission.objects.bulk_create(
            [
                StaffServicePermission(service=service, resource_id=staff_id)
                for staff_id in sorted(added)
            ]
        )
    if removed or added:
        service.version += 1
        service.save(update_fields=("version",))
    return service
