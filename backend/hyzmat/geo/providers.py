"""Routing/geocoding adapters. Independent of Django, usable in offline contract tests."""
import math
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit

from hyzmat.integrations.http_json import UpstreamError, request_json, service_url

# Coarse abuse/coordinate-order guard ONLY; not a legal or operational country boundary.
TM_BBOX = (52.0, 35.0, 67.0, 43.0)
PUBLIC_DEMOS = {"router.project-osrm.org", "routing.openstreetmap.de", "nominatim.openstreetmap.org"}


class GeoFailure(Exception):
    def __init__(self, code: str, *, retryable: bool = False):
        self.code = code
        self.retryable = retryable
        super().__init__(code)


def number(value, *, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Expected a finite number.")
    if not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError("Number out of range.")
    return float(value)


@dataclass(frozen=True)
class Coordinate:
    latitude: float
    longitude: float

    def __post_init__(self):
        number(self.latitude, minimum=-90, maximum=90)
        number(self.longitude, minimum=-180, maximum=180)

    def in_tm_bbox(self) -> bool:
        west, south, east, north = TM_BBOX
        return west <= self.longitude <= east and south <= self.latitude <= north

    def geojson(self) -> list[float]:
        return [self.longitude, self.latitude]

    def osrm(self) -> str:
        # OSRM and GeoJSON both use longitude BEFORE latitude.
        return f"{self.longitude:.6f},{self.latitude:.6f}"


def distance_straight_m(origin: Coordinate, destination: Coordinate) -> int:
    a, b = math.radians(origin.latitude), math.radians(destination.latitude)
    dlat = b - a
    dlon = math.radians(destination.longitude - origin.longitude)
    h = math.sin(dlat / 2) ** 2 + math.cos(a) * math.cos(b) * math.sin(dlon / 2) ** 2
    return round(6_371_008.8 * 2 * math.asin(math.sqrt(min(1, max(0, h)))))


def private_service_url(value: str) -> str:
    url = service_url(value)
    if (urlsplit(url).hostname or "").lower().rstrip(".") in PUBLIC_DEMOS:
        raise ValueError("Use a self-hosted or contracted service, not a public demo.")
    return url


class OSRMClient:
    def __init__(self, url: str, *, timeout: float = 3, snap_radius_m: int = 150):
        self.url = private_service_url(url)
        self.timeout = number(timeout, minimum=0.1, maximum=15)
        self.radius = int(number(snap_radius_m, minimum=1, maximum=1000))

    def route(self, origin: Coordinate, destination: Coordinate, *, geometry: bool = True) -> dict:
        if not origin.in_tm_bbox() or not destination.in_tm_bbox():
            raise GeoFailure("OUTSIDE_ROUTING_COVERAGE")
        query = urlencode({
            "alternatives": "false", "steps": "false", "geometries": "geojson",
            "overview": "full" if geometry else "false", "generate_hints": "false",
            "radiuses": f"{self.radius};{self.radius}",
        })
        url = f"{self.url}/route/v1/driving/{origin.osrm()};{destination.osrm()}?{query}"
        try:
            data = request_json(url, timeout=self.timeout, accept_error_statuses=(400,))
        except UpstreamError:
            raise GeoFailure("ROUTING_UNAVAILABLE", retryable=True) from None
        if not isinstance(data, dict):
            raise GeoFailure("ROUTING_BAD_RESPONSE", retryable=True)
        if data.get("code") in {"NoRoute", "NoSegment"}:
            raise GeoFailure("ROUTE_NOT_FOUND")
        if data.get("code") != "Ok":
            raise GeoFailure("ROUTING_BAD_RESPONSE", retryable=True)
        try:
            route = data["routes"][0]
            meters = number(route["distance"], minimum=0, maximum=5_000_000)
            seconds = number(route["duration"], minimum=0, maximum=604_800)
            waypoints = data["waypoints"]
            if not isinstance(waypoints, list) or len(waypoints) != 2:
                raise ValueError
            snapped = []
            for waypoint in waypoints:
                offset = number(waypoint["distance"], minimum=0, maximum=100_000)
                lon, lat = waypoint["location"]
                location = Coordinate(lat, lon)
                if offset > self.radius or not location.in_tm_bbox():
                    raise GeoFailure("ROUTE_NOT_FOUND")
                snapped.append({"latitude": lat, "longitude": lon, "offset_m": round(offset, 1)})
            line = None
            if geometry:
                line = route["geometry"]
                if not isinstance(line, dict) or line.get("type") != "LineString":
                    raise ValueError
                coordinates = line["coordinates"]
                if not isinstance(coordinates, list) or not 2 <= len(coordinates) <= 100_000:
                    raise ValueError
                for pair in coordinates:
                    if not isinstance(pair, list) or len(pair) != 2:
                        raise ValueError
                    if not Coordinate(pair[1], pair[0]).in_tm_bbox():
                        raise GeoFailure("OUTSIDE_ROUTING_COVERAGE")
                line = {"type": "LineString", "coordinates": coordinates}
            return {
                "provider": "osrm", "profile": "driving", "distance_m": round(meters),
                "duration_seconds": math.ceil(seconds), "geometry": line,
                "waypoints": snapped, "straight_line_m": distance_straight_m(origin, destination),
                "traffic_aware": False, "duration_kind": "static_estimate",
                "attribution": "© OpenStreetMap contributors",
            }
        except (KeyError, IndexError, TypeError, ValueError, OverflowError):
            raise GeoFailure("ROUTING_BAD_RESPONSE", retryable=True) from None


class NominatimClient:
    def __init__(self, url: str, *, timeout: float = 3):
        self.url = private_service_url(url)
        self.timeout = timeout

    def _get(self, path: str, parameters: dict):
        try:
            return request_json(f"{self.url}/{path}?{urlencode(parameters)}", timeout=self.timeout,
                                max_bytes=256_000)
        except UpstreamError:
            raise GeoFailure("GEOCODING_UNAVAILABLE", retryable=True) from None

    @staticmethod
    def _place(item: dict) -> dict | None:
        try:
            if not isinstance(item, dict) or item.get("address", {}).get("country_code") != "tm":
                return None
            point = Coordinate(float(item["lat"]), float(item["lon"]))
            label = item["display_name"]
            if not point.in_tm_bbox() or not isinstance(label, str) or not 1 <= len(label) <= 1000:
                return None
            return {"label": label, "latitude": point.latitude, "longitude": point.longitude,
                    "source": "nominatim", "attribution": "© OpenStreetMap contributors"}
        except (KeyError, AttributeError, TypeError, ValueError, OverflowError):
            return None

    def search(self, query: str, *, language: str = "ru") -> list[dict]:
        if not isinstance(query, str) or not 2 <= len(query.strip()) <= 200:
            raise GeoFailure("BAD_REQUEST")
        data = self._get("search", {"q": query.strip(), "format": "jsonv2", "countrycodes": "tm",
                                    "addressdetails": 1, "limit": 8,
                                    "accept-language": "tk,ru" if language == "tk" else "ru,tk"})
        if not isinstance(data, list):
            raise GeoFailure("GEOCODING_BAD_RESPONSE", retryable=True)
        return [place for item in data[:8] if (place := self._place(item)) is not None]

    def reverse(self, point: Coordinate, *, language: str = "ru") -> dict | None:
        if not point.in_tm_bbox():
            raise GeoFailure("OUTSIDE_ROUTING_COVERAGE")
        data = self._get("reverse", {"lat": point.latitude, "lon": point.longitude,
                                     "format": "jsonv2", "addressdetails": 1,
                                     "accept-language": "tk,ru" if language == "tk" else "ru,tk"})
        if not isinstance(data, dict):
            raise GeoFailure("GEOCODING_BAD_RESPONSE", retryable=True)
        return self._place(data)
