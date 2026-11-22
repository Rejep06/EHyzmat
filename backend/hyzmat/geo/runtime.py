"""Cached routing with explicit failure semantics and short, opaque Redis keys."""
import logging
from datetime import UTC, datetime

from django.conf import settings
from django.core.cache import cache
from django.utils.crypto import salted_hmac
from redis.exceptions import RedisError

from .providers import Coordinate, GeoFailure, NominatimClient, OSRMClient

logger = logging.getLogger(__name__)
CACHE_ERRORS = (RedisError, OSError, ValueError)


def _key(kind, *parts):
    return "geo:" + kind + ":" + salted_hmac(
        "hyzmat.geo.v1", repr(parts), algorithm="sha256"
    ).hexdigest()


def _get(key):
    try:
        return cache.get(key)
    except CACHE_ERRORS:
        return None


def _set(key, data, ttl):
    try:
        cache.set(key, data, ttl)
    except CACHE_ERRORS:
        pass


def route(origin: Coordinate, destination: Coordinate, *, geometry=True) -> dict:
    if settings.HYZMAT_ROUTING_BACKEND != "osrm":
        raise GeoFailure("ROUTING_NOT_CONFIGURED")
    dataset = settings.HYZMAT_ROUTING_DATASET_VERSION
    service = settings.HYZMAT_OSRM_URL
    radius = settings.HYZMAT_ROUTING_SNAP_RADIUS_M
    key = _key("route", service, dataset, radius, origin.osrm(), destination.osrm(), geometry)
    cached = _get(key)
    if cached is not None:
        return {**cached, "cached": True}
    breaker = _key("breaker", service, dataset)
    if _get(breaker):
        raise GeoFailure("ROUTING_UNAVAILABLE", retryable=True)
    try:
        result = OSRMClient(service, timeout=settings.HYZMAT_GEO_TIMEOUT_SECONDS,
                            snap_radius_m=radius).route(origin, destination, geometry=geometry)
    except GeoFailure as error:
        if error.retryable:
            failures = breaker + ":failures"
            try:
                cache.add(failures, 0, timeout=60)
                if cache.incr(failures) >= 3:
                    cache.set(breaker, True, timeout=30)
            except CACHE_ERRORS:
                pass
        # No coordinates, query strings, addresses or provider credentials in logs.
        logger.warning('{"event":"geo.route_failure","code":"%s"}', error.code)
        raise
    try:
        cache.delete(breaker + ":failures")
    except CACHE_ERRORS:
        pass
    result.update({"dataset_version": dataset,
                   "computed_at": datetime.now(UTC).isoformat(), "cached": False})
    _set(key, result, settings.HYZMAT_ROUTING_CACHE_SECONDS)
    return result


def geocoder() -> NominatimClient:
    if not settings.HYZMAT_NOMINATIM_URL:
        raise GeoFailure("GEOCODING_NOT_CONFIGURED")
    return NominatimClient(settings.HYZMAT_NOMINATIM_URL,
                           timeout=settings.HYZMAT_GEO_TIMEOUT_SECONDS)


def search(query: str, *, language="ru") -> list[dict]:
    provider = geocoder()
    key = _key("search", provider.url, language, query.strip())
    cached = _get(key)
    if cached is not None:
        return cached
    results = provider.search(query, language=language)
    _set(key, results, 300)
    return results


def reverse(point: Coordinate, *, language="ru") -> dict | None:
    provider = geocoder()
    key = _key("reverse", provider.url, language, point.osrm())
    cached = _get(key)
    if cached is not None:
        return cached["result"]
    result = provider.reverse(point, language=language)
    _set(key, {"result": result}, 300)
    return result
