from base64 import b64encode
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha1
from hmac import digest
from ipaddress import ip_network
from urllib.parse import urlsplit

from django.conf import settings
from django.utils.module_loading import import_string

from hyzmat.core.errors import DomainError

CALL_DURATION = timedelta(minutes=15)
RELAY_LIFETIME = timedelta(minutes=20)


@dataclass(frozen=True)
class RelayCredentials:
    urls: tuple[str, ...]
    username: str
    credential: str
    expires_at: datetime


def _valid_turn_url(value):
    try:
        scheme, address = value.split(":", 1)
        if scheme not in {"turn", "turns"} or not address or any(c.isspace() for c in value):
            return False
        parsed = urlsplit(f"//{address}")
        queries = {"", "transport=tcp"}
        if scheme == "turn":
            queries.add("transport=udp")
        return (
            bool(parsed.hostname)
            and parsed.username is None
            and parsed.port != 0
            and not parsed.path
            and not parsed.fragment
            and parsed.query in queries
        )
    except (ValueError, AttributeError):
        return False


class SharedSecretTurnProvider:
    """Issue time-bound credentials for a TURN server configured with a shared auth secret."""

    def __init__(self):
        self.urls = getattr(settings, "HYZMAT_CALL_TURN_URLS", ())
        self.secret = getattr(settings, "HYZMAT_CALL_TURN_SECRET", "")
        networks = getattr(settings, "HYZMAT_CALL_TURN_RELAY_NETWORKS", ())
        try:
            self.relay_networks = tuple(ip_network(network) for network in networks)
        except ValueError:
            self.relay_networks = ()

    @property
    def available(self):
        return (
            isinstance(self.urls, (list, tuple))
            and bool(self.urls)
            and all(_valid_turn_url(url) for url in self.urls)
            and len(self.secret) >= 32
            and len(set(self.secret)) >= 8
            and bool(self.relay_networks)
            and all(network.prefixlen > 0 for network in self.relay_networks)
        )

    def issue(self, call_id, user_id, now):
        if not self.available:
            raise unavailable()
        timestamp = int((now + RELAY_LIFETIME).timestamp())
        expires_at = datetime.fromtimestamp(timestamp, now.tzinfo)
        participant = digest(self.secret.encode(), f"relay:{call_id}:{user_id}".encode(), "sha256")
        username = f"{timestamp}:{participant[:16].hex()}"
        # coturn's shared-secret authentication specifies HMAC-SHA1 for this format.
        credential = b64encode(digest(self.secret.encode(), username.encode(), sha1)).decode()
        return RelayCredentials(tuple(self.urls), username, credential, expires_at)

    def allows_candidate(self, address):
        return any(address in network for network in self.relay_networks)


class DisabledCallProvider:
    available = False

    def issue(self, call_id, user_id, now):
        raise unavailable()

    def allows_candidate(self, address):
        return False


def current_provider():
    path = getattr(
        settings, "HYZMAT_CALL_TURN_PROVIDER", "hyzmat.calls.providers.SharedSecretTurnProvider"
    )
    try:
        return import_string(path)()
    except Exception:
        # Provider construction is an integration boundary and can fail independently of the API.
        return DisabledCallProvider()


def available():
    try:
        return current_provider().available is True
    except Exception:
        return False


def unavailable():
    return DomainError(
        "PROVIDER_UNAVAILABLE", "Аудиосвязь сейчас недоступна.", status_code=503, retryable=True
    )
