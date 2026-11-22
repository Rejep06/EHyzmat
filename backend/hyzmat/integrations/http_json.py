"""Bounded JSON transport for operator-configured services, never user-supplied URLs."""
import json
import socket
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class UpstreamError(Exception):
    """Deliberately excludes credentials, request bodies and URLs from its message."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise UpstreamError("Upstream redirects are not allowed.")


def service_url(value: str, *, https_only: bool = False, allow_path: bool = False) -> str:
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise ValueError("Invalid service URL.") from None
    if (
        not value
        or any(char.isspace() or ord(char) < 32 for char in value)
        or "\\" in value
        or parsed.scheme not in ({"https"} if https_only else {"http", "https"})
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or (not allow_path and parsed.path not in {"", "/"})
        or (port is not None and not 1 <= port <= 65535)
    ):
        raise ValueError("Expected an HTTP(S) service URL without credentials or query.")
    return value.rstrip("/")


def _invalid_number(value):
    raise ValueError("Non-finite JSON number.")


def request_json(
    url: str,
    *,
    timeout: float = 3,
    max_bytes: int = 2_000_000,
    body: dict | None = None,
    headers: dict | None = None,
    accept_error_statuses: tuple[int, ...] = (),
):
    """No redirects, environment proxies, retries, or logging of private request data.

    The timeout is a socket timeout, not a wall-clock deadline. The private upstream
    and the ingress have additional deadlines. max_bytes bounds decompressed JSON;
    compression is deliberately not requested or accepted.
    """
    request = Request(
        url,
        data=json.dumps(body, allow_nan=False).encode() if body is not None else None,
        headers={
            "Accept": "application/json",
            "Accept-Encoding": "identity",
            "User-Agent": "Hyzmat-Backend/Stage10 geo-and-gateway-client",
            **({"Content-Type": "application/json"} if body is not None else {}),
            **(headers or {}),
        },
    )
    opener = build_opener(ProxyHandler({}), NoRedirect())
    try:
        try:
            response = opener.open(request, timeout=timeout)
        except HTTPError as error:
            if error.code not in accept_error_statuses:
                error.close()
                raise UpstreamError("Upstream HTTP failure.") from None
            response = error
        with response:
            if response.headers.get("Content-Encoding", "identity") not in {"", "identity"}:
                raise UpstreamError("Unexpected upstream encoding.")
            if response.headers.get_content_type() != "application/json":
                raise UpstreamError("Unexpected upstream content type.")
            raw = response.read(max_bytes + 1)
            if len(raw) > max_bytes:
                raise UpstreamError("Upstream response is too large.")
            return json.loads(raw, parse_constant=_invalid_number)
    except UpstreamError:
        raise
    except (URLError, OSError, socket.timeout, ValueError, UnicodeError, RecursionError):
        raise UpstreamError("Upstream request failed.") from None
