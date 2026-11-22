#!/usr/bin/env python3
"""Private bounded PNG gateway: optional immutable PNG MBTiles, then local renderer.

Only numeric XYZ tiles, no URL input, redirects or proxy environment. Never logs positions.
"""
import hashlib
import os
import re
import sqlite3
import sys
import threading
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

if not (Path(__file__).parent / "tile_server.py").exists():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "geo"))

from tile_server import MAX_TILE_BYTES, PNG, read_tile, validate_tiles


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def coordinate(path):
    match = re.fullmatch(r"/([0-9]{1,2})/([0-9]{1,7})/([0-9]{1,7})\.png", path)
    if not match:
        return None
    z, x, y = map(int, match.groups())
    return (z, x, y) if 0 <= z <= 18 and 0 <= x < 2**z and 0 <= y < 2**z else None


def renderer_url(value):
    url = urlsplit(value)
    if (url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password
            or url.query or url.fragment or not re.fullmatch(r"/[A-Za-z0-9_/-]+", url.path)):
        raise ValueError("A fixed internal renderer URL is required.")
    return value.rstrip("/")


def validate_png(body):
    # Renderer returns 256 px tiles. Reject upstream HTML, oversize and non-PNG data.
    return (isinstance(body, bytes) and 33 <= len(body) <= MAX_TILE_BYTES
            and body.startswith(PNG) and body[12:16] == b"IHDR"
            and int.from_bytes(body[16:20], "big") == 256
            and int.from_bytes(body[20:24], "big") == 256)


def fetch_png(url):
    request = Request(url, headers={"Accept": "image/png", "Accept-Encoding": "identity"})
    with build_opener(ProxyHandler({}), NoRedirects()).open(request, timeout=12) as reply:
        if reply.headers.get("Content-Encoding", "identity") != "identity":
            raise OSError("Unexpected PNG encoding")
        body = reply.read(MAX_TILE_BYTES + 1)
    if not validate_png(body):
        raise OSError("Invalid renderer response")
    return body


class TileSource:
    def __init__(self, path=None, renderer="", *, budget=64 * 1024 * 1024):
        self.path = Path(path) if path else None
        if self.path:
            validate_tiles(self.path)
        self.renderer = renderer_url(renderer) if renderer else ""
        if not self.path and not self.renderer:
            raise ValueError("Configure PNG MBTiles or a local renderer.")
        self.budget = budget
        self.cache = OrderedDict()
        self.size = 0
        self.lock = threading.Lock()
        self.render_slots = threading.BoundedSemaphore(4)

    def tile(self, xyz):
        with self.lock:
            found = self.cache.get(xyz)
            if found is not None:
                self.cache.move_to_end(xyz)
                return found
        body = read_tile(self.path, *xyz) if self.path else None
        if body is None and self.renderer:
            if not self.render_slots.acquire(blocking=False):
                raise OSError("Renderer busy")
            try:
                z, x, y = xyz
                body = fetch_png(f"{self.renderer}/{z}/{x}/{y}.png")
            finally:
                self.render_slots.release()
        if body is not None:
            with self.lock:
                old = self.cache.pop(xyz, None)
                self.size -= len(old) if old else 0
                if len(body) <= self.budget:
                    self.cache[xyz] = body
                    self.size += len(body)
                while self.size > self.budget and self.cache:
                    _, expired = self.cache.popitem(last=False)
                    self.size -= len(expired)
        return body


class Handler(BaseHTTPRequestHandler):
    server_version = "HyzmatMap"
    sys_version = ""

    def log_message(self, *args):
        pass

    def setup(self):
        self.request.settimeout(15)
        super().setup()

    def do_HEAD(self):
        self.serve(head=True)

    def do_GET(self):
        self.serve(head=False)

    def serve(self, *, head):
        if self.path == "/health/live":
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        xyz = coordinate(self.path)
        if xyz is None:
            self.send_error(404)
            return
        try:
            body = self.server.source.tile(xyz)
        except (OSError, URLError, HTTPError, sqlite3.Error, ValueError):
            self.send_error(503)
            return
        if body is None:
            self.send_error(404)
            return
        etag = '"' + hashlib.sha256(body).hexdigest() + '"'
        unchanged = self.headers.get("If-None-Match") == etag
        self.send_response(304 if unchanged else 200)
        self.send_header("ETag", etag)
        self.send_header("Content-Type", "image/png")
        self.send_header("Cache-Control", "public, max-age=3600")
        self.send_header("X-Content-Type-Options", "nosniff")
        if not unchanged:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not head and not unchanged:
            self.wfile.write(body)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32

    def __init__(self, address, source):
        self.source = source
        self.capacity = threading.BoundedSemaphore(32)
        super().__init__(address, Handler)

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
        pass


if __name__ == "__main__":
    source = TileSource(os.getenv("HYZMAT_MBTILES_PATH") or None, os.getenv("HYZMAT_RENDERER_URL", ""))
    with Server(("0.0.0.0", 8080), source) as server:
        server.serve_forever()
