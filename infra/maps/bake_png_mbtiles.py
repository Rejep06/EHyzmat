#!/usr/bin/env python3
"""Bake a bounded PNG archive from YOUR private renderer; never scrape public tiles."""
import argparse
import hashlib
import json
import math
import sqlite3
import time
from pathlib import Path
from urllib.parse import urlsplit

from map_gateway import fetch_png

# Technical coverage, NOT administrative boundaries or approved taxi service areas.
AREAS = {
    "overview": (52.0, 35.0, 67.0, 43.0, 5, 9),
    "ashgabat": (58.15, 37.75, 58.65, 38.15, 10, 16),
    "turkmenabat": (63.35, 38.90, 63.80, 39.30, 10, 16),
}


def xyz(lon, lat, zoom):
    size = 1 << zoom
    x = int((lon + 180) / 360 * size)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * size)
    return max(0, min(size - 1, x)), max(0, min(size - 1, y))


def tile_coordinates(areas, max_zoom):
    unique = set()
    for west, south, east, north, low, high in areas:
        for zoom in range(low, min(high, max_zoom) + 1):
            x1, y1 = xyz(west, north, zoom)
            x2, y2 = xyz(east, south, zoom)
            for x in range(x1, x2 + 1):
                for y in range(y1, y2 + 1):
                    unique.add((zoom, x, y))
    return sorted(unique)


def renderer_url(value):
    parts = urlsplit(value)
    if (parts.scheme != "http" or parts.hostname not in {"127.0.0.1", "localhost", "map-renderer"}
            or parts.username or parts.password or parts.query or parts.fragment):
        raise ValueError("Use only your loopback or Compose map-renderer, not a public tile server.")
    return value.rstrip("/")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--renderer", default="http://127.0.0.1:8089/styles/hyzmat")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--max-zoom", type=int, choices=range(9, 17), default=15)
    parser.add_argument("--max-tiles", type=int, default=60000)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    endpoint = renderer_url(args.renderer)
    coords = tile_coordinates(AREAS.values(), args.max_zoom)
    if not 1 <= args.max_tiles <= 100000 or len(coords) > args.max_tiles:
        raise SystemExit(f"Refused {len(coords)} tiles; reduce zoom or review --max-tiles (<=100000).")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    existed = args.output.exists()
    if existed and not args.resume:
        raise SystemExit("Output exists. Use another path, or --resume with the SAME dataset.")
    with sqlite3.connect(args.output) as db:
        db.execute("CREATE TABLE IF NOT EXISTS metadata(name TEXT PRIMARY KEY, value TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS tiles(zoom_level INTEGER, tile_column INTEGER, "
                   "tile_row INTEGER, tile_data BLOB, PRIMARY KEY(zoom_level,tile_column,tile_row))")
        fingerprint = hashlib.sha256(json.dumps([args.dataset, AREAS, args.max_zoom], sort_keys=True).encode()).hexdigest()
        old = dict(db.execute("SELECT name,value FROM metadata"))
        if existed and old.get("hyzmat_fingerprint") != fingerprint:
            raise SystemExit("Archive belongs to another dataset or coverage; refusing to mix releases.")
        meta = {"name": "Hyzmat Turkmenistan", "format": "png", "type": "baselayer", "version": "1.3",
                "scheme": "tms", "minzoom": "5", "maxzoom": str(args.max_zoom),
                "bounds": "52,35,67,43", "attribution": "© OpenStreetMap contributors; OpenMapTiles",
                "hyzmat_dataset": args.dataset, "hyzmat_fingerprint": fingerprint, "hyzmat_complete": "false"}
        db.executemany("INSERT OR REPLACE INTO metadata VALUES (?,?)", meta.items())
        db.commit()
        for index, (zoom, x, y) in enumerate(coords, 1):
            row = (1 << zoom) - 1 - y
            if not db.execute("SELECT 1 FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?",
                              (zoom, x, row)).fetchone():
                data = fetch_png(f"{endpoint}/{zoom}/{x}/{y}.png")
                db.execute("INSERT INTO tiles VALUES (?,?,?,?)", (zoom, x, row, data))
                db.commit()
                time.sleep(0.03)
            if index % 100 == 0:
                print(f"{index}/{len(coords)}", flush=True)
        db.execute("UPDATE metadata SET value='true' WHERE name='hyzmat_complete'")
        db.commit()
    print(f"Completed {len(coords)} tiles: {args.output}. Keep the renderer for other areas/zooms.")


if __name__ == "__main__":
    main()
