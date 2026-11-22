import os

from channels.routing import ProtocolTypeRouter, URLRouter
from django.conf import settings
from django.core.asgi import get_asgi_application

from django.urls import path

from .core.trusted_proxy import TrustedProxyMiddleware

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "hyzmat.settings")

django_application = get_asgi_application()


def websocket_application():
    from .calls.consumers import CallSignalStream
    from .notifications.consumers import EventStream

    return URLRouter(
        [
            path("ws/v1/events", EventStream.as_asgi()),
            path("ws/v1/calls/<uuid:call_id>/signals", CallSignalStream.as_asgi()),
        ]
    )


application = TrustedProxyMiddleware(
    ProtocolTypeRouter({"http": django_application, "websocket": websocket_application()}),
    settings.HYZMAT_TRUSTED_PROXY_CIDRS,
)
