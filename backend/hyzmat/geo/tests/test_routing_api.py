"""Requires the locked Django/PostGIS/Redis test environment; not an offline test."""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIRequestFactory, force_authenticate

from hyzmat.geo.api import (
    AdminRouteView,
    CoordinateInput,
    GeoContractView,
    MapConfigView,
    ReverseInput,
    RouteView,
)
from hyzmat.geo.providers import GeoFailure


class GeographicApiTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def request(self, payload):
        request = self.factory.post("/api/v1/geo/routes", payload, format="json")
        force_authenticate(request, user=SimpleNamespace(pk="fixture", is_authenticated=True))
        return request

    def test_coordinate_order_and_nonfinite_values(self):
        for payload in (
            {"latitude": 58.38, "longitude": 37.96},
            {"latitude": float("nan"), "longitude": 58.38},
            {"latitude": 37.96, "longitude": float("inf")},
        ):
            self.assertFalse(CoordinateInput(data=payload).is_valid())

    def test_reverse_input_language_is_not_passed_to_coordinate_constructor(self):
        value = ReverseInput(data={"latitude": 37.96, "longitude": 58.38, "language": "tk"})
        self.assertTrue(value.is_valid(), value.errors)
        self.assertEqual(value.validated_data["language"], "tk")

    @override_settings(HYZMAT_ROUTING_BACKEND="disabled", HYZMAT_NOMINATIM_URL="")
    def test_public_configuration_does_not_leak_provider_urls(self):
        response = MapConfigView.as_view()(self.factory.get("/api/v1/geo/config"))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["routing_configured"])
        self.assertNotIn("url", response.data)
        self.assertNotIn("osrm_url", response.data)

    def test_route_requires_authentication(self):
        response = RouteView.as_view()(self.factory.post("/api/v1/geo/routes", {}, format="json"))
        self.assertIn(response.status_code, (401, 403))

    @patch("hyzmat.geo.api.enforce_geo_limit")
    @patch("hyzmat.geo.api.runtime.route", side_effect=GeoFailure("ROUTE_NOT_FOUND"))
    def test_no_route_is_422_not_a_straight_line(self, upstream, limit):
        point = {"latitude": 37.96, "longitude": 58.38}
        response = RouteView.as_view()(self.request({"origin": point, "destination": point}))
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("distance_m", response.data)
        upstream.assert_called_once()
        limit.assert_called_once()

    @patch("hyzmat.geo.api.require_scoped_action")
    @patch("hyzmat.geo.api.enforce_geo_limit")
    @patch("hyzmat.geo.api.runtime.route", side_effect=GeoFailure("ROUTING_NOT_CONFIGURED"))
    def test_admin_diagnostic_requires_geo_permission(self, upstream, limit, grant):
        point = {"latitude": 37.96, "longitude": 58.38}
        response = AdminRouteView.as_view()(self.request({"origin": point, "destination": point}))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(grant.call_args.args[1], "geo.territories.manage")
        limit.assert_called_once()
        upstream.assert_called_once()

    def test_dedicated_contract_has_nine_operations(self):
        response = GeoContractView.as_view()(self.factory.get("/api/v1/geo/openapi"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["paths"]), 9)
        security = response.data["paths"]["/api/v1/admin/geo/routes"]["post"]["security"]
        self.assertEqual(security, [{"adminSession": []}])
