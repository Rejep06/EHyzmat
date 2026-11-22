import importlib.util
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("tile_server", ROOT / "infra/geo/tile_server.py")
tiles = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tiles)


class TilesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.path = Path(cls.temporary.name) / "test.mbtiles"
        cls.tile = tiles.PNG + b"synthetic fixture, not a geographic map"
        with sqlite3.connect(cls.path) as db:
            db.execute("CREATE TABLE metadata (name TEXT, value TEXT)")
            db.execute("INSERT INTO metadata VALUES ('format','png')")
            db.execute("CREATE TABLE tiles (zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB)")
            db.execute("INSERT INTO tiles VALUES (3,4,5,?)", (cls.tile,))
            db.execute("INSERT INTO tiles VALUES (3,4,4,?)", (b"<svg>not PNG</svg>",))
        cls.server = tiles.TileServer(("127.0.0.1", 0), cls.path)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.temporary.cleanup()

    def test_xyz_to_tms(self):
        self.assertEqual(tiles.read_tile(self.path, 3, 4, 2), self.tile)

    def test_missing_tile(self):
        self.assertIsNone(tiles.read_tile(self.path, 3, 0, 0))

    def test_bounds(self):
        for args in ((20, 0, 0), (-1, 0, 0), (3, 8, 0), (3, 0, -1)):
            with self.subTest(args=args):
                self.assertIsNone(tiles.read_tile(self.path, *args))

    def test_reject_non_png(self):
        self.assertIsNone(tiles.read_tile(self.path, 3, 4, 3))

    def test_get_png(self):
        with urlopen(self.url + "/3/4/2.png", timeout=2) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers['Content-Type'], 'image/png')
            self.assertEqual(response.read(), self.tile)

    def test_head(self):
        with urlopen(Request(self.url + "/3/4/2.png", method='HEAD'), timeout=2) as response:
            self.assertEqual(response.read(), b'')
            self.assertEqual(int(response.headers['Content-Length']), len(self.tile))

    def test_conditional_get(self):
        with urlopen(self.url + "/3/4/2.png", timeout=2) as response:
            etag = response.headers['ETag']
        with self.assertRaises(HTTPError) as error:
            urlopen(Request(self.url + '/3/4/2.png', headers={'If-None-Match': etag}), timeout=2)
        self.assertEqual(error.exception.code, 304)
        error.exception.close()

    def test_no_arbitrary_paths(self):
        for path in ('/../secret', '/0/0/0.pbf', '/3/4/2.png?q=secret', '/19/9999999/0.png'):
            with self.subTest(path=path), self.assertRaises(HTTPError) as error:
                urlopen(self.url + path, timeout=2)
            self.assertEqual(error.exception.code, 404)
            error.exception.close()

    def test_vector_file_rejected(self):
        path = Path(self.temporary.name) / 'vector.mbtiles'
        with sqlite3.connect(path) as db:
            db.execute('CREATE TABLE metadata(name TEXT, value TEXT)')
            db.execute("INSERT INTO metadata VALUES('format','pbf')")
        with self.assertRaises(ValueError):
            tiles.validate_tiles(path)


if __name__ == '__main__':
    unittest.main(verbosity=2)
