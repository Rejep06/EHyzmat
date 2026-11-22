#!/usr/bin/env python3
"""Merge locally rendered, licensed PNG MBTiles. Never download public tile servers.

Input tiles must use MBTiles/TMS rows. Conflicting duplicate tiles are rejected.
"""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

PNG = b"\x89PNG\r\n\x1a\n"


def merge(inputs, destination):
    if destination.exists():
        raise ValueError("Destination already exists; refusing overwrite")
    count = 0
    try:
        with closing(sqlite3.connect(destination)) as output, output:
            output.executescript("CREATE TABLE metadata(name TEXT PRIMARY KEY, value TEXT);"
                "CREATE TABLE tiles(zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB,"
                "PRIMARY KEY(zoom_level,tile_column,tile_row));")
            for path in inputs:
                with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as source:
                    metadata = dict(source.execute("SELECT name,value FROM metadata"))
                    if metadata.get("format") != "png":
                        raise ValueError("Only PNG raster MBTiles are supported")
                    for z, x, y, data in source.execute("SELECT zoom_level,tile_column,tile_row,tile_data FROM tiles"):
                        if (type(z) is not int or not 0 <= z <= 20 or type(x) is not int or type(y) is not int
                                or not 0 <= x < 2**z or not 0 <= y < 2**z or not isinstance(data, bytes)
                                or not data.startswith(PNG) or len(data) > 5_000_000):
                            raise ValueError("Invalid raster tile")
                        old = output.execute("SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?", (z, x, y)).fetchone()
                        if old:
                            if old[0] != data:
                                raise ValueError("Conflicting tiles: export non-overlapping zooms/areas using one style")
                        else:
                            output.execute("INSERT INTO tiles VALUES(?,?,?,?)", (z, x, y, data))
                            count += 1
            if not count:
                raise ValueError("No tiles supplied")
            lo, hi = output.execute("SELECT min(zoom_level),max(zoom_level) FROM tiles").fetchone()
            output.executemany("INSERT INTO metadata VALUES(?,?)", {
                "name": "Hyzmat locally rendered map", "format": "png", "type": "baselayer", "version": "1.3",
                "minzoom": str(lo), "maxzoom": str(hi), "attribution": "© OpenStreetMap contributors",
            }.items())
        return count
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("inputs", nargs="+", type=Path)
    args = parser.parse_args()
    print(f"Merged {merge(args.inputs, args.output)} PNG tiles. Check city coverage, styling and attribution before use.")


if __name__ == "__main__":
    main()
