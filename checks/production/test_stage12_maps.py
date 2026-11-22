import hashlib
import importlib.util
import io
import json
import sqlite3
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'infra/maps'))
sys.path.insert(0, str(ROOT / 'backend'))
import map_gateway as gateway
import bake_png_mbtiles as baker
from hyzmat.integrations.payment_contract import checkout_url


def png():
    def chunk(kind, data):
        return struct.pack('!I', len(data)) + kind + data + struct.pack('!I', zlib.crc32(kind + data))
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('!2I5B', 256, 256, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(b'\0' * (256 * 3 + 1) * 256)) + chunk(b'IEND', b'')


class MapGatewayTests(unittest.TestCase):
    def test_valid_coordinates(self):
        self.assertEqual(gateway.coordinate('/12/2712/1579.png'), (12, 2712, 1579))

    def test_invalid_coordinates(self):
        for path in ['/../1.png', '/12/-1/2.png', '/19/1/1.png', '/0/1/0.png', '/1/0/0.png?url=https://evil.test', '/+1/0/0.png']:
            with self.subTest(path=path):
                self.assertIsNone(gateway.coordinate(path))

    def test_png_validation(self):
        self.assertTrue(gateway.validate_png(png()))
        for body in [b'<html/>', b'\x89PNG\r\n\x1a\n', png()[:16] + struct.pack('!II', 512, 512) + png()[24:]]:
            self.assertFalse(gateway.validate_png(body))

    def test_renderer_url_not_user_proxy(self):
        self.assertEqual(gateway.renderer_url('http://map-renderer:8080/styles/hyzmat'), 'http://map-renderer:8080/styles/hyzmat')
        for value in ['file:///etc/passwd', 'http://user:secret@host/styles/x', 'http://host/styles/x?q=1', 'http://host/styles/x#ref']:
            with self.assertRaises(ValueError):
                gateway.renderer_url(value)

    def test_requires_source(self):
        with self.assertRaises(ValueError):
            gateway.TileSource()

    def test_renderer_cache_avoids_duplicate_fetch(self):
        source = gateway.TileSource(renderer='http://map-renderer:8080/styles/hyzmat')
        with patch.object(gateway, 'fetch_png', return_value=png()) as fetch:
            self.assertEqual(source.tile((12, 2712, 1579)), png())
            self.assertEqual(source.tile((12, 2712, 1579)), png())
            fetch.assert_called_once()

    def test_cache_has_memory_bound(self):
        body = png()
        source = gateway.TileSource(renderer='http://map-renderer:8080/styles/hyzmat', budget=len(body))
        with patch.object(gateway, 'fetch_png', return_value=body):
            source.tile((1, 0, 0)); source.tile((1, 1, 0))
        self.assertEqual(len(source.cache), 1)
        self.assertLessEqual(source.size, len(body))

    def test_renderer_busy_fails_closed(self):
        source = gateway.TileSource(renderer='http://map-renderer:8080/styles/hyzmat')
        for _ in range(4):
            source.render_slots.acquire()
        with self.assertRaises(OSError):
            source.tile((1, 0, 0))

    def test_raster_archive_tms_and_fallback(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'map.mbtiles'
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE metadata (name TEXT, value TEXT)')
                db.execute("INSERT INTO metadata VALUES ('format','png')")
                db.execute('CREATE TABLE tiles (zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB)')
                db.execute('INSERT INTO tiles VALUES (1,0,1,?)', (png(),))
            source = gateway.TileSource(path, 'http://map-renderer:8080/styles/hyzmat')
            with patch.object(gateway, 'fetch_png', return_value=png()) as fetch:
                self.assertEqual(source.tile((1, 0, 0)), png())
                fetch.assert_not_called()
                source.tile((1, 1, 1)); fetch.assert_called_once()

    def test_bake_only_private_server(self):
        self.assertEqual(baker.renderer_url('http://map-renderer:8080/styles/hyzmat'), 'http://map-renderer:8080/styles/hyzmat')
        for url in ['https://tile.openstreetmap.org', 'http://evil.test', 'file:///tmp/map', 'http://localhost@evil.test/x']:
            with self.assertRaises(ValueError):
                baker.renderer_url(url)

    def test_bake_coverage_is_bounded_and_unique(self):
        tiles = baker.tile_coordinates(baker.AREAS.values(), 15)
        self.assertGreater(len(tiles), 500)
        self.assertLess(len(tiles), 60000)
        self.assertEqual(len(tiles), len(set(tiles)))
        self.assertTrue(all(gateway.coordinate(f'/{z}/{x}/{y}.png') == (z, x, y) for z, x, y in tiles))

    def test_style_has_no_public_tile_sources(self):
        style = json.loads((ROOT / 'infra/maps/hyzmat.json').read_text())
        self.assertEqual(style['version'], 8)
        self.assertEqual(style['sources']['tm']['url'], 'mbtiles://turkmenistan.mbtiles')
        self.assertTrue(any(layer.get('source-layer') == 'transportation' for layer in style['layers']))
        self.assertTrue(any(layer.get('source-layer') == 'transportation_name' for layer in style['layers']))
        self.assertNotIn('https://', json.dumps(style['sources']))


class PaymentUrlTests(unittest.TestCase):
    def test_approved_https_checkout(self):
        url = 'https://checkout.bank.example/session?id=sample'
        self.assertEqual(checkout_url(url, ('checkout.bank.example',)), url)

    def test_reject_unapproved_redirect_targets(self):
        for url in ['http://checkout.bank.example', 'https://evil.test', 'https://checkout.bank.example.evil.test',
                    'https://u:p@checkout.bank.example', 'https://checkout.bank.example:444',
                    'https://checkout.bank.example/a\\b', 'https://checkout.bank.example/#fragment',
                    'https://checkout.bank.example/ bad', None, 42, '']:
            with self.subTest(url=url), self.assertRaises((ValueError, TypeError)):
                checkout_url(url, ('checkout.bank.example',))



class LocalHttpMapTests(unittest.TestCase):
    """Actual loopback HTTP transport; native renderer is still a synthetic source."""

    def setUp(self):
        import threading
        self.source = gateway.TileSource(renderer='http://map-renderer:8080/styles/hyzmat')
        self.mock = patch.object(gateway, 'fetch_png', return_value=png())
        self.mock.start()
        self.server = gateway.Server(('127.0.0.1', 0), self.source)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.mock.stop()

    def test_png_over_http_and_conditional_etag(self):
        from urllib.error import HTTPError
        from urllib.request import Request, urlopen
        with urlopen(self.url + '/12/2712/1579.png') as result:
            self.assertEqual(result.status, 200)
            self.assertEqual(result.headers['Content-Type'], 'image/png')
            self.assertEqual(result.read(), png())
            etag = result.headers['ETag']
        with self.assertRaises(HTTPError) as caught:
            urlopen(Request(self.url + '/12/2712/1579.png', headers={'If-None-Match': etag}))
        self.assertEqual(caught.exception.code, 304)
        caught.exception.close()

    def test_head_and_health(self):
        from urllib.request import Request, urlopen
        with urlopen(Request(self.url + '/1/0/0.png', method='HEAD')) as result:
            self.assertEqual(int(result.headers['Content-Length']), len(png()))
            self.assertEqual(result.read(), b'')
        with urlopen(self.url + '/health/live') as result:
            self.assertEqual(result.status, 200)

    def test_unknown_and_injected_path_not_fetched(self):
        from urllib.error import HTTPError
        from urllib.request import urlopen
        for path in ['/99/0/0.png', '/1/0/0.png?url=http://evil.test', '/1/-1/0.png']:
            with self.subTest(path=path), self.assertRaises(HTTPError) as caught:
                urlopen(self.url + path)
            self.assertEqual(caught.exception.code, 404)
            caught.exception.close()


if __name__ == '__main__':
    unittest.main()
