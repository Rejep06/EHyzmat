from uuid import UUID

from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

from hyzmat.access_control.authentication import AdminSessionAuthentication
from hyzmat.access_control.authorization import require_permission, scoped_queryset
from hyzmat.access_control.models import Role, RoleGrant
from hyzmat.access_control.views import CSRF
from hyzmat.audit.services import record_admin_action
from hyzmat.core.errors import DomainError
from hyzmat.core.views import ErrorEnvelopeSerializer

from .http import IF_MATCH, PAGE_PARAMS, check_version, collection_response, versioned_response
from .models import City, Region, ServiceArea
from .serializers import (
    AdminCityPageSerializer,
    AdminCitySerializer,
    AdminRegionPageSerializer,
    AdminRegionSerializer,
    AdminServiceAreaPageSerializer,
    AdminServiceAreaSerializer,
    CityPageSerializer,
    PublicCitySerializer,
    PublicRegionSerializer,
    PublicServiceAreaSerializer,
    RegionPageSerializer,
    ServiceAreaFilter,
    ServiceAreaPageSerializer,
    TerritoryFilter,
)
from .services import launched_cities, launched_regions

ACTION = "geo.territories.manage"
LOCALE = OpenApiParameter("Accept-Language", str, OpenApiParameter.HEADER)
DUPLICATE = "Конфликт уникальности в справочнике."


class RegionListView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(
        operation_id="listRegions",
        tags=["territories"],
        parameters=[*PAGE_PARAMS, LOCALE],
        responses={200: RegionPageSerializer, 400: ErrorEnvelopeSerializer},
    )
    def get(self, request):
        return collection_response(request, launched_regions(), PublicRegionSerializer)


class CityListView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(
        operation_id="listCities",
        tags=["territories"],
        parameters=[*PAGE_PARAMS, LOCALE, TerritoryFilter],
        responses={200: CityPageSerializer, 400: ErrorEnvelopeSerializer},
    )
    def get(self, request):
        params = TerritoryFilter(data=request.query_params)
        params.is_valid(raise_exception=True)
        queryset = launched_cities()
        if "region_id" in params.validated_data:
            queryset = queryset.filter(region_id=params.validated_data["region_id"])
        return collection_response(request, queryset, PublicCitySerializer)


class ServiceAreaListView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(
        operation_id="listServiceAreas",
        tags=["territories"],
        parameters=[*PAGE_PARAMS, LOCALE, ServiceAreaFilter],
        responses={200: ServiceAreaPageSerializer, 400: ErrorEnvelopeSerializer},
    )
    def get(self, request):
        params = ServiceAreaFilter(data=request.query_params)
        params.is_valid(raise_exception=True)
        queryset = ServiceArea.objects.filter(is_active=True, city__in=launched_cities())
        if "city_id" in params.validated_data:
            queryset = queryset.filter(city_id=params.validated_data["city_id"])
        return collection_response(request, queryset, PublicServiceAreaSerializer)


def _requested_uuid(data, field):
    try:
        return UUID(str(data.get(field, "")))
    except (AttributeError, ValueError):
        raise DomainError("BAD_REQUEST", "Требуется корректный идентификатор.") from None


class AdminTerritoryView(APIView):
    authentication_classes = (AdminSessionAuthentication,)
    model = None
    serializer_class = None
    region_field = None

    def queryset(self, request):
        return scoped_queryset(
            self.model.objects.all(), request.user, ACTION, region_field=self.region_field
        )

    def get(self, request, pk=None):
        if pk is None:
            return collection_response(request, self.queryset(request), self.serializer_class)
        obj = get_object_or_404(self.queryset(request), pk=pk)
        return versioned_response(self.serializer_class(obj).data, obj.version)

    def post(self, request):
        region_id = self.creation_region(request)
        require_permission(request.user, ACTION, region_id=region_id)
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.require_launch_confirmation(request, serializer.validated_data)
        try:
            with transaction.atomic():
                obj = serializer.save()
                self.audit(request, obj, "create")
        except IntegrityError:
            raise DomainError("CONFLICT", DUPLICATE, status_code=409) from None
        return versioned_response(self.serializer_class(obj).data, obj.version, status=201)

    @transaction.atomic
    def patch(self, request, pk):
        scoped = self.queryset(request).values("pk")
        obj = get_object_or_404(self.model.objects.select_for_update().filter(pk__in=scoped), pk=pk)
        check_version(request, obj.version)
        serializer = self.serializer_class(obj, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        self.require_launch_confirmation(request, serializer.validated_data, obj)
        try:
            with transaction.atomic():
                obj = serializer.save(version=obj.version + 1)
                self.audit(request, obj, "update")
        except IntegrityError:
            raise DomainError("CONFLICT", DUPLICATE, status_code=409) from None
        return versioned_response(self.serializer_class(obj).data, obj.version)

    def creation_region(self, request):
        return None

    def require_launch_confirmation(self, request, values, obj=None):
        flag = "is_active" if self.model is ServiceArea else "is_launched"
        currently_open = getattr(obj, flag, False)
        next_open = values.get(flag, currently_open)
        source_changed = "source_reference" in values and (
            obj is None or values["source_reference"] != obj.source_reference
        )
        boundary_changed = (
            self.model is ServiceArea
            and "boundary" in values
            and (obj is None or values["boundary"] != obj.boundary)
        )
        if next_open and (not currently_open or source_changed or boundary_changed):
            is_owner = RoleGrant.objects.filter(
                user=request.user,
                role=Role.SUPER_ADMIN,
                starts_at__lte=timezone.now(),
                revoked_at__isnull=True,
                expires_at__isnull=True,
            ).exists()
            if not is_owner:
                raise DomainError(
                    "FORBIDDEN_SCOPE", "Запуск территории подтверждает владелец.", status_code=403
                )

    def audit(self, request, obj, operation):
        record_admin_action(request, f"{ACTION}.{operation}", obj._meta.label_lower, obj.pk)


ADMIN_CREATE_ERRORS = {code: ErrorEnvelopeSerializer for code in (400, 401, 403, 404, 409)}
ADMIN_DETAIL_ERRORS = {code: ErrorEnvelopeSerializer for code in (400, 401, 404)}
ADMIN_PATCH_ERRORS = {code: ErrorEnvelopeSerializer for code in (400, 401, 403, 404, 409, 412)}
TERRITORY_ETAG = OpenApiParameter(
    "ETag",
    str,
    OpenApiParameter.HEADER,
    response=[200, 201],
    description='Current quoted version to send in If-Match, e.g. "1".',
)


@extend_schema_view(
    get=extend_schema(
        operation_id="adminListRegions",
        tags=["admin-territories"],
        parameters=PAGE_PARAMS,
        responses={
            200: AdminRegionPageSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
        },
    ),
    post=extend_schema(
        operation_id="adminCreateRegion",
        tags=["admin-territories"],
        parameters=[CSRF, TERRITORY_ETAG],
        request=AdminRegionSerializer,
        responses={201: AdminRegionSerializer, **ADMIN_CREATE_ERRORS},
    ),
)
class AdminRegionListView(AdminTerritoryView):
    model = Region
    serializer_class = AdminRegionSerializer
    region_field = "pk"
    http_method_names = ("get", "post", "head", "options")


@extend_schema_view(
    get=extend_schema(
        operation_id="adminGetRegion",
        tags=["admin-territories"],
        parameters=[TERRITORY_ETAG],
        responses={200: AdminRegionSerializer, **ADMIN_DETAIL_ERRORS},
    ),
    patch=extend_schema(
        operation_id="adminUpdateRegion",
        tags=["admin-territories"],
        parameters=[IF_MATCH, CSRF, TERRITORY_ETAG],
        request=AdminRegionSerializer,
        responses={200: AdminRegionSerializer, **ADMIN_PATCH_ERRORS},
    ),
)
class AdminRegionDetailView(AdminRegionListView):
    http_method_names = ("get", "patch", "head", "options")


@extend_schema_view(
    get=extend_schema(
        operation_id="adminListCities",
        tags=["admin-territories"],
        parameters=PAGE_PARAMS,
        responses={
            200: AdminCityPageSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
        },
    ),
    post=extend_schema(
        operation_id="adminCreateCity",
        tags=["admin-territories"],
        parameters=[CSRF, TERRITORY_ETAG],
        request=AdminCitySerializer,
        responses={201: AdminCitySerializer, **ADMIN_CREATE_ERRORS},
    ),
)
class AdminCityListView(AdminTerritoryView):
    model = City
    serializer_class = AdminCitySerializer
    region_field = "region_id"
    http_method_names = ("get", "post", "head", "options")

    def creation_region(self, request):
        return _requested_uuid(request.data, "region")


@extend_schema_view(
    get=extend_schema(
        operation_id="adminGetCity",
        tags=["admin-territories"],
        parameters=[TERRITORY_ETAG],
        responses={200: AdminCitySerializer, **ADMIN_DETAIL_ERRORS},
    ),
    patch=extend_schema(
        operation_id="adminUpdateCity",
        tags=["admin-territories"],
        parameters=[IF_MATCH, CSRF, TERRITORY_ETAG],
        request=AdminCitySerializer,
        responses={200: AdminCitySerializer, **ADMIN_PATCH_ERRORS},
    ),
)
class AdminCityDetailView(AdminCityListView):
    http_method_names = ("get", "patch", "head", "options")


@extend_schema_view(
    get=extend_schema(
        operation_id="adminListServiceAreas",
        tags=["admin-territories"],
        parameters=PAGE_PARAMS,
        responses={
            200: AdminServiceAreaPageSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
        },
    ),
    post=extend_schema(
        operation_id="adminCreateServiceArea",
        tags=["admin-territories"],
        parameters=[CSRF, TERRITORY_ETAG],
        request=AdminServiceAreaSerializer,
        responses={201: AdminServiceAreaSerializer, **ADMIN_CREATE_ERRORS},
    ),
)
class AdminServiceAreaListView(AdminTerritoryView):
    model = ServiceArea
    serializer_class = AdminServiceAreaSerializer
    region_field = "city__region_id"
    http_method_names = ("get", "post", "head", "options")

    def creation_region(self, request):
        queryset = scoped_queryset(
            City.objects.all(), request.user, ACTION, region_field="region_id"
        )
        return get_object_or_404(queryset, pk=_requested_uuid(request.data, "city")).region_id


@extend_schema_view(
    get=extend_schema(
        operation_id="adminGetServiceArea",
        tags=["admin-territories"],
        parameters=[TERRITORY_ETAG],
        responses={200: AdminServiceAreaSerializer, **ADMIN_DETAIL_ERRORS},
    ),
    patch=extend_schema(
        operation_id="adminUpdateServiceArea",
        tags=["admin-territories"],
        parameters=[IF_MATCH, CSRF, TERRITORY_ETAG],
        request=AdminServiceAreaSerializer,
        responses={200: AdminServiceAreaSerializer, **ADMIN_PATCH_ERRORS},
    ),
)
class AdminServiceAreaDetailView(AdminServiceAreaListView):
    http_method_names = ("get", "patch", "head", "options")
