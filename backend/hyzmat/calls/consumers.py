import asyncio
import json
from contextlib import suppress
from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.db import DatabaseError
from rest_framework.exceptions import AuthenticationFailed, NotFound

from hyzmat.accounts.authentication import resolve_mobile_session
from hyzmat.core.errors import DomainError
from hyzmat.notifications.consumers import _single_header, _trusted_scope

from .signals import MAX_FRAME_BYTES, MAX_SIGNALS_PER_SIDE, read_signals, write_signal

POLL_SECONDS = 1
MAX_SOCKET_WRITES = 2 * MAX_SIGNALS_PER_SIDE


def _after(scope):
    query = scope.get("query_string", b"")
    if len(query) > 20:
        raise ValueError
    fields = parse_qs(
        query.decode("ascii"), keep_blank_values=True, strict_parsing=True, max_num_fields=1
    )
    if not fields:
        return 0
    if fields.keys() != {"after"}:
        raise ValueError
    value = fields["after"][0]
    if not value.isascii() or not value.isdigit() or int(value) > 2 * MAX_SIGNALS_PER_SIDE:
        raise ValueError
    return int(value)


def _identity(authorization):
    session = resolve_mobile_session(authorization)
    if session is None:
        raise AuthenticationFailed("Invalid mobile session.")
    return session.device.user, session.device_id


@database_sync_to_async
def _read(authorization, call_id, after):
    return read_signals(*_identity(authorization), call_id, after)


@database_sync_to_async
def _write(authorization, call_id, frame):
    return write_signal(*_identity(authorization), call_id, frame)


class CallSignalStream(AsyncJsonWebsocketConsumer):
    async def connect(self):
        if not _trusted_scope(self.scope):
            await self.close(code=4403)
            return
        self.authorization = _single_header(self.scope, b"authorization")
        self.call_id = self.scope["url_route"]["kwargs"]["call_id"]
        self.writes = 0
        try:
            self.after = _after(self.scope)
            pending = await _read(self.authorization, self.call_id, self.after)
        except ValueError:
            await self.close(code=4400)
            return
        except AuthenticationFailed:
            await self.close(code=4401)
            return
        except NotFound:
            await self.close(code=4403)
            return
        except DatabaseError:
            await self.close(code=1013)
            return
        await self.accept()
        self.pump = asyncio.create_task(self._stream(pending))

    async def _stream(self, pending):
        try:
            while True:
                for signal in pending:
                    await self.send_json(
                        {
                            "type": signal.kind,
                            "sequence": signal.sequence,
                            "client_signal_id": str(signal.client_signal_id),
                            "payload": signal.payload,
                        }
                    )
                    self.after = signal.sequence
                await asyncio.sleep(POLL_SECONDS)
                pending = await _read(self.authorization, self.call_id, self.after)
        except AuthenticationFailed:
            await self.close(code=4401)
        except NotFound:
            await self.close(code=4403)
        except DatabaseError:
            await self.close(code=1013)
        except OSError:
            return

    async def receive(self, text_data=None, bytes_data=None):
        if text_data is None or len(text_data.encode("utf-8")) > MAX_FRAME_BYTES:
            await self.close(code=4400)
            return
        self.writes += 1
        if self.writes > MAX_SOCKET_WRITES:
            await self.close(code=4429)
            return
        try:
            frame = json.loads(text_data)
            signal = await _write(self.authorization, self.call_id, frame)
        except (ValueError, RecursionError):
            await self.close(code=4400)
        except AuthenticationFailed:
            await self.close(code=4401)
        except NotFound:
            await self.close(code=4403)
        except DatabaseError:
            await self.close(code=1013)
        except DomainError as error:
            await self.send_json({"type": "error", "code": error.error_code})
        else:
            await self.send_json(
                {
                    "type": "ack",
                    "sequence": signal.sequence,
                    "client_signal_id": str(signal.client_signal_id),
                }
            )

    async def disconnect(self, close_code):
        task = getattr(self, "pump", None)
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
