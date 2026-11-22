import json
import logging
from collections.abc import Callable
from time import perf_counter
from uuid import uuid4

from django.core.exceptions import DisallowedHost
from django.http import HttpRequest, HttpResponse

from .errors import bad_request

logger = logging.getLogger(__name__)
STANDARD_METHODS = frozenset(
    {"CONNECT", "DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "POST", "PUT", "TRACE"}
)


class RequestContextMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        started = perf_counter()
        request.request_id = str(uuid4())
        try:
            request.get_host()
        except DisallowedHost as exc:
            response = bad_request(request, exc)
        else:
            response = self.get_response(request)

        response["X-Request-ID"] = request.request_id
        response.setdefault("Cache-Control", "no-store")
        route = request.resolver_match.route if request.resolver_match else None
        method = request.method if request.method in STANDARD_METHODS else "OTHER"
        logger.log(
            logging.ERROR if response.status_code >= 500 else logging.INFO,
            json.dumps(
                {
                    "event": "http.request",
                    "request_id": request.request_id,
                    "method": method,
                    "route": route,
                    "status": response.status_code,
                    "duration_ms": round((perf_counter() - started) * 1000, 2),
                }
            ),
        )
        return response
