"""Offline provider-contract tests. No claim about actual Turkmenistan road quality."""
import asyncio
import copy
import io
import json
import math
import os
import sys
import threading
import unittest
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from hyzmat.geo.providers import Coordinate, GeoFailure, NominatimClient, OSRMClient, distance_straight_m, private_service_url
from hyzmat.integrations.http_json import UpstreamError, request_json, service_url
from hyzmat.core.trusted_proxy import TrustedProxyMiddleware

ORIGIN = Coordinate(37.96, 58.38)
DESTINATION = Coordinate(37.97, 58.39)
RESPONSE = {
    'code': 'Ok',
    'routes': [{'distance': 2345.6, 'duration': 301.2,
                'geometry': {'type': 'LineString', 'coordinates': [[58.38, 37.96], [58.39, 37.97]]}}],
    'waypoints': [{'distance': 4.4, 'location': [58.38, 37.96]}, {'distance': 8.2, 'location': [58.39, 37.97]}],
}


class CoordinatesTest(unittest.TestCase):
    def test_coordinate_order(self):
        self.assertEqual(ORIGIN.geojson(), [58.38, 37.96])
        self.assertEqual(ORIGIN.osrm(), '58.380000,37.960000')

    def test_invalid_numbers(self):
        for value in (math.nan, math.inf, -math.inf, True, '37.96', None, 91):
            with self.subTest(value=value), self.assertRaises(ValueError):
                Coordinate(value, 58.38)

    def test_bounding_box_is_only_a_guard(self):
        self.assertTrue(ORIGIN.in_tm_bbox())
        self.assertFalse(Coordinate(58.38, 37.96).in_tm_bbox())

    def test_haversine_identity_and_symmetry(self):
        self.assertEqual(distance_straight_m(ORIGIN, ORIGIN), 0)
        self.assertEqual(distance_straight_m(ORIGIN, DESTINATION), distance_straight_m(DESTINATION, ORIGIN))
        self.assertTrue(1300 < distance_straight_m(ORIGIN, DESTINATION) < 1600)


class URLTest(unittest.TestCase):
    def test_valid_internal_and_tls_urls(self):
        self.assertEqual(private_service_url('http://osrm:5000/'), 'http://osrm:5000')
        self.assertEqual(service_url('https://gateway.example/sms', https_only=True, allow_path=True), 'https://gateway.example/sms')

    def test_reject_unsafe_urls(self):
        for value in ('file:///etc/passwd', 'http://user:secret@host', 'https://host?q=secret',
                      'https://host#fragment', 'http://host:65536', '//host', 'http://host/path',
                      'https://host\n/header', 'http://host\\evil', 'https://'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                service_url(value)

    def test_public_demos_are_not_allowed(self):
        for host in ('router.project-osrm.org', 'nominatim.openstreetmap.org', 'routing.openstreetmap.de'):
            with self.subTest(host=host), self.assertRaises(ValueError):
                private_service_url('https://' + host)

    def test_production_sms_needs_tls(self):
        with self.assertRaises(ValueError):
            service_url('http://gateway.example/sms', https_only=True, allow_path=True)


class OSRMContractTest(unittest.TestCase):
    def setUp(self):
        self.client = OSRMClient('http://osrm:5000')
        self.patcher = patch('hyzmat.geo.providers.request_json', return_value=copy.deepcopy(RESPONSE))
        self.fetch = self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def expect_failure(self, code, payload):
        self.fetch.return_value = payload
        with self.assertRaises(GeoFailure) as caught:
            self.client.route(ORIGIN, DESTINATION)
        self.assertEqual(caught.exception.code, code)

    def test_route_fields_units_and_coordinate_order(self):
        result = self.client.route(ORIGIN, DESTINATION)
        self.assertEqual(result['distance_m'], 2346)
        self.assertEqual(result['duration_seconds'], 302)
        self.assertFalse(result['traffic_aware'])
        self.assertEqual(result['duration_kind'], 'static_estimate')
        url = self.fetch.call_args.args[0]
        self.assertIn('/58.380000,37.960000;58.390000,37.970000?', url)
        params = parse_qs(urlsplit(url).query)
        self.assertEqual(params['radiuses'], ['150;150'])
        self.assertEqual(params['overview'], ['full'])

    def test_routing_has_direction(self):
        self.client.route(DESTINATION, ORIGIN)
        self.assertIn('58.390000,37.970000;58.380000,37.960000', self.fetch.call_args.args[0])

    def test_tracking_can_omit_geometry(self):
        del self.fetch.return_value['routes'][0]['geometry']
        result = self.client.route(ORIGIN, DESTINATION, geometry=False)
        self.assertIsNone(result['geometry'])
        self.assertIn('overview=false', self.fetch.call_args.args[0])

    def test_no_route_and_no_segment_are_not_fallbacks(self):
        for code in ('NoRoute', 'NoSegment'):
            self.expect_failure('ROUTE_NOT_FOUND', {'code': code})

    def test_timeout_does_not_create_a_straight_line_route(self):
        self.fetch.side_effect = UpstreamError('private information must not escape')
        with self.assertRaises(GeoFailure) as caught:
            self.client.route(ORIGIN, DESTINATION)
        self.assertEqual(str(caught.exception), 'ROUTING_UNAVAILABLE')
        self.assertTrue(caught.exception.retryable)

    def test_outside_guard_never_calls_provider(self):
        with self.assertRaises(GeoFailure):
            self.client.route(Coordinate(0, 0), DESTINATION)
        self.fetch.assert_not_called()

    def test_unexpected_responses(self):
        for payload in ([], None, {}, {'code': 'Ok', 'routes': []}, {'code': 'InvalidQuery'}):
            with self.subTest(payload=payload):
                self.expect_failure('ROUTING_BAD_RESPONSE', payload)

    def test_distance_duration_must_be_finite_nonnegative_numbers(self):
        for field in ('distance', 'duration'):
            for value in (-1, math.nan, math.inf, '100', True, None):
                payload = copy.deepcopy(RESPONSE); payload['routes'][0][field] = value
                with self.subTest(field=field, value=value):
                    self.expect_failure('ROUTING_BAD_RESPONSE', payload)

    def test_snapping_radius_is_enforced_even_for_bad_provider(self):
        payload = copy.deepcopy(RESPONSE); payload['waypoints'][0]['distance'] = 151
        self.expect_failure('ROUTE_NOT_FOUND', payload)

    def test_two_waypoints_required(self):
        payload = copy.deepcopy(RESPONSE); payload['waypoints'] = []
        self.expect_failure('ROUTING_BAD_RESPONSE', payload)

    def test_invalid_geometries(self):
        for geometry in ({'type': 'Polygon', 'coordinates': []}, {'type': 'LineString', 'coordinates': [[58, 37]]},
                         {'type': 'LineString', 'coordinates': [['x', 37], [58, 38]]}):
            payload = copy.deepcopy(RESPONSE); payload['routes'][0]['geometry'] = geometry
            self.expect_failure('ROUTING_BAD_RESPONSE', payload)

    def test_route_outside_coarse_guard_rejected(self):
        payload = copy.deepcopy(RESPONSE); payload['routes'][0]['geometry']['coordinates'][1] = [0, 0]
        self.expect_failure('OUTSIDE_ROUTING_COVERAGE', payload)


class NominatimContractTest(unittest.TestCase):
    def setUp(self):
        self.client = NominatimClient('http://nominatim:8080')
        self.place = {'lat': '37.96', 'lon': '58.38', 'display_name': 'Example synthetic location',
                      'address': {'country_code': 'tm'}}

    @patch('hyzmat.geo.providers.request_json')
    def test_search_limits_country_language_and_results(self, fetch):
        other = {**self.place, 'address': {'country_code': 'uz'}}
        fetch.return_value = [other, self.place]
        results = self.client.search('test Aşgabat', language='tk')
        self.assertEqual(len(results), 1)
        params = parse_qs(urlsplit(fetch.call_args.args[0]).query)
        self.assertEqual(params['countrycodes'], ['tm'])
        self.assertEqual(params['accept-language'], ['tk,ru'])
        self.assertEqual(params['limit'], ['8'])

    @patch('hyzmat.geo.providers.request_json')
    def test_reverse_near_border_never_returns_foreign_address(self, fetch):
        fetch.return_value = {**self.place, 'address': {'country_code': 'uz'}}
        self.assertIsNone(self.client.reverse(ORIGIN))

    def test_invalid_place_does_not_crash(self):
        for item in (None, [], {}, {**self.place, 'address': []}, {**self.place, 'lat': 'NaN'},
                     {**self.place, 'display_name': ['unexpected']}):
            self.assertIsNone(self.client._place(item))

    @patch('hyzmat.geo.providers.request_json')
    def test_invalid_search_shape(self, fetch):
        fetch.return_value = {'error': 'not a result list'}
        with self.assertRaises(GeoFailure):
            self.client.search('test')

    def test_query_validation(self):
        for query in ('', 'x', 'a' * 201):
            with self.assertRaises(GeoFailure):
                self.client.search(query)


class FakeResponse(io.BytesIO):
    def __init__(self, body, content_type='application/json', encoding=None):
        super().__init__(body)
        self.headers = Message(); self.headers['Content-Type'] = content_type
        if encoding: self.headers['Content-Encoding'] = encoding


class TransportTest(unittest.TestCase):
    @patch('hyzmat.integrations.http_json.build_opener')
    def test_oversized_response(self, build):
        build.return_value.open.return_value = FakeResponse(b'123456789')
        with self.assertRaises(UpstreamError): request_json('https://example.test', max_bytes=8)

    @patch('hyzmat.integrations.http_json.build_opener')
    def test_invalid_json_nonfinite_or_html(self, build):
        for response in (FakeResponse(b'{"x":NaN}'), FakeResponse(b'not json'),
                         FakeResponse(b'{}', 'text/html'), FakeResponse(b'{}', encoding='gzip')):
            build.return_value.open.return_value = response
            with self.assertRaises(UpstreamError): request_json('https://example.test')

    @patch('hyzmat.integrations.http_json.build_opener')
    def test_request_is_bounded_and_carries_idempotency(self, build):
        build.return_value.open.return_value = FakeResponse(b'{"accepted":true}')
        request_json('https://example.test', body={'reference': 'test'}, headers={'Idempotency-Key': 'test'}, timeout=2)
        request = build.return_value.open.call_args.args[0]
        self.assertEqual(request.get_method(), 'POST')
        self.assertEqual(json.loads(request.data), {'reference': 'test'})
        self.assertEqual(request.get_header('Idempotency-key'), 'test')
        self.assertEqual(build.return_value.open.call_args.kwargs['timeout'], 2)

    def test_real_loopback_transport_and_redirect_blocking(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == '/redirect':
                    self.send_response(302); self.send_header('Location', '/ok'); self.end_headers(); return
                self.send_response(200); self.send_header('Content-Type', 'application/json'); self.end_headers()
                self.wfile.write(b'{"ok":true}')
            def log_message(self, *args): pass
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            base = f'http://127.0.0.1:{server.server_port}'
            with patch.dict(os.environ, {'HTTP_PROXY': 'http://127.0.0.1:1'}):
                self.assertEqual(request_json(base + '/ok'), {'ok': True})
            with self.assertRaises(UpstreamError): request_json(base + '/redirect')
        finally: server.shutdown(); server.server_close(); thread.join()


class TrustedProxyTest(unittest.IsolatedAsyncioTestCase):
    async def forward(self, peer='172.29.88.2', headers=None, kind='http'):
        seen = []
        async def app(scope, receive, send): seen.append(scope)
        middleware = TrustedProxyMiddleware(app, ['172.29.88.2/32'])
        scope = {'type': kind, 'scheme': 'http' if kind == 'http' else 'ws', 'client': (peer, 123),
                 'headers': headers if headers is not None else [(b'x-forwarded-proto', b'https'), (b'x-forwarded-for', b'203.0.113.3')]}
        await middleware(scope, None, None)
        return seen[0]

    async def test_trusted_proxy_sets_secure_scheme_and_real_ip(self):
        scope = await self.forward()
        self.assertEqual(scope['scheme'], 'https')
        self.assertEqual(scope['client'][0], '203.0.113.3')
        self.assertEqual(scope['headers'], [])

    async def test_untrusted_peer_cannot_spoof_scheme_or_client_ip(self):
        scope = await self.forward(peer='198.51.100.2')
        self.assertEqual(scope['scheme'], 'http')
        self.assertEqual(scope['client'][0], '198.51.100.2')
        self.assertEqual(scope['headers'], [])

    async def test_duplicate_headers_and_chains_are_not_trusted(self):
        scope = await self.forward(headers=[(b'x-forwarded-proto', b'https'), (b'x-forwarded-proto', b'http'),
                                           (b'x-forwarded-for', b'203.0.113.3, 127.0.0.1')])
        self.assertEqual(scope['scheme'], 'http')
        self.assertEqual(scope['client'][0], '172.29.88.2')

    async def test_websocket_scheme(self):
        self.assertEqual((await self.forward(kind='websocket'))['scheme'], 'wss')

    async def test_malformed_peer_is_safe(self):
        self.assertEqual((await self.forward(peer='not-an-ip'))['scheme'], 'http')


if __name__ == '__main__':
    unittest.main(verbosity=2)
