import json
from math import isfinite

from django.contrib.gis.geos import GEOSException, MultiPolygon, Polygon
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from .http import localized_name
from .models import City, Region, RegionKind, ServiceArea
from .services import launched_cities, launched_regions


class TerritoryFilter(serializers.Serializer):
    region_id = serializers.UUIDField(required=False)


class PublicRegionSerializer(serializers.ModelSerializer):
    parent_id = serializers.UUIDField(read_only=True, allow_null=True)
    name = serializers.SerializerMethodField()

    def get_name(self, obj) -> str:
        return localized_name(obj, self.context.get("request"))

    class Meta:
        model = Region
        fields = ("id", "code", "kind", "parent_id", "name")


class PublicCitySerializer(serializers.ModelSerializer):
    region_id = serializers.UUIDField(read_only=True)
    name = serializers.SerializerMethodField()

    def get_name(self, obj) -> str:
        return localized_name(obj, self.context.get("request"))

    class Meta:
        model = City
        fields = ("id", "code", "region_id", "name")


class ServiceAreaFilter(serializers.Serializer):
    city_id = serializers.UUIDField(required=False)


class PublicServiceAreaSerializer(serializers.ModelSerializer):
    city_id = serializers.UUIDField(read_only=True)
    name = serializers.SerializerMethodField()

    def get_name(self, obj) -> str:
        return localized_name(obj, self.context.get("request"))

    class Meta:
        model = ServiceArea
        fields = ("id", "city_id", "code", "name")


class ServiceAreaPageSerializer(serializers.Serializer):
    results = PublicServiceAreaSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class RegionPageSerializer(serializers.Serializer):
    results = PublicRegionSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class CityPageSerializer(serializers.Serializer):
    results = PublicCitySerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class AdminRegionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Region
        fields = (
            "id",
            "code",
            "name_ru",
            "name_tk",
            "kind",
            "parent",
            "source_reference",
            "is_launched",
            "version",
        )
        read_only_fields = ("id", "version")

    def validate(self, attrs):
        instance = self.instance
        kind = attrs.get("kind", instance.kind if instance else None)
        parent = attrs.get("parent", instance.parent if instance else None)
        if kind == RegionKind.DISTRICT:
            if parent is None or parent.kind == RegionKind.DISTRICT:
                raise serializers.ValidationError({"parent": "Укажите головную территорию."})
        elif parent is not None:
            raise serializers.ValidationError({"parent": "Головная территория не имеет родителя."})
        if instance and (kind != instance.kind or parent != instance.parent):
            raise serializers.ValidationError({"kind": "Тип и родитель установлены при создании."})
        launched = attrs.get("is_launched", instance.is_launched if instance else False)
        source = attrs.get("source_reference", instance.source_reference if instance else "")
        if launched and not source:
            raise serializers.ValidationError({"source_reference": "Подтвердите источник данных."})
        if launched and parent and not parent.is_launched:
            raise serializers.ValidationError({"is_launched": "Откройте родительскую территорию."})
        return attrs


class AdminCitySerializer(serializers.ModelSerializer):
    class Meta:
        model = City
        fields = (
            "id",
            "code",
            "name_ru",
            "name_tk",
            "region",
            "source_reference",
            "is_launched",
            "version",
        )
        read_only_fields = ("id", "version")

    def validate(self, attrs):
        instance = self.instance
        region = attrs.get("region", instance.region if instance else None)
        if instance and region != instance.region:
            raise serializers.ValidationError({"region": "Территория установлена при создании."})
        launched = attrs.get("is_launched", instance.is_launched if instance else False)
        source = attrs.get("source_reference", instance.source_reference if instance else "")
        if launched and not source:
            raise serializers.ValidationError({"source_reference": "Подтвердите источник данных."})
        if launched and not launched_regions().filter(pk=region.pk).exists():
            raise serializers.ValidationError({"is_launched": "Откройте территорию города."})
        return attrs


@extend_schema_field(
    {
        "type": "object",
        "description": "GeoJSON MultiPolygon with longitude/latitude coordinates in EPSG:4326.",
        "required": ["type", "coordinates"],
        "properties": {"type": {"const": "MultiPolygon"}, "coordinates": {"type": "array"}},
        "additionalProperties": False,
    }
)
class GeoJsonBoundary(serializers.JSONField):
    def to_internal_value(self, data):
        if not isinstance(data, dict) or set(data) != {"type", "coordinates"}:
            raise serializers.ValidationError("Ожидается геометрия GeoJSON.")
        if data["type"] != "MultiPolygon":
            raise serializers.ValidationError("Ожидается геометрия типа MultiPolygon.")
        coords = data["coordinates"]
        if not isinstance(coords, list) or not coords:
            raise serializers.ValidationError("Требуется массив полигонов.")
        point_count = 0
        for polygon in coords:
            if not isinstance(polygon, list) or not polygon:
                raise serializers.ValidationError("Полигон должен содержать кольца.")
            for ring in polygon:
                if not isinstance(ring, list) or len(ring) < 4 or ring[0] != ring[-1]:
                    raise serializers.ValidationError(
                        "Кольцо должно содержать минимум четыре точки."
                    )
                point_count += len(ring)
                if point_count > 5000:
                    raise serializers.ValidationError("Слишком большая геометрия.")
                for point in ring:
                    if (
                        not isinstance(point, list)
                        or len(point) != 2
                        or any(type(value) not in {int, float} for value in point)
                        or not (-180 <= point[0] <= 180 and -90 <= point[1] <= 90)
                        or not all(isfinite(value) for value in point)
                    ):
                        raise serializers.ValidationError("Ожидается пара координат EPSG:4326.")
        encoded = json.dumps(data)
        if len(encoded) > 100_000:
            raise serializers.ValidationError("Слишком большая геометрия.")
        try:
            geometry = MultiPolygon(*(Polygon(*polygon) for polygon in coords), srid=4326)
        except (GEOSException, ValueError, TypeError):
            raise serializers.ValidationError("Некорректная геометрия.") from None
        if geometry.empty or not geometry.valid or geometry.hasz:
            raise serializers.ValidationError("Требуется корректная двумерная геометрия.")
        x0, y0, x1, y1 = geometry.extent
        if not (-180 <= x0 <= x1 <= 180 and -90 <= y0 <= y1 <= 90):
            raise serializers.ValidationError("Координаты вне диапазона EPSG:4326.")
        return geometry

    def to_representation(self, value):
        return json.loads(value.geojson) if value else None


class AdminServiceAreaSerializer(serializers.ModelSerializer):
    boundary = GeoJsonBoundary(required=False, allow_null=True)

    class Meta:
        model = ServiceArea
        fields = (
            "id",
            "city",
            "code",
            "name_ru",
            "name_tk",
            "boundary",
            "source_reference",
            "is_active",
            "version",
        )
        read_only_fields = ("id", "version")

    def validate(self, attrs):
        instance = self.instance
        city = attrs.get("city", instance.city if instance else None)
        if instance and city != instance.city:
            raise serializers.ValidationError({"city": "Город устанавливается при создании."})
        active = attrs.get("is_active", instance.is_active if instance else False)
        source = attrs.get("source_reference", instance.source_reference if instance else "")
        boundary = attrs.get("boundary", instance.boundary if instance else None)
        if (active or boundary) and not source:
            raise serializers.ValidationError({"source_reference": "Подтвердите источник данных."})
        if active and not launched_cities().filter(pk=city.pk).exists():
            raise serializers.ValidationError({"is_active": "Откройте город."})
        return attrs


class AdminRegionPageSerializer(serializers.Serializer):
    results = AdminRegionSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class AdminCityPageSerializer(serializers.Serializer):
    results = AdminCitySerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class AdminServiceAreaPageSerializer(serializers.Serializer):
    results = AdminServiceAreaSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)
