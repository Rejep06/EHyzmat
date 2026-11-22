#!/usr/bin/env python3
"""Private, read-only PNG MBTiles -> XYZ server. Put behind the supplied ingress.

Accepts only operator-supplied raster MBTiles in TMS storage; not vector PBF tiles.
No external requests, dynamic rendering, directory browsing, or request logs.
"""
import hashlib
import os
import re
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PNG = b"\x89PNG\r\n\x1a\n"
MAX_TILE_BYTES = 2_000_000


def read_tile(path: Path, z: int, x: int, y: int) -> bytes | None:
    if not 0 <= z <= 19 or not 0 <= x < 2**z or not 0 <= y < 2**z:
        return None
    # immutable is safe because a release is never replaced in place. Restart to promote.
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True) as db:
        row = db.execute(
            "SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=? "
            "AND length(tile_data)<=? LIMIT 1",
            (z, x, 2**z - 1 - y, MAX_TILE_BYTES),
        ).fetchone()
    if not row or not isinstance(row[0], bytes) or not row[0].startswith(PNG):
        return None
    return row[0]


def validate_tiles(path: Path) -> None:
    if not path.is_file():
        raise ValueError("A read-only raster MBTiles file is required.")
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True) as db:
        metadata = dict(db.execute("SELECT name, value FROM metadata"))
        if metadata.get("format") != "png" or metadata.get("scheme", "tms") != "tms":
            raise ValueError("Expected PNG raster MBTiles using TMS tile rows.")
        db.execute("SELECT zoom_level, tile_column, tile_row, tile_data FROM tiles LIMIT 1")


class TileHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "HyzmatTiles"
    sys_version = ""

    def setup(self):
        self.request.settimeout(5)
        super().setup()

    def log_message(self, format, *args):
        return

    def do_HEAD(self):
        self.serve(head=True)

    def do_GET(self):
        self.serve(head=False)

    def serve(self, *, head: bool):
        match = re.fullmatch(r"/([0-9]{1,2})/([0-9]{1,7})/([0-9]{1,7})\.png", self.path)
        if not match:
            self.send_error(404)
            return
        try:
            tile = read_tile(self.server.tiles_path, *(int(value) for value in match.groups()))
        except sqlite3.Error:
            self.send_error(503)
            return
        if tile is None:
            self.send_error(404)
            return
        etag = '"' + hashlib.sha256(tile).hexdigest() + '"'
        not_modified = self.headers.get("If-None-Match") == etag
        self.send_response(304 if not_modified else 200)
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", "public, max-age=3600")
        self.send_header("Content-Type", "image/png")
        self.send_header("X-Content-Type-Options", "nosniff")
        if not not_modified:
            self.send_header("Content-Length", str(len(tile)))
        self.end_headers()
        if not head and not not_modified:
            self.wfile.write(tile)


class TileServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, address, tiles_path: Path):
        validate_tiles(tiles_path)
        self.tiles_path = tiles_path
        self.capacity = threading.BoundedSemaphore(32)
        super().__init__(address, TileHandler)

    def process_request(self, request, client_address):
        if not self.capacity.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.capacity.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.capacity.release()

    def handle_error(self, request, client_address):
        # The ingress reports availability; never print tile paths or client positions.
        return


if __name__ == "__main__":
    with TileServer(("0.0.0.0", 8080), Path(os.environ["HYZMAT_MBTILES_PATH"])) as server:
        server.serve_forever()
