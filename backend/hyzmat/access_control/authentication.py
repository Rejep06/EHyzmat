import time

from django.conf import settings
from rest_framework.authentication import SessionAuthentication
from rest_framework.exceptions import PermissionDenied

from hyzmat.core.errors import DomainError

from .authorization import has_active_staff_grant, is_restricted
from .credentials import mfa_configuration_fingerprint
from .models import AdminCredential

ADMIN_SESSION = "hyzmat_admin_v1"


def require_recent_mfa(request):
    state = request.session.get(ADMIN_SESSION, {})
    last_mfa = state.get("reauthenticated_at", 0)
    if not 0 <= time.time() - last_mfa <= getattr(settings, "ADMIN_RECENT_MFA_SECONDS", 300):
        raise DomainError(
            "ADMIN_REAUTH_REQUIRED", "Повторите подтверждение входа.", status_code=403
        )


class AdminSessionAuthentication(SessionAuthentication):
    def authenticate(self, request):
        state = request.session.get(ADMIN_SESSION)
        if not state:
            return None
        fingerprint = mfa_configuration_fingerprint()
        if not fingerprint or state.get("mfa_configuration") != fingerprint:
            request.session.flush()
            return None
        now = int(time.time())
        idle = getattr(settings, "ADMIN_IDLE_TIMEOUT_SECONDS", 900)
        absolute = getattr(settings, "ADMIN_ABSOLUTE_TIMEOUT_SECONDS", 28_800)
        if now - state["last_seen_at"] >= idle or now - state["issued_at"] >= absolute:
            request.session.flush()
            return None

        credential = (
            AdminCredential.objects.select_related("user")
            .filter(user_id=state["user_id"], generation=state["generation"])
            .first()
        )
        if (
            credential is None
            or not has_active_staff_grant(credential.user)
            or is_restricted(credential.user, "admin.session")
        ):
            request.session.flush()
            return None

        self.enforce_csrf(request)
        state["last_seen_at"] = now
        request.session[ADMIN_SESSION] = state
        request.session.set_expiry(min(idle, state["issued_at"] + absolute - now))
        return credential.user, credential

    def authenticate_header(self, request):
        return "Session"

    def enforce_csrf(self, request):
        try:
            super().enforce_csrf(request)
        except PermissionDenied as exc:
            raise DomainError("CSRF_FAILED", "Проверка CSRF не пройдена.", status_code=403) from exc
