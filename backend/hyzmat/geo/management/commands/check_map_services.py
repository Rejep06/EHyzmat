"""Probe configured services using operator-selected, non-private test coordinates."""
import json
import math
import struct
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

from django.core.management import BaseCommand, CommandError

from hyzmat.geo import runtime
from hyzmat.geo.providers import Coordinate, GeoFailure


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Command(BaseCommand):
    help = "Probe routing, text search and a PNG tile; not independent road acceptance."

    def add_arguments(self, parser):
        parser.add_argument("--origin", type=float, nargs=2, required=True, metavar=("LAT", "LON"))
        parser.add_argument("--destination", type=float, nargs=2, required=True, metavar=("LAT", "LON"))
        parser.add_argument("--query", required=True, help="Public address or landmark to search")
        parser.add_argument("--language", choices=("ru", "tk"), default="ru")
        parser.add_argument("--skip-tiles", action="store_true", help="Host-only check without Docker tiles")

    def handle(self, *args, **options):
        try:
            origin = Coordinate(*options["origin"])
            destination = Coordinate(*options["destination"])
            if not origin.in_tm_bbox() or not destination.in_tm_bbox():
                raise ValueError("Coordinates must be within the configured map extent.")
            query = options["query"].strip()
            if not 2 <= len(query) <= 200:
                raise ValueError("Use a query of 2 to 200 characters.")
            route = runtime.route(origin, destination)
            places = runtime.search(query, language=options["language"])
            result = {
                "dataset_version": route["dataset_version"],
                "distance_m": route["distance_m"],
                "duration_seconds": route["duration_seconds"],
                "traffic_aware": route["traffic_aware"],
                "route_geometry_points": len(route["geometry"]["coordinates"]),
                "snap_offsets_m": [item["offset_m"] for item in route["waypoints"]],
                "address_matches": len(places),
                "png_tile": "NOT_RUN",
            }
            if not options["skip_tiles"]:
                zoom = 14
                size = 2 ** zoom
                x = int((origin.longitude + 180) / 360 * size)
                radians = math.radians(origin.latitude)
                y = int((1 - math.asinh(math.tan(radians)) / math.pi) / 2 * size)
                # This is intentionally NOT a URL supplied by a public user or geocoder.
                with build_opener(ProxyHandler({}), NoRedirect()).open(
                    f"http://tiles:8080/{zoom}/{x}/{y}.png", timeout=20,
                ) as reply:
                    image = reply.read(2_000_001)
                if (len(image) > 2_000_000 or len(image) < 33
                        or image[:8] != b"\x89PNG\r\n\x1a\n"
                        or image[12:16] != b"IHDR"
                        or struct.unpack(">II", image[16:24]) != (256, 256)):
                    raise ValueError("Tile must be a bounded 256x256 PNG.")
                result["png_tile"] = "PASS"
            self.stdout.write(json.dumps(result, ensure_ascii=False, indent=2))
            if not places:
                raise CommandError("No address match. Check data coverage and the query; do not fake a result.")
            self.stdout.write("Service probes passed. Review route, labels and access on the actual map.")
        except GeoFailure as error:
            raise CommandError(f"Geographic service failed: {error.code}") from None
        except (ValueError, URLError, OSError, KeyError, TypeError) as error:
            raise CommandError(f"Map probe failed: {type(error).__name__}") from None
