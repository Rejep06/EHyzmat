import re
import time
from urllib.parse import parse_qs, urlsplit

from django.conf import settings
from django.middleware.csrf import get_token, rotate_token
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.pagination import CursorPagination
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.audit.services import record_event
from hyzmat.core.errors import DomainError
from hyzmat.core.views import ErrorEnvelopeSerializer

from .authentication import ADMIN_SESSION, AdminSessionAuthentication, require_recent_mfa
from .authorization import require_permission
from .credentials import authenticate_credential, check_attempt_limit, mfa_configuration_fingerprint
from .grants import create_grant, revoke_grant
from .models import Action, RoleGrant
from .serializers import (
    AdminLoginResponseSerializer,
    AdminLoginSerializer,
    AdminUserSerializer,
    CsrfSerializer,
    GrantCreateSerializer,
    GrantPageSerializer,
    GrantRevokeSerializer,
    GrantSerializer,
    VerifyMfaSerializer,
)

ERROR = ErrorEnvelopeSerializer
CSRF = OpenApiParameter(
    "X-CSRFToken", str, OpenApiParameter.HEADER, required=True, description="Masked CSRF token."
)
IDEMPOTENCY = OpenApiParameter(
    "Idempotency-Key",
    str,
    OpenApiParameter.HEADER,
    required=True,
    description="1–128 visible ASCII characters, scoped to operator and command.",
)


def _idempotency_key(request):
    key = request.headers.get("Idempotency-Key", "")
    if not re.fullmatch(r"[!-~]{1,128}", key):
        raise DomainError("BAD_REQUEST", "Укажите корректный Idempotency-Key.")
    return key


def _record_self_grant_denial(request, operation, error):
    if error.error_code == "SELF_GRANT_FORBIDDEN":
        record_event(
            f"access.grant.{operation}.self_denied",
            "User",
            request.user.pk,
            actor=request.user,
            request_id=getattr(request, "request_id", None),
        )


def _admin_user(user):
    now = timezone.now()
    roles = RoleGrant.objects.filter(user=user, starts_at__lte=now, revoked_at__isnull=True)
    return {
        "id": str(user.id),
        "locale": user.locale,
        "roles": sorted(
            {grant.role for grant in roles if grant.expires_at is None or grant.expires_at > now}
        ),
    }


class PublicAdminView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)


class AdminView(APIView):
    authentication_classes = (AdminSessionAuthentication,)


class CsrfView(PublicAdminView):
    @extend_schema(
        operation_id="adminAuthCsrf",
        tags=["admin-auth"],
        responses={200: CsrfSerializer},
        summary="Obtain a masked CSRF token for same-origin admin requests",
    )
    def get(self, request):
        return Response({"csrf_token": get_token(request)})


class LoginView(PublicAdminView):
    @extend_schema(
        operation_id="adminAuthLogin",
        tags=["admin-auth"],
        parameters=[CSRF],
        request=AdminLoginSerializer,
        responses={
            200: AdminLoginResponseSerializer,
            400: ERROR,
            401: ERROR,
            403: ERROR,
            429: ERROR,
            503: ERROR,
        },
        summary="Open an administrator session with password and TOTP",
    )
    def post(self, request):
        AdminSessionAuthentication().enforce_csrf(request)
        serializer = AdminLoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        check_attempt_limit(request, values["phone"])
        credential = authenticate_credential(
            phone=values["phone"], password=values["password"], code=values["totp"]
        )
        now = int(time.time())
        request.session.flush()
        request.session.cycle_key()
        request.session[ADMIN_SESSION] = {
            "user_id": str(credential.user_id),
            "generation": credential.generation,
            "mfa_configuration": mfa_configuration_fingerprint(),
            "issued_at": now,
            "last_seen_at": now,
            "reauthenticated_at": now,
        }
        request.session.set_expiry(
            min(
                getattr(settings, "ADMIN_IDLE_TIMEOUT_SECONDS", 900),
                getattr(settings, "ADMIN_ABSOLUTE_TIMEOUT_SECONDS", 28_800),
            )
        )
        rotate_token(request)
        record_event(
            "admin.auth.login",
            "User",
            credential.user_id,
            actor=credential.user,
            request_id=getattr(request, "request_id", None),
        )
        return Response({**_admin_user(credential.user), "csrf_token": get_token(request)})


class LogoutView(AdminView):
    @extend_schema(
        operation_id="adminAuthLogout",
        tags=["admin-auth"],
        parameters=[CSRF],
        request=None,
        responses={204: OpenApiResponse(description="Session revoked"), 401: ERROR, 403: ERROR},
    )
    def post(self, request):
        record_event(
            "admin.auth.logout",
            "User",
            request.user.id,
            actor=request.user,
            request_id=getattr(request, "request_id", None),
        )
        request.session.flush()
        rotate_token(request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class AdminMeView(AdminView):
    @extend_schema(
        operation_id="adminAuthMe",
        tags=["admin-auth"],
        responses={200: AdminUserSerializer, 401: ERROR},
    )
    def get(self, request):
        return Response(_admin_user(request.user))


class ReauthenticateView(AdminView):
    @extend_schema(
        operation_id="adminAuthReauthenticate",
        tags=["admin-auth"],
        parameters=[CSRF],
        request=VerifyMfaSerializer,
        responses={200: CsrfSerializer, 400: ERROR, 401: ERROR, 403: ERROR, 429: ERROR, 503: ERROR},
    )
    def post(self, request):
        serializer = VerifyMfaSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        check_attempt_limit(request, request.user.phone)
        credential = authenticate_credential(
            phone=request.user.phone, password=values["password"], code=values["totp"]
        )
        state = request.session[ADMIN_SESSION]
        if state["generation"] != credential.generation:
            request.session.flush()
            raise DomainError("AUTH_REQUIRED", "Требуется вход.", status_code=401)
        state["reauthenticated_at"] = int(time.time())
        request.session[ADMIN_SESSION] = state
        rotate_token(request)
        record_event(
            "admin.auth.reauthenticate",
            "User",
            credential.user_id,
            actor=credential.user,
            request_id=getattr(request, "request_id", None),
        )
        return Response({"csrf_token": get_token(request)})


class GrantPagination(CursorPagination):
    page_size = 40
    ordering = ("-created_at", "-id")

    def get_next_cursor(self):
        next_link = self.get_next_link()
        return parse_qs(urlsplit(next_link).query)["cursor"][0] if next_link else None


class GrantsView(AdminView):
    @extend_schema(
        operation_id="adminGrantsList",
        tags=["admin-access"],
        parameters=[
            OpenApiParameter("cursor", str, description="Opaque cursor from the last page.")
        ],
        responses={200: GrantPageSerializer, 401: ERROR, 403: ERROR, 404: ERROR},
    )
    def get(self, request):
        require_permission(request.user, Action.GRANTS_MANAGE)
        queryset = RoleGrant.objects.select_related("scope").prefetch_related("permissions")
        paginator = GrantPagination()
        page = paginator.paginate_queryset(queryset, request)
        return Response(
            {
                "results": GrantSerializer(page, many=True).data,
                "next_cursor": paginator.get_next_cursor(),
            }
        )

    @extend_schema(
        operation_id="adminGrantsCreate",
        tags=["admin-access"],
        parameters=[CSRF, IDEMPOTENCY],
        request=GrantCreateSerializer,
        responses={
            200: GrantSerializer,
            201: GrantSerializer,
            400: ERROR,
            401: ERROR,
            403: ERROR,
            404: ERROR,
            409: ERROR,
        },
    )
    def post(self, request):
        require_permission(request.user, Action.GRANTS_MANAGE)
        require_recent_mfa(request)
        serializer = GrantCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            grant, created = create_grant(
                request, key=_idempotency_key(request), data=serializer.validated_data
            )
        except DomainError as error:
            _record_self_grant_denial(request, "create", error)
            raise
        return Response(
            GrantSerializer(grant).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class RevokeGrantView(AdminView):
    @extend_schema(
        operation_id="adminGrantsRevoke",
        tags=["admin-access"],
        parameters=[
            OpenApiParameter(
                "grant_id",
                {"type": "string", "format": "uuid"},
                OpenApiParameter.PATH,
                required=True,
            ),
            CSRF,
            IDEMPOTENCY,
        ],
        request=GrantRevokeSerializer,
        responses={
            200: GrantSerializer,
            400: ERROR,
            401: ERROR,
            403: ERROR,
            404: ERROR,
            409: ERROR,
        },
    )
    def post(self, request, grant_id):
        require_permission(request.user, Action.GRANTS_MANAGE)
        require_recent_mfa(request)
        serializer = GrantRevokeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            grant = revoke_grant(
                request,
                grant_id=grant_id,
                key=_idempotency_key(request),
                reason=serializer.validated_data["reason"],
            )
        except DomainError as error:
            _record_self_grant_denial(request, "revoke", error)
            raise
        return Response(GrantSerializer(grant).data)
