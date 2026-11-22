import asyncio
from contextlib import suppress
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.conf import settings
from django.db import DatabaseError
from django.http.request import split_domain_port, validate_host
from rest_framework.exceptions import AuthenticationFailed

from hyzmat.accounts.authentication import resolve_mobile_session
from hyzmat.core.errors import DomainError

from .inbox import delivery_position, read_deliveries

POLL_SECONDS = 2
BATCH_SIZE = 50


def _single_header(scope, name: bytes) -> bytes:
    values = [value for key, value in scope.get("headers", []) if key == name]
    return values[0] if len(values) == 1 else b""


def _trusted_scope(scope) -> bool:
    if settings.ENVIRONMENT == "production" and scope.get("scheme") != "wss":
        return False
    try:
        domain, _port = split_domain_port(_single_header(scope, b"host").decode("ascii"))
        if not domain or not validate_host(domain, settings.ALLOWED_HOSTS):
            return False
        origin = _single_header(scope, b"origin").decode("ascii")
        if not origin:
            return not any(key == b"origin" for key, _ in scope.get("headers", []))
        url = urlsplit(origin)
        expected_scheme = "https" if scope.get("scheme") == "wss" else "http"
        return (
            url.scheme == expected_scheme
            and url.netloc.lower() == _single_header(scope, b"host").decode("ascii").lower()
        )
    except ValueError:
        return False


def _cursor(scope) -> UUID | None:
    raw_query = scope.get("query_string", b"")
    if len(raw_query) > 100:
        raise ValueError("Invalid event cursor.")
    fields = parse_qs(raw_query.decode("ascii"), strict_parsing=True, max_num_fields=1)
    if not fields:
        return None
    if fields.keys() != {"after"}:
        raise ValueError("Invalid event cursor.")
    return UUID(fields["after"][0])


def _current_user(authorization: bytes):
    session = resolve_mobile_session(authorization)
    if session is None:
        raise AuthenticationFailed("Invalid mobile session.")
    return session.device.user


@database_sync_to_async
def _connect_position(authorization: bytes, after: UUID | None) -> int:
    return delivery_position(_current_user(authorization), after)


@database_sync_to_async
def _read_page(authorization: bytes, position: int) -> list[tuple[int, dict]]:
    return read_deliveries(_current_user(authorization), position, limit=BATCH_SIZE)


class EventStream(AsyncJsonWebsocketConsumer):
    async def connect(self):
        if not _trusted_scope(self.scope):
            await self.close(code=4403)
            return
        self.authorization = _single_header(self.scope, b"authorization")
        try:
            self.position = await _connect_position(self.authorization, _cursor(self.scope))
        except (ValueError, DomainError):
            await self.close(code=4400)
            return
        except AuthenticationFailed:
            await self.close(code=4401)
            return
        except DatabaseError:
            await self.close(code=1013)
            return

        await self.accept()
        self.pump = asyncio.create_task(self._stream())

    async def _stream(self):
        try:
            while True:
                for position, event in await _read_page(self.authorization, self.position):
                    await self.send_json(event)
                    self.position = position
                await asyncio.sleep(POLL_SECONDS)
        except AuthenticationFailed:
            await self.close(code=4401)
        except DatabaseError:
            await self.close(code=1013)
        except OSError:
            # A disconnected client can race with a pending send.
            return

    async def receive(self, text_data=None, bytes_data=None):
        await self.close(code=4400)

    async def disconnect(self, close_code):
        task = getattr(self, "pump", None)
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
