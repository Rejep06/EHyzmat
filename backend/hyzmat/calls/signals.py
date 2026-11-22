import re
from datetime import timedelta
from ipaddress import ip_address
from uuid import UUID

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.core.errors import DomainError

from . import providers, services
from .models import CallSignal, CallStatus, SignalKind

MAX_FRAME_BYTES = 16 * 1024
SIGNAL_TTL = timedelta(minutes=2)
MAX_SIGNALS_PER_SIDE = 48
MASKED_CONNECTIONS = {"c=IN IP4 0.0.0.0", "c=IN IP6 ::"}
MASKED_ORIGIN = re.compile(r"o=\S+ [0-9]+ [0-9]+ IN (?:IP4 (?:0\.0\.0\.0|127\.0\.0\.1)|IP6 ::1?)")
ICE_FRAGMENT = re.compile(r"[A-Za-z0-9+/]{1,256}")


def _invalid_signal():
    return DomainError("BAD_REQUEST", "Некорректные данные WebRTC.")


def _sdp_payload(payload, kind):
    if set(payload) != {"sdp"} or not isinstance(payload["sdp"], str):
        raise _invalid_signal()
    sdp = payload["sdp"]
    if not sdp or len(sdp) > MAX_FRAME_BYTES or not sdp.isascii():
        raise _invalid_signal()
    lines = sdp.splitlines()
    media = [line for line in lines if line.startswith("m=")]
    connections = [line for line in lines if line.startswith("c=")]
    origins = [line for line in lines if line.startswith("o=")]
    setup = (
        {"a=setup:actpass"} if kind == SignalKind.OFFER else {"a=setup:active", "a=setup:passive"}
    )
    if (
        not lines
        or lines[0] != "v=0"
        or len(lines) > 200
        or any(not re.fullmatch(r"[a-z]=[ -~]{0,1000}", line) for line in lines)
        or len(media) != 1
        or not re.fullmatch(r"m=audio 9 UDP/TLS/RTP/SAVPF(?: [0-9]{1,3})+", media[0])
        or not connections
        or any(line not in MASKED_CONNECTIONS for line in connections)
        or len(origins) != 1
        or not MASKED_ORIGIN.fullmatch(origins[0])
        or "a=rtcp-mux" not in lines
        or not setup.intersection(lines)
        or not any(
            re.fullmatch(r"a=fingerprint:sha-256 (?:[A-Fa-f0-9]{2}:){31}[A-Fa-f0-9]{2}", line)
            for line in lines
        )
        or not any(re.fullmatch(r"a=ice-ufrag:[A-Za-z0-9+/]{4,256}", line) for line in lines)
        or not any(re.fullmatch(r"a=ice-pwd:[A-Za-z0-9+/]{22,256}", line) for line in lines)
    ):
        raise _invalid_signal()
    for line in lines:
        if line.lower().startswith(
            ("a=candidate:", "a=remote-candidates:", "a=end-of-candidates", "a=ice-lite")
        ):
            raise _invalid_signal()
        if line.startswith("a=rtcp:") and line not in {
            "a=rtcp:9",
            "a=rtcp:9 IN IP4 0.0.0.0",
            "a=rtcp:9 IN IP6 ::",
        }:
            raise _invalid_signal()
    return {"sdp": "\r\n".join(lines) + "\r\n"}


def _number(value, lower, upper):
    return value.isascii() and value.isdigit() and len(value) <= 10 and lower <= int(value) <= upper


def _candidate_payload(payload):
    if not {"candidate", "sdpMid", "sdpMLineIndex"} <= set(payload) or set(payload) - {
        "candidate",
        "sdpMid",
        "sdpMLineIndex",
        "usernameFragment",
    }:
        raise _invalid_signal()
    candidate, mid, index = payload["candidate"], payload["sdpMid"], payload["sdpMLineIndex"]
    fragment = payload.get("usernameFragment")
    if (
        not isinstance(candidate, str)
        or len(candidate) > 512
        or not candidate.isascii()
        or not isinstance(mid, str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,16}", mid)
        or type(index) is not int
        or index != 0
        or (
            fragment is not None
            and (not isinstance(fragment, str) or not ICE_FRAGMENT.fullmatch(fragment))
        )
    ):
        raise _invalid_signal()
    fields = candidate.split(" ")
    if len(fields) < 8 or len(fields) % 2 != 0 or "" in fields:
        raise _invalid_signal()
    foundation, component, protocol, priority, address, port, typ, candidate_type = fields[:8]
    protocol = protocol.lower()
    if (
        not re.fullmatch(r"candidate:[A-Za-z0-9+/]{1,32}", foundation)
        or component != "1"
        or protocol not in {"udp", "tcp"}
        or not _number(priority, 1, 2**32 - 1)
        or not _number(port, 1, 65535)
        or (typ, candidate_type) != ("typ", "relay")
        or "%" in address
    ):
        raise _invalid_signal()
    try:
        ip = ip_address(address)
    except ValueError:
        raise _invalid_signal() from None
    if not providers.current_provider().allows_candidate(ip):
        raise _invalid_signal()
    extension_fields = fields[8:]
    extensions = dict(zip(extension_fields[::2], extension_fields[1::2], strict=True))
    if protocol == "tcp" and extensions.get("tcptype") not in {"active", "passive", "so"}:
        raise _invalid_signal()
    safe = [foundation, component, protocol, priority, str(ip), port, "typ", "relay"]
    if protocol == "tcp":
        safe.extend(("tcptype", extensions["tcptype"]))
    # Some browsers include the reflexive base address even for relay candidates.
    return {
        "candidate": " ".join(safe),
        "sdpMid": mid,
        "sdpMLineIndex": index,
        "usernameFragment": fragment,
    }


def validate_signal(frame):
    if not isinstance(frame, dict) or set(frame) != {"client_signal_id", "type", "payload"}:
        raise _invalid_signal()
    try:
        signal_id = UUID(frame["client_signal_id"])
    except (TypeError, ValueError, AttributeError):
        raise _invalid_signal() from None
    kind, payload = frame["type"], frame["payload"]
    if kind not in SignalKind.values or not isinstance(payload, dict):
        raise _invalid_signal()
    payload = (
        _candidate_payload(payload) if kind == SignalKind.CANDIDATE else _sdp_payload(payload, kind)
    )
    return signal_id, kind, payload


@transaction.atomic
def write_signal(user, device_id, call_id, frame):
    signal_id, kind, payload = validate_signal(frame)
    call = services._lock_call(call_id, user=user)
    if not services.signaling_allowed(call, user, device_id):
        raise NotFound()
    own = call.signals.filter(sender=user)
    existing = own.filter(client_signal_id=signal_id).first()
    if existing:
        if existing.kind != kind or existing.payload != payload:
            raise services._key_conflict()
        return existing
    if call.status != CallStatus.ACCEPTED:
        raise services._conflict()
    if own.count() >= MAX_SIGNALS_PER_SIDE:
        raise DomainError("RATE_LIMITED", "Превышен лимит сигналов звонка.", status_code=429)
    is_caller = user.pk == call.caller_id
    if kind == SignalKind.CANDIDATE:
        expected = SignalKind.OFFER if is_caller else SignalKind.ANSWER
        if not own.filter(kind=expected).exists():
            raise services._conflict()
    elif (
        is_caller != (kind == SignalKind.OFFER)
        or own.filter(kind=kind).exists()
        or (kind == SignalKind.ANSWER and not call.signals.filter(kind=SignalKind.OFFER).exists())
    ):
        raise services._conflict()
    return CallSignal.objects.create(
        call=call,
        sender=user,
        client_signal_id=signal_id,
        kind=kind,
        payload=payload,
        sequence=(
            call.signals.order_by("-sequence").values_list("sequence", flat=True).first() or 0
        )
        + 1,
        expires_at=timezone.now() + SIGNAL_TTL,
    )


def read_signals(user, device_id, call_id, after):
    calls = services.active_signaling_calls(user, device_id).filter(pk=call_id)
    if not calls.exists():
        raise NotFound()
    return list(
        CallSignal.objects.filter(call__in=calls, sequence__gt=after, expires_at__gt=timezone.now())
        .exclude(sender=user)
        .order_by("sequence")[:MAX_SIGNALS_PER_SIDE]
    )
