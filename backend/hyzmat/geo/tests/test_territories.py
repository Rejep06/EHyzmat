from django.contrib.auth import get_user_model
from django.contrib.gis.geos import Point
from django.test import TestCase
from rest_framework import serializers
from rest_framework.test import APIClient

from hyzmat.access_control.models import Action, Permission, Role, RoleGrant, Scope
from hyzmat.geo.models import City, Region, RegionKind, ServiceArea
from hyzmat.geo.serializers import GeoJsonBoundary


class TerritoryTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.capital = Region.objects.create(
            code="capital",
            name_ru="Город с отдельным статусом",
            name_tk="Şäher",
            kind=RegionKind.INDEPENDENT_CITY,
            is_launched=True,
            source_reference="fixture",
        )
        self.unlaunched = Region.objects.create(
            code="hidden",
            name_ru="Закрытая область",
            name_tk="Ýapyk",
            kind=RegionKind.VELAYAT,
        )

    def test_public_collections_omit_hidden_territories_and_internal_metadata(self):
        city = City.objects.create(
            code="capital",
            name_ru="Столица",
            name_tk="Paýtagt",
            region=self.capital,
            is_launched=True,
            source_reference="fixture",
        )
        City.objects.create(
            code="hidden",
            name_ru="Закрытый город",
            name_tk="Ýapyk şäher",
            region=self.unlaunched,
            is_launched=True,
            source_reference="fixture",
        )
        regions = self.client.get("/api/v1/regions", HTTP_ACCEPT_LANGUAGE="ru;q=0.4, tk-TM;q=0.9")
        self.assertEqual(regions.status_code, 200)
        self.assertEqual(
            regions.json()["results"],
            [
                {
                    "id": str(self.capital.pk),
                    "code": "capital",
                    "kind": "INDEPENDENT_CITY",
                    "parent_id": None,
                    "name": "Şäher",
                },
            ],
        )
        cities = self.client.get("/api/v1/cities")
        self.assertEqual([obj["id"] for obj in cities.json()["results"]], [str(city.pk)])
        self.assertNotIn("source_reference", cities.json()["results"][0])

    def test_cursor_is_signed_and_bound_to_filters(self):
        for number in range(2):
            City.objects.create(
                code=f"city-{number}",
                name_ru="Город",
                name_tk="Şäher",
                region=self.capital,
                is_launched=True,
                source_reference="fixture",
            )
        params = {"limit": 1, "region_id": str(self.capital.pk)}
        page = self.client.get("/api/v1/cities", params).json()
        cursor = page["next_cursor"]
        self.assertIsNotNone(cursor)
        next_page = self.client.get("/api/v1/cities", {**params, "cursor": cursor})
        self.assertEqual(next_page.status_code, 200)
        self.assertNotEqual(next_page.json()["results"], page["results"])
        self.assertIsNone(next_page.json()["next_cursor"])
        mismatched = self.client.get("/api/v1/cities", {"cursor": cursor})
        tampered = self.client.get("/api/v1/cities", {**params, "cursor": cursor + "x"})
        self.assertEqual(mismatched.status_code, 400)
        self.assertEqual(tampered.status_code, 400)

    def test_boundary_roundtrip_and_real_postgis_query(self):
        city = City.objects.create(
            code="geo",
            name_ru="Город",
            name_tk="Şäher",
            region=self.capital,
        )
        field = GeoJsonBoundary()
        coordinates = [[[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]]]
        boundary = field.run_validation({"type": "MultiPolygon", "coordinates": coordinates})
        area = ServiceArea.objects.create(
            city=city,
            code="zone",
            name_ru="Зона",
            name_tk="Zolak",
            boundary=boundary,
            source_reference="synthetic test geometry",
        )
        hit = ServiceArea.objects.get(boundary__covers=Point(0.5, 0.5, srid=4326))
        self.assertEqual(hit.pk, area.pk)
        self.assertEqual(hit.boundary.srid, 4326)
        self.assertEqual(field.to_representation(hit.boundary)["coordinates"], coordinates)
        self.assertFalse(
            ServiceArea.objects.filter(boundary__covers=Point(2, 2, srid=4326)).exists()
        )

    def test_boundary_rejects_external_crs_and_nonnumeric_coordinates(self):
        field = GeoJsonBoundary()
        coordinates = [[[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]]]
        with self.assertRaises(serializers.ValidationError):
            field.run_validation(
                {
                    "type": "MultiPolygon",
                    "coordinates": coordinates,
                    "crs": {"type": "link", "properties": {"href": "https://example.invalid"}},
                }
            )
        coordinates[0][0][1][0] = "https://example.invalid"
        with self.assertRaises(serializers.ValidationError):
            field.run_validation({"type": "MultiPolygon", "coordinates": coordinates})

    def test_only_owner_confirms_launch_and_public_area_omits_source(self):
        city = City.objects.create(
            code="geo",
            name_ru="Город",
            name_tk="Şäher",
            region=self.capital,
        )
        access, _ = Permission.objects.get_or_create(code=Action.GEO_TERRITORIES_MANAGE)
        operator = get_user_model().objects.create(phone="+99365000005")
        owner = get_user_model().objects.create(phone="+99365000006")
        operator_grant = RoleGrant.objects.create(
            user=operator,
            scope=Scope.objects.create(region_id=self.capital.pk),
            role=Role.REGIONAL_MANAGER,
            reason="fixture",
        )
        owner_grant = RoleGrant.objects.create(
            user=owner,
            scope=Scope.objects.create(),
            role=Role.SUPER_ADMIN,
            reason="fixture",
        )
        operator_grant.permissions.add(access)
        owner_grant.permissions.add(access)
        path = f"/api/v1/admin/cities/{city.pk}"
        launch = {"is_launched": True, "source_reference": "owner confirmation fixture"}
        self.client.force_authenticate(operator)
        denied = self.client.patch(path, launch, format="json", HTTP_IF_MATCH='"1"')
        self.assertEqual(denied.status_code, 403)
        self.client.force_authenticate(owner)
        accepted = self.client.patch(path, launch, format="json", HTTP_IF_MATCH='"1"')
        self.assertEqual(accepted.status_code, 200, accepted.content)
        self.assertEqual(accepted.headers["ETag"], '"2"')
        area = self.client.post(
            "/api/v1/admin/service-areas",
            {
                "city": str(city.pk),
                "code": "service-area",
                "name_ru": "Зона",
                "name_tk": "Zolak",
                "source_reference": "test reference",
                "is_active": True,
            },
            format="json",
        )
        self.assertEqual(area.status_code, 201, area.content)
        self.client.force_authenticate(None)
        public = self.client.get("/api/v1/service-areas", {"city_id": str(city.pk)})
        self.assertEqual(public.status_code, 200)
        self.assertEqual(set(public.json()["results"][0]), {"id", "code", "name", "city_id"})
