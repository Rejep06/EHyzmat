import importlib.util
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("merge_tiles", Path(__file__).resolve().parents[2] / "infra/geo/merge_png_mbtiles.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class MergeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "out.mbtiles"

    def source(self, name, x, value=b"A", format="png"):
        path = self.root / name
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.executescript("CREATE TABLE metadata(name,value); CREATE TABLE tiles(zoom_level,tile_column,tile_row,tile_data);")
            connection.execute("INSERT INTO metadata VALUES('format',?)", (format,))
            connection.execute("INSERT INTO tiles VALUES(3,?,1,?)", (x, module.PNG + value))
        return path

    def test_merge_disjoint(self):
        self.assertEqual(module.merge([self.source("a", 1), self.source("b", 2)], self.out), 2)

    def test_same_duplicate_deduplicated(self):
        self.assertEqual(module.merge([self.source("a", 1), self.source("b", 1)], self.out), 1)

    def test_conflict_fails_and_removes_partial_file(self):
        with self.assertRaises(ValueError):
            module.merge([self.source("a", 1), self.source("b", 1, b"B")], self.out)
        self.assertFalse(self.out.exists())

    def test_vector_not_accepted(self):
        with self.assertRaises(ValueError):
            module.merge([self.source("a", 1, format="pbf")], self.out)

    def test_no_overwrite(self):
        self.out.write_bytes(b"existing")
        with self.assertRaises(ValueError):
            module.merge([], self.out)
        self.assertEqual(self.out.read_bytes(), b"existing")


if __name__ == "__main__":
    unittest.main()
