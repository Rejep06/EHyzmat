"""Validated, explicit production integration configuration; no demo fallbacks."""
import ipaddress
import os
import re
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from .geo.providers import private_service_url
from .integrations.http_json import service_url


def configure(config: dict) -> None:
    integer = config["positive_integer"]
    production = config["PRODUCTION"]
    config["HYZMAT_TAXI_REQUIRE_QUOTE"] = production or os.getenv("HYZMAT_TAXI_REQUIRE_QUOTE", "false").lower() == "true"
    config["HYZMAT_PRIVATE_FILES_BACKEND"] = os.getenv("HYZMAT_PRIVATE_FILES_BACKEND", "disabled")
    config["HYZMAT_PRIVATE_IMAGES_BACKEND"] = os.getenv("HYZMAT_PRIVATE_IMAGES_BACKEND", "disabled")
    if config["HYZMAT_PRIVATE_FILES_BACKEND"] not in {"disabled", "private_volume"}:
        raise ImproperlyConfigured("Unknown private file backend.")
    if config["HYZMAT_PRIVATE_IMAGES_BACKEND"] not in {"disabled", "postgres"}:
        raise ImproperlyConfigured("Unknown private image backend.")
    root = os.getenv("HYZMAT_PRIVATE_VOLUME_ROOT", "")
    config["HYZMAT_PRIVATE_VOLUME_ROOT"] = Path(root) if root else None
    if config["HYZMAT_PRIVATE_FILES_BACKEND"] == "private_volume" and (not root or not Path(root).is_absolute()):
        raise ImproperlyConfigured("Private volume requires an absolute mounted directory.")
    host = os.getenv("HYZMAT_PRIVATE_FILES_CLAMD_HOST", "")
    if host and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}", host):
        raise ImproperlyConfigured("Invalid private scanner hostname.")
    config["HYZMAT_PRIVATE_FILES_CLAMD_HOST"] = host
    config["HYZMAT_PRIVATE_FILES_CLAMD_PORT"] = integer("HYZMAT_PRIVATE_FILES_CLAMD_PORT", 3310)
    if config["HYZMAT_PRIVATE_FILES_CLAMD_PORT"] > 65535:
        raise ImproperlyConfigured("Invalid scanner port.")
    if host and (config["HYZMAT_PRIVATE_FILES_CLAMD_SOCKET"] or config["HYZMAT_PRIVATE_FILES_CLAMD_LOOPBACK_PORT"]):
        raise ImproperlyConfigured("Configure one private scanner transport.")
    if production and (config["HYZMAT_PRIVATE_FILES_BACKEND"] != "disabled" or config["HYZMAT_PRIVATE_IMAGES_BACKEND"] != "disabled"):
        if not (host or config["HYZMAT_PRIVATE_FILES_CLAMD_SOCKET"] or config["HYZMAT_PRIVATE_FILES_CLAMD_LOOPBACK_PORT"]):
            raise ImproperlyConfigured("Production private files require a configured antivirus scanner.")
    config["HYZMAT_ROUTING_BACKEND"] = os.getenv("HYZMAT_ROUTING_BACKEND", "disabled")
    if config["HYZMAT_ROUTING_BACKEND"] not in {"disabled", "osrm"}:
        raise ImproperlyConfigured("HYZMAT_ROUTING_BACKEND must be disabled or osrm.")
    for name in ("HYZMAT_OSRM_URL", "HYZMAT_NOMINATIM_URL"):
        value = os.getenv(name, "")
        try:
            config[name] = private_service_url(value) if value else ""
        except ValueError as error:
            raise ImproperlyConfigured(f"{name}: {error}") from None
    dataset = os.getenv("HYZMAT_ROUTING_DATASET_VERSION", "")
    if dataset and not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", dataset):
        raise ImproperlyConfigured("HYZMAT_ROUTING_DATASET_VERSION must be a short release ID.")
    config["HYZMAT_ROUTING_DATASET_VERSION"] = dataset
    if config["HYZMAT_ROUTING_BACKEND"] == "osrm" and (
        not config["HYZMAT_OSRM_URL"] or not dataset
    ):
        raise ImproperlyConfigured("OSRM requires its private URL and a dataset release ID.")
    for name, default, maximum in (
        ("HYZMAT_GEO_TIMEOUT_SECONDS", 3, 10),
        ("HYZMAT_ROUTING_SNAP_RADIUS_M", 150, 1000),
        ("HYZMAT_ROUTING_CACHE_SECONDS", 120, 600),
        ("HYZMAT_GEO_REQUESTS_PER_MINUTE", 60, 600),
    ):
        config[name] = integer(name, default)
        if config[name] > maximum:
            raise ImproperlyConfigured(f"{name} exceeds its safety limit of {maximum}.")
    tiles = os.getenv("HYZMAT_MAP_TILE_URL_TEMPLATE", "")
    # A deliberately fixed same-origin namespace. No public tile server by default.
    if tiles and tiles != "/maps/tiles/{z}/{x}/{y}.png":
        raise ImproperlyConfigured("Serve tiles at /maps/tiles/{z}/{x}/{y}.png on the same origin.")
    config["HYZMAT_MAP_TILE_URL_TEMPLATE"] = tiles
    config["HYZMAT_SMS_HTTP_URL"] = os.getenv("HYZMAT_SMS_HTTP_URL", "")
    config["HYZMAT_SMS_HTTP_TOKEN"] = os.getenv("HYZMAT_SMS_HTTP_TOKEN", "")
    if config["HYZMAT_SMS_BACKEND"] == "http":
        try:
            config["HYZMAT_SMS_HTTP_URL"] = service_url(
                config["HYZMAT_SMS_HTTP_URL"], https_only=production, allow_path=True
            )
        except ValueError:
            raise ImproperlyConfigured("HTTP SMS requires a valid gateway URL (HTTPS in production).") from None
        token = config["HYZMAT_SMS_HTTP_TOKEN"]
        if len(token) < 32 or any(char.isspace() or ord(char) < 33 for char in token):
            raise ImproperlyConfigured("HTTP SMS requires a separate gateway bearer token.")
        if token == config["SECRET_KEY"]:
            raise ImproperlyConfigured("Do not reuse SECRET_KEY as an SMS token.")
    config["HYZMAT_PAYMENT_HTTP_APPROVED"] = os.getenv("HYZMAT_PAYMENT_HTTP_APPROVED", "false").lower() == "true"
    for key in ("HYZMAT_PAYMENT_HTTP_URL", "HYZMAT_PAYMENT_HTTP_TOKEN", "HYZMAT_PAYMENT_HTTP_WEBHOOK_SECRET",
                "HYZMAT_PAYMENT_HTTP_PAYEE", "HYZMAT_PAYMENT_RETURN_URL"):
        config[key] = os.getenv(key, "")
    config["HYZMAT_PAYMENT_CHECKOUT_HOSTS"] = tuple(
        item.strip() for item in os.getenv("HYZMAT_PAYMENT_CHECKOUT_HOSTS", "").split(",") if item.strip()
    )
    if config["HYZMAT_PAYMENT_BACKEND"] == "http":
        for key in ("HYZMAT_PAYMENT_HTTP_URL", "HYZMAT_PAYMENT_RETURN_URL"):
            try:
                config[key] = service_url(config[key], https_only=True, allow_path=True)
            except ValueError:
                raise ImproperlyConfigured("Payments require operator-configured HTTPS URLs.") from None
        keys = (config["HYZMAT_PAYMENT_HTTP_TOKEN"], config["HYZMAT_PAYMENT_HTTP_WEBHOOK_SECRET"])
        if any(len(key) < 32 or len(set(key)) < 8 or any(c.isspace() for c in key) for key in keys):
            raise ImproperlyConfigured("Payments require separate strong gateway and webhook secrets.")
        if keys[0] == keys[1] or config["SECRET_KEY"] in keys or config["ADMIN_MFA_KEY"] in keys:
            raise ImproperlyConfigured("Never reuse application/MFA secrets for payments.")
        if not 1 <= len(config["HYZMAT_PAYMENT_HTTP_PAYEE"]) <= 128:
            raise ImproperlyConfigured("Configure the exact merchant/payee identifier.")
        hosts = config["HYZMAT_PAYMENT_CHECKOUT_HOSTS"]
        if not hosts or any(not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,251}[a-z0-9]", host) for host in hosts):
            raise ImproperlyConfigured("Configure exact lowercase checkout hostnames, without wildcards.")
    proxies = []
    for cidr in os.getenv("HYZMAT_TRUSTED_PROXY_CIDRS", "").split(","):
        if not cidr.strip():
            continue
        try:
            network = ipaddress.ip_network(cidr.strip(), strict=True)
        except ValueError:
            raise ImproperlyConfigured("Invalid HYZMAT_TRUSTED_PROXY_CIDRS entry.") from None
        if network.prefixlen == 0:
            raise ImproperlyConfigured("Trust individual ingress addresses, never all IPs.")
        proxies.append(str(network))
    config["HYZMAT_TRUSTED_PROXY_CIDRS"] = tuple(proxies)
    # ASGI middleware sanitizes these only for explicit trusted peers. Do NOT set
    # SECURE_PROXY_SSL_HEADER globally or enable uvicorn --proxy-headers as well.
    config["DATA_UPLOAD_MAX_MEMORY_SIZE"] = 10 * 1024 * 1024
