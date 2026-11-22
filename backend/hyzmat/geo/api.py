"""Privacy-preserving geo API: request coordinates/addresses in POST bodies, not URLs."""
import json
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.contrib.gis.geos import Point
from drf_spectacular.utils import extend_schema
from redis.exceptions import RedisError
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.access_control.admin_scope import require_scoped_action
from hyzmat.access_control.authentication import AdminSessionAuthentication
from hyzmat.accounts.rate_limits import INCREMENT_WITH_TTL, _counter_store
from hyzmat.accounts.security import digest
from hyzmat.core.errors import DomainError
from hyzmat.core.views import ErrorEnvelopeSerializer

from . import runtime
from .models import ServiceArea
from .providers import Coordinate, GeoFailure
from .services import launched_cities

ERRORS = {code: ErrorEnvelopeSerializer for code in (400, 401, 403, 422, 429, 503)}


class CoordinateInput(serializers.Serializer):
    latitude = serializers.FloatField(min_value=-90, max_value=90)
    longitude = serializers.FloatField(min_value=-180, max_value=180)

    def validate(self, attrs):
        try:
            point = Coordinate(attrs["latitude"], attrs["longitude"])
        except ValueError:
            raise serializers.ValidationError("Требуются конечные координаты WGS84.") from None
        if not point.in_tm_bbox():
            raise serializers.ValidationError("Координаты вне области маршрутизации.")
        return attrs


class RouteInput(serializers.Serializer):
    origin = CoordinateInput()
    destination = CoordinateInput()


class PlaceSearchInput(serializers.Serializer):
    query = serializers.CharField(min_length=2, max_length=200, trim_whitespace=True)
    language = serializers.ChoiceField(choices=("ru", "tk"), default="ru")


class ReverseInput(CoordinateInput):
    language = serializers.ChoiceField(choices=("ru", "tk"), default="ru")


class SnappedPointSerializer(CoordinateInput):
    offset_m = serializers.FloatField(min_value=0)


class RouteGeometrySerializer(serializers.Serializer):
    type = serializers.ChoiceField(choices=("LineString",))
    coordinates = serializers.ListField(
        child=serializers.ListField(child=serializers.FloatField(), min_length=2, max_length=2),
        min_length=2,
    )


class RoadRouteSerializer(serializers.Serializer):
    provider = serializers.ChoiceField(choices=("osrm",))
    profile = serializers.ChoiceField(choices=("driving",))
    distance_m = serializers.IntegerField(min_value=0)
    duration_seconds = serializers.IntegerField(min_value=0)
    straight_line_m = serializers.IntegerField(min_value=0)
    geometry = RouteGeometrySerializer(allow_null=True)
    waypoints = SnappedPointSerializer(many=True)
    traffic_aware = serializers.BooleanField()
    duration_kind = serializers.ChoiceField(choices=("static_estimate",))
    dataset_version = serializers.CharField()
    computed_at = serializers.DateTimeField()
    cached = serializers.BooleanField()
    attribution = serializers.CharField()


class PlaceSerializer(CoordinateInput):
    label = serializers.CharField()
    source = serializers.ChoiceField(choices=("nominatim",))
    attribution = serializers.CharField()


class PlaceListSerializer(serializers.Serializer):
    results = PlaceSerializer(many=True)


class ReverseResultSerializer(serializers.Serializer):
    result = PlaceSerializer(allow_null=True)


class MapConfigSerializer(serializers.Serializer):
    routing_configured = serializers.BooleanField()
    geocoding_configured = serializers.BooleanField()
    tile_url_template = serializers.CharField(allow_blank=True)
    attribution = serializers.CharField()
    dataset_version = serializers.CharField(allow_blank=True)
    traffic_aware = serializers.BooleanField()
    max_snap_distance_m = serializers.IntegerField()


def map_configuration():
    # Configuration is not a successful provider probe and contains no internal URLs.
    return {
        "routing_configured": settings.HYZMAT_ROUTING_BACKEND == "osrm",
        "geocoding_configured": bool(settings.HYZMAT_NOMINATIM_URL),
        "tile_url_template": settings.HYZMAT_MAP_TILE_URL_TEMPLATE,
        "attribution": "© OpenStreetMap contributors",
        "dataset_version": settings.HYZMAT_ROUTING_DATASET_VERSION,
        "traffic_aware": False,
        "max_snap_distance_m": settings.HYZMAT_ROUTING_SNAP_RADIUS_M,
    }


def enforce_geo_limit(user, operation: str):
    store_settings = settings.CACHES["default"]
    store = _counter_store(store_settings["LOCATION"])
    key = f"{store_settings.get('KEY_PREFIX', 'hyzmat')}:geo:rate:{operation}:" + digest(
        "geo-user", str(user.pk)
    )
    maximum = settings.HYZMAT_GEO_REQUESTS_PER_MINUTE
    try:
        count = store.eval(INCREMENT_WITH_TTL, 1, key, 60)
    except (RedisError, OSError):
        raise DomainError("SERVICE_UNAVAILABLE", "Геосервис временно недоступен.",
                          status_code=503, retryable=True) from None
    if count > maximum:
        raise DomainError("RATE_LIMITED", "Слишком много геозапросов.",
                          status_code=429, retryable=True)


def geo_error(error: GeoFailure) -> DomainError:
    no_route = error.code in {"ROUTE_NOT_FOUND", "OUTSIDE_ROUTING_COVERAGE"}
    return DomainError(
        error.code,
        "Маршрут не найден. Уточните точку на дороге." if no_route
        else "Геосервис недоступен. Адрес можно указать вручную.",
        status_code=422 if no_route else 503, retryable=error.retryable,
    )


class MapConfigView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(exclude=True, operation_id="getGeoConfig", tags=["geo-routing"],
                   responses={200: MapConfigSerializer})
    def get(self, request):
        return Response(map_configuration())


class RouteView(APIView):
    def authorize(self, request):
        enforce_geo_limit(request.user, "route")

    @extend_schema(exclude=True, operation_id="calculateRoadRoute", tags=["geo-routing"], request=RouteInput,
                   responses={200: RoadRouteSerializer, **ERRORS},
                   description="Road estimate, not a fare or order authorization. Coordinates are WGS84.")
    def post(self, request):
        self.authorize(request)
        data = RouteInput(data=request.data)
        data.is_valid(raise_exception=True)
        try:
            result = runtime.route(Coordinate(**data.validated_data["origin"]),
                                   Coordinate(**data.validated_data["destination"]))
        except GeoFailure as error:
            raise geo_error(error) from None
        return Response(RoadRouteSerializer(result).data)


class SearchView(APIView):
    def authorize(self, request):
        enforce_geo_limit(request.user, "geocode")

    @extend_schema(exclude=True, operation_id="searchGeoPlaces", tags=["geo-routing"], request=PlaceSearchInput,
                   responses={200: PlaceListSerializer, **ERRORS})
    def post(self, request):
        self.authorize(request)
        data = PlaceSearchInput(data=request.data)
        data.is_valid(raise_exception=True)
        try:
            result = runtime.search(**data.validated_data)
        except GeoFailure as error:
            raise geo_error(error) from None
        return Response(PlaceListSerializer({"results": result}).data)


class ReverseView(APIView):
    def authorize(self, request):
        enforce_geo_limit(request.user, "geocode")

    @extend_schema(exclude=True, operation_id="reverseGeoPlace", tags=["geo-routing"], request=ReverseInput,
                   responses={200: ReverseResultSerializer, **ERRORS})
    def post(self, request):
        self.authorize(request)
        data = ReverseInput(data=request.data)
        data.is_valid(raise_exception=True)
        values = dict(data.validated_data)
        language = values.pop("language")
        try:
            result = runtime.reverse(Coordinate(**values), language=language)
        except GeoFailure as error:
            raise geo_error(error) from None
        return Response(ReverseResultSerializer({"result": result}).data)


class CoverageAreaSerializer(serializers.Serializer):
    city_id = serializers.UUIDField()
    service_area_id = serializers.UUIDField()


class CoverageSerializer(serializers.Serializer):
    covered = serializers.BooleanField()
    areas = CoverageAreaSerializer(many=True)


class CoverageView(APIView):
    @extend_schema(exclude=True, operation_id="checkGeoCoverage", tags=["geo-routing"], request=CoordinateInput,
                   responses={200: CoverageSerializer, **ERRORS})
    def post(self, request):
        enforce_geo_limit(request.user, "coverage")
        data = CoordinateInput(data=request.data)
        data.is_valid(raise_exception=True)
        point = Coordinate(**data.validated_data)
        rows = ServiceArea.objects.filter(
            is_active=True, city__in=launched_cities(),
            boundary__covers=Point(point.longitude, point.latitude, srid=4326),
        ).order_by("id").values("id", "city_id")[:100]
        areas = [{"city_id": row["city_id"], "service_area_id": row["id"]} for row in rows]
        return Response({"covered": bool(areas), "areas": areas})


class AdminGeoMixin:
    authentication_classes = (AdminSessionAuthentication,)

    def authorize(self, request):
        # Diagnostic computation on public map data, not access to user locations or orders.
        require_scoped_action(request.user, "geo.territories.manage")
        enforce_geo_limit(request.user, "admin-geo")


class AdminMapConfigView(AdminGeoMixin, APIView):
    @extend_schema(exclude=True, operation_id="adminGetGeoConfig", tags=["admin-geo"],
                   responses={200: MapConfigSerializer, **ERRORS})
    def get(self, request):
        self.authorize(request)
        return Response(map_configuration())


class AdminRouteView(AdminGeoMixin, RouteView):
    @extend_schema(exclude=True, operation_id="adminCalculateRoadRoute", tags=["admin-geo"], request=RouteInput,
                   responses={200: RoadRouteSerializer, **ERRORS})
    def post(self, request):
        return super().post(request)


class AdminSearchView(AdminGeoMixin, SearchView):
    @extend_schema(exclude=True, operation_id="adminSearchGeoPlaces", tags=["admin-geo"], request=PlaceSearchInput,
                   responses={200: PlaceListSerializer, **ERRORS})
    def post(self, request):
        return super().post(request)


class AdminReverseView(AdminGeoMixin, ReverseView):
    @extend_schema(exclude=True, operation_id="adminReverseGeoPlace", tags=["admin-geo"], request=ReverseInput,
                   responses={200: ReverseResultSerializer, **ERRORS})
    def post(self, request):
        return super().post(request)


@lru_cache(maxsize=1)
def geo_contract():
    return json.loads(Path(__file__).with_name("openapi.json").read_text(encoding="utf-8"))


class GeoContractView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(exclude=True)
    def get(self, request):
        return Response(geo_contract())
