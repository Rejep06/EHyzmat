from typing import ClassVar
from uuid import uuid4

from django.contrib.gis.db import models


class RegionKind(models.TextChoices):
    VELAYAT = "VELAYAT", "Велаят"
    INDEPENDENT_CITY = "INDEPENDENT_CITY", "Город с отдельным статусом"
    DISTRICT = "DISTRICT", "Подчинённая территория"


class Territory(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    code = models.SlugField(max_length=64, unique=True)
    name_ru = models.CharField(max_length=120)
    name_tk = models.CharField(max_length=120)
    is_launched = models.BooleanField(default=False)
    source_reference = models.CharField(max_length=240, blank=True)
    version = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return self.code

    class Meta:
        abstract = True


class Region(Territory):
    kind = models.CharField(max_length=20, choices=RegionKind)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT)

    def __str__(self) -> str:
        return self.code

    class Meta:
        indexes: ClassVar = [models.Index(fields=["parent", "kind"], name="geo_region_parent_kind")]
        constraints: ClassVar = [
            models.CheckConstraint(
                condition=(
                    models.Q(kind=RegionKind.DISTRICT, parent__isnull=False)
                    | models.Q(
                        kind__in=[RegionKind.VELAYAT, RegionKind.INDEPENDENT_CITY],
                        parent__isnull=True,
                    )
                ),
                name="geo_region_admin_hierarchy",
            ),
            models.CheckConstraint(
                condition=models.Q(is_launched=False) | ~models.Q(source_reference=""),
                name="geo_region_launch_source",
            ),
        ]


class City(Territory):
    region = models.ForeignKey(Region, on_delete=models.PROTECT, related_name="cities")

    def __str__(self) -> str:
        return self.code

    class Meta:
        indexes: ClassVar = [
            models.Index(fields=["region", "is_launched"], name="geo_city_region_launch")
        ]
        constraints: ClassVar = [
            models.CheckConstraint(
                condition=models.Q(is_launched=False) | ~models.Q(source_reference=""),
                name="geo_city_launch_source",
            )
        ]


class ServiceArea(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    city = models.ForeignKey(City, on_delete=models.PROTECT, related_name="service_areas")
    code = models.SlugField(max_length=64)
    name_ru = models.CharField(max_length=120)
    name_tk = models.CharField(max_length=120)
    boundary = models.MultiPolygonField(srid=4326, null=True, blank=True)
    source_reference = models.CharField(max_length=240, blank=True)
    is_active = models.BooleanField(default=False)
    version = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return self.code

    class Meta:
        indexes: ClassVar = [
            models.Index(fields=["city", "is_active"], name="geo_area_city_active")
        ]
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["city", "code"], name="geo_area_city_code"),
            models.CheckConstraint(
                condition=(
                    models.Q(boundary__isnull=True, is_active=False)
                    | ~models.Q(source_reference="")
                ),
                name="geo_area_verified_source",
            ),
        ]
