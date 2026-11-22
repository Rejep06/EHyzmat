import re

from django.utils import timezone
from drf_spectacular.extensions import OpenApiAuthenticationExtension
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed

from .models import AuthSession
from .security import digest
from .sessions import session_is_active

TOKEN_RE = re.compile(r"^[a-zA-Z0-9_-]{43}$")


def resolve_mobile_session(authorization: bytes) -> AuthSession | None:
    parts = authorization.split()
    if not parts or parts[0].lower() != b"bearer":
        return None
    try:
        token = parts[1].decode("ascii") if len(parts) == 2 else ""
    except UnicodeDecodeError:
        token = ""
    if not TOKEN_RE.fullmatch(token):
        raise AuthenticationFailed("Invalid mobile session.")

    now = timezone.now()
    session = (
        AuthSession.objects.filter(
            access_digest=digest("access-token", token),
            access_expires_at__gt=now,
            revoked_at__isnull=True,
        )
        .select_related("device__user", "refresh_family")
        .first()
    )
    if session is None or session.refresh_family.revoked_at or not session_is_active(session, now):
        raise AuthenticationFailed("Invalid mobile session.")
    return session


class MobileBearerAuthentication(BaseAuthentication):
    def authenticate(self, request):
        session = resolve_mobile_session(get_authorization_header(request))
        if session is None:
            return None
        return session.device.user, session

    def authenticate_header(self, request):
        return "Bearer"


class MobileBearerScheme(OpenApiAuthenticationExtension):
    target_class = "hyzmat.accounts.authentication.MobileBearerAuthentication"
    name = "mobileBearer"

    def get_security_definition(self, auto_schema):
        return {"type": "http", "scheme": "bearer", "bearerFormat": "opaque"}
