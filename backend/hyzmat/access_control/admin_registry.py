from django.db.models import Exists, OuterRef, Q, Subquery
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from hyzmat.accounts.models import User
from hyzmat.executors.models import (
    ExecutorProfile,
    ExecutorService,
    VerificationCase,
    VerificationKind,
    VerificationState,
)
from hyzmat.executors.services import _eligible_services
from hyzmat.orders.models import Order

from .admin_scope import ADMIN_PAGE_PARAMETERS, paginate_admin, require_scoped_action
from .authorization import scoped_queryset
from .models import Action
from .views import ERROR, AdminView

REGISTRY_RESPONSES = {400: ERROR, 401: ERROR, 403: ERROR}
DETAIL_RESPONSES = {**REGISTRY_RESPONSES, 404: ERROR}


class ScopeQuery(serializers.Serializer):
    region_id = serializers.UUIDField(required=False)
    category_id = serializers.UUIDField(required=False)


class UserRegistryQuery(ScopeQuery):
    status = serializers.ChoiceField(choices=User.Status, required=False)
    locale = serializers.ChoiceField(choices=User.Locale, required=False)


class ExecutorRegistryQuery(ScopeQuery):
    display_name = serializers.CharField(min_length=2, max_length=100, required=False)


class AdminUserEntry(serializers.Serializer):
    id = serializers.UUIDField()
    locale = serializers.ChoiceField(choices=User.Locale)
    status = serializers.ChoiceField(choices=User.Status)
    created_at = serializers.DateTimeField()


class AdminExecutorEntry(serializers.Serializer):
    id = serializers.UUIDField()
    display_name = serializers.CharField()
    created_at = serializers.DateTimeField()
    identity_status = serializers.ChoiceField(choices=["VERIFIED", "EXPIRED", "UNVERIFIED"])
    latest_identity_review_id = serializers.UUIDField(allow_null=True)
    latest_identity_review_state = serializers.ChoiceField(
        choices=VerificationState, allow_null=True
    )


class AdminExecutorServiceEntry(serializers.Serializer):
    id = serializers.UUIDField()
    city_id = serializers.UUIDField()
    region_id = serializers.UUIDField(source="city.region_id")
    category_id = serializers.UUIDField()
    service_area_id = serializers.UUIDField(allow_null=True)
    is_enabled = serializers.BooleanField(source="is_active")
    currently_eligible = serializers.BooleanField()
    latest_review_id = serializers.UUIDField(allow_null=True)
    latest_review_state = serializers.ChoiceField(
        choices=VerificationState.choices, allow_null=True
    )


class AdminUsersPage(serializers.Serializer):
    results = AdminUserEntry(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class AdminExecutorsPage(serializers.Serializer):
    results = AdminExecutorEntry(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class AdminExecutorServicesPage(serializers.Serializer):
    results = AdminExecutorServiceEntry(many=True)
    next_cursor = serializers.CharField(allow_null=True)


def _parse(serializer, request):
    filters = serializer(data=request.query_params)
    filters.is_valid(raise_exception=True)
    return dict(filters.validated_data)


def _filter_scope(queryset, region_field, filters):
    if "region_id" in filters:
        queryset = queryset.filter(**{region_field: filters["region_id"]})
    if "category_id" in filters:
        queryset = queryset.filter(category_id=filters["category_id"])
    return queryset


def _services(actor, action, filters):
    scoped = scoped_queryset(
        ExecutorService.objects.all(),
        actor,
        action,
        region_field="city__region_id",
        category_field="category_id",
    )
    return _filter_scope(scoped, "city__region_id", filters)


def _profiles(actor, action, filters):
    services = _services(actor, action, filters).filter(profile_id=OuterRef("pk"))
    visible = Q(Exists(services))
    if "category_id" not in filters:
        home = scoped_queryset(
            ExecutorProfile.objects.all(), actor, action, region_field="home_city__region_id"
        )
        home = _filter_scope(home, "home_city__region_id", filters)
        visible |= Q(pk__in=home.values("pk"))
    return ExecutorProfile.objects.filter(visible)


def _users(actor, filters):
    action = Action.USERS_REGISTRY_READ
    require_scoped_action(actor, action)
    orders = scoped_queryset(
        Order.objects.all(),
        actor,
        action,
        region_field="city__region_id",
        category_field="category_id",
    )
    orders = _filter_scope(orders, "city__region_id", filters)
    profiles = _profiles(actor, action, filters)
    visible = Q(Exists(orders.filter(client_id=OuterRef("pk")))) | Q(
        Exists(profiles.filter(user_id=OuterRef("pk")))
    )
    if not filters:
        global_accounts = scoped_queryset(User.objects.all(), actor, action)
        visible |= (
            Q(pk__in=global_accounts.values("pk"))
            & ~Exists(Order.objects.filter(client_id=OuterRef("pk")))
            & ~Exists(ExecutorProfile.objects.filter(user_id=OuterRef("pk")))
        )
    return User.objects.filter(visible).only("id", "locale", "status", "created_at")


def _executor_entries(actor, filters):
    action = Action.EXECUTORS_REGISTRY_READ
    require_scoped_action(actor, action)
    reviews = scoped_queryset(
        VerificationCase.objects.filter(
            profile_id=OuterRef("pk"),
            kind=VerificationKind.IDENTITY,
        ).exclude(state=VerificationState.DRAFT),
        actor,
        Action.EXECUTOR_IDENTITY_REVIEW,
        region_field="region_id",
    ).order_by("-created_at", "-pk")
    return (
        _profiles(actor, action, filters)
        .select_related("identity_approved_case")
        .only(
            "id",
            "display_name",
            "created_at",
            "identity_approved_case__kind",
            "identity_approved_case__state",
            "identity_approved_case__profile_id",
            "identity_approved_case__identity_valid_until",
        )
        .annotate(
            latest_identity_review_id=Subquery(reviews.values("pk")[:1]),
            latest_identity_review_state=Subquery(reviews.values("state")[:1]),
        )
    )


def _executor_data(profile, now):
    case = profile.identity_approved_case
    identity = "UNVERIFIED"
    if (
        case is not None
        and case.kind == VerificationKind.IDENTITY
        and case.profile_id == profile.pk
        and case.state == VerificationState.APPROVED
    ):
        expired = case.identity_valid_until is not None and case.identity_valid_until <= now
        identity = "EXPIRED" if expired else "VERIFIED"
    return {
        "id": profile.pk,
        "display_name": profile.display_name,
        "created_at": profile.created_at,
        "identity_status": identity,
        "latest_identity_review_id": profile.latest_identity_review_id,
        "latest_identity_review_state": profile.latest_identity_review_state,
    }


def _service_entries(actor, profile, filters):
    services = _services(actor, Action.EXECUTORS_REGISTRY_READ, filters)
    return services.filter(profile_id=profile.pk).select_related("city")


def _project_services(services, actor):
    currently_eligible = _eligible_services(
        ExecutorService.objects.filter(is_active=True, pk=OuterRef("pk")), now=timezone.now()
    )
    reviews = scoped_queryset(
        VerificationCase.objects.filter(
            service_id=OuterRef("pk"), kind=VerificationKind.CATEGORY
        ).exclude(state=VerificationState.DRAFT),
        actor,
        Action.EXECUTOR_SERVICE_REVIEW,
        region_field="region_id",
        category_field="category_id",
    ).order_by("-created_at", "-pk")
    return services.annotate(
        currently_eligible=Exists(currently_eligible),
        latest_review_id=Subquery(reviews.values("pk")[:1]),
        latest_review_state=Subquery(reviews.values("state")[:1]),
    )


class UsersRegistryView(AdminView):
    @extend_schema(
        operation_id="adminListUsers",
        tags=["admin-registry"],
        parameters=[*ADMIN_PAGE_PARAMETERS, UserRegistryQuery],
        responses={200: AdminUsersPage, **REGISTRY_RESPONSES},
        description="Requires admin.users.read. Orders and executor services confer exact scope. "
        "Regional grants also match the executor home region. "
        "Unlinked accounts require global access. Sorted by descending created_at and id.",
    )
    def get(self, request):
        filters = _parse(UserRegistryQuery, request)
        scope = {key: filters.pop(key) for key in ("region_id", "category_id") if key in filters}
        rows, cursor = paginate_admin(request, _users(request.user, scope).filter(**filters))
        return Response({"results": AdminUserEntry(rows, many=True).data, "next_cursor": cursor})


class UserRegistryDetailView(AdminView):
    @extend_schema(
        operation_id="adminGetUser",
        tags=["admin-registry"],
        responses={200: AdminUserEntry, **DETAIL_RESPONSES},
    )
    def get(self, request, user_id):
        user = get_object_or_404(_users(request.user, {}), pk=user_id)
        return Response(AdminUserEntry(user).data)


class ExecutorsRegistryView(AdminView):
    @extend_schema(
        operation_id="adminListExecutors",
        tags=["admin-registry"],
        parameters=[*ADMIN_PAGE_PARAMETERS, ExecutorRegistryQuery],
        responses={200: AdminExecutorsPage, **REGISTRY_RESPONSES},
        description="Requires admin.executors.read. Includes profiles with no KYC submission when "
        "their service pair or home region is within scope. "
        "Sorted by descending created_at and id.",
    )
    def get(self, request):
        filters = _parse(ExecutorRegistryQuery, request)
        display_name = filters.pop("display_name", None)
        queryset = _executor_entries(request.user, filters)
        if display_name:
            queryset = queryset.filter(display_name__icontains=display_name)
        rows, cursor = paginate_admin(request, queryset)
        now = timezone.now()
        entries = [_executor_data(profile, now) for profile in rows]
        return Response(
            {"results": AdminExecutorEntry(entries, many=True).data, "next_cursor": cursor}
        )


class ExecutorRegistryDetailView(AdminView):
    @extend_schema(
        operation_id="adminGetExecutor",
        tags=["admin-registry"],
        responses={200: AdminExecutorEntry, **DETAIL_RESPONSES},
    )
    def get(self, request, profile_id):
        profile = get_object_or_404(_executor_entries(request.user, {}), pk=profile_id)
        return Response(AdminExecutorEntry(_executor_data(profile, timezone.now())).data)


class ExecutorRegistryServicesView(AdminView):
    @extend_schema(
        operation_id="adminListExecutorServices",
        tags=["admin-registry"],
        parameters=[*ADMIN_PAGE_PARAMETERS, ScopeQuery],
        responses={200: AdminExecutorServicesPage, **DETAIL_RESPONSES},
        description="Requires admin.executors.read. Service eligibility is independent of review "
        "state. Latest review links additionally require executor.verify.review in the case scope.",
    )
    def get(self, request, profile_id):
        filters = _parse(ScopeQuery, request)
        profile = get_object_or_404(_executor_entries(request.user, {}), pk=profile_id)
        services = _project_services(_service_entries(request.user, profile, filters), request.user)
        rows, cursor = paginate_admin(request, services)
        return Response(
            {"results": AdminExecutorServiceEntry(rows, many=True).data, "next_cursor": cursor}
        )
