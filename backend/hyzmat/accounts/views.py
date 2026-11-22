import re
from urllib.parse import parse_qs, urlsplit

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.pagination import CursorPagination
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.core.errors import DomainError
from hyzmat.core.views import ErrorEnvelopeSerializer

from .models import Device, User
from .otp import request_sign_in, verify_sign_in
from .phone_change import request_phone_change, verify_phone_change
from .rate_limits import ip_fingerprint
from .serializers import (
    DevicePageSerializer,
    DeviceSerializer,
    IssuedChallengeSerializer,
    MeSerializer,
    MeUpdateSerializer,
    OtpRequestSerializer,
    OtpVerifySerializer,
    PhoneChangeRequestSerializer,
    PhoneChangeResponseSerializer,
    PhoneChangeVerifySerializer,
    RefreshSerializer,
    SessionTokensSerializer,
)
from .sessions import logout, revoke_device, rotate_session

IDEMPOTENCY_PATTERN = r"[a-zA-Z0-9._:-]{8,128}"
IDEMPOTENCY_HEADER = OpenApiParameter(
    "Idempotency-Key",
    location=OpenApiParameter.HEADER,
    type={"type": "string", "pattern": f"^{IDEMPOTENCY_PATTERN}$"},
    required=True,
    description="Reuse the key when retrying the same logical request.",
)


def _idempotency_key(request) -> str:
    key = request.headers.get("Idempotency-Key", "")
    if not re.fullmatch(IDEMPOTENCY_PATTERN, key):
        raise DomainError("INVALID_INPUT", "Укажите корректный Idempotency-Key.")
    return key


def _client_ip(request) -> str:
    return ip_fingerprint(request.META.get("REMOTE_ADDR") or "unavailable")


class PublicAuthView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)


class OtpRequestView(PublicAuthView):
    @extend_schema(
        operation_id="requestOtp",
        tags=["authentication"],
        summary="Request a sign-in code",
        parameters=[IDEMPOTENCY_HEADER],
        request=OtpRequestSerializer,
        responses={
            202: IssuedChallengeSerializer,
            400: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
            503: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request):
        body = OtpRequestSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        result = request_sign_in(
            phone=body.validated_data["phone"],
            installation_id=body.validated_data["device_id"],
            ip=_client_ip(request),
            idempotency_key=_idempotency_key(request),
        )
        return Response(IssuedChallengeSerializer(result).data, status=202)


class OtpVerifyView(PublicAuthView):
    @extend_schema(
        operation_id="verifyOtp",
        tags=["authentication"],
        summary="Verify the code and create a mobile session",
        request=OtpVerifySerializer,
        responses={
            200: SessionTokensSerializer,
            400: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
            503: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request):
        body = OtpVerifySerializer(data=request.data)
        body.is_valid(raise_exception=True)
        values = body.validated_data
        result = verify_sign_in(
            challenge_id=values["challenge_id"],
            installation_id=values["device_id"],
            ip=_client_ip(request),
            code=values["code"],
            locale=values["locale"],
        )
        return Response(SessionTokensSerializer(result).data)


class RefreshView(PublicAuthView):
    @extend_schema(
        operation_id="refreshMobileSession",
        tags=["authentication"],
        summary="Rotate a refresh token bound to this installation",
        request=RefreshSerializer,
        responses={
            200: SessionTokensSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request):
        body = RefreshSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        result = rotate_session(
            refresh_token=body.validated_data["refresh_token"],
            installation_id=body.validated_data["device_id"],
        )
        return Response(SessionTokensSerializer(result).data)


class LogoutView(APIView):
    @extend_schema(
        operation_id="logoutMobileSession",
        tags=["authentication"],
        summary="Revoke the current mobile session",
        request=None,
        responses={204: None, 401: ErrorEnvelopeSerializer},
    )
    def post(self, request):
        logout(request.auth)
        return Response(status=204)


class MeView(APIView):
    @extend_schema(
        operation_id="getMe",
        tags=["account"],
        summary="Read the authenticated account",
        responses={200: MeSerializer, 401: ErrorEnvelopeSerializer},
    )
    def get(self, request):
        return Response(MeSerializer(request.user).data)

    @extend_schema(
        operation_id="updateMe",
        tags=["account"],
        summary="Update the authenticated account locale",
        request=MeUpdateSerializer,
        responses={200: MeSerializer, 400: ErrorEnvelopeSerializer, 401: ErrorEnvelopeSerializer},
    )
    def patch(self, request):
        body = MeUpdateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        locale = body.validated_data["locale"]
        User.objects.filter(pk=request.user.pk).update(locale=locale)
        request.user.locale = locale
        return Response(MeSerializer(request.user).data)


class DevicePagination(CursorPagination):
    page_size = 50
    ordering = ("-created_at", "-id")

    def response(self, results):
        query = parse_qs(urlsplit(self.get_next_link() or "").query)
        cursor = query.get(self.cursor_query_param, [None])[0]
        return Response({"results": results, "next_cursor": cursor})


class DevicesView(APIView):
    @extend_schema(
        operation_id="listMyDevices",
        tags=["account"],
        summary="List installations linked to the authenticated account",
        parameters=[OpenApiParameter("cursor", str)],
        responses={
            200: DevicePageSerializer,
            401: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request):
        paginator = DevicePagination()
        queryset = Device.objects.filter(user=request.user)
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.response(DeviceSerializer(page, many=True).data)


class DeviceView(APIView):
    @extend_schema(
        operation_id="revokeMyDevice",
        tags=["account"],
        summary="Revoke an installation and its active session",
        responses={204: None, 401: ErrorEnvelopeSerializer, 404: ErrorEnvelopeSerializer},
    )
    def delete(self, request, device_id):
        revoke_device(request.user, device_id)
        return Response(status=204)


class PhoneChangeRequestView(APIView):
    @extend_schema(
        operation_id="requestPhoneChange",
        tags=["authentication"],
        summary="Request confirmation codes for the current and new phones",
        parameters=[IDEMPOTENCY_HEADER],
        request=PhoneChangeRequestSerializer,
        responses={
            202: PhoneChangeResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
            503: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request):
        body = PhoneChangeRequestSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        result = request_phone_change(
            session=request.auth,
            new_phone=body.validated_data["phone"],
            ip=_client_ip(request),
            idempotency_key=_idempotency_key(request),
        )
        return Response(PhoneChangeResponseSerializer(result).data, status=202)


class PhoneChangeVerifyView(APIView):
    @extend_schema(
        operation_id="verifyPhoneChange",
        tags=["authentication"],
        summary="Confirm both numbers and revoke existing mobile sessions",
        request=PhoneChangeVerifySerializer,
        responses={
            204: None,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
            503: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request):
        body = PhoneChangeVerifySerializer(data=request.data)
        body.is_valid(raise_exception=True)
        verify_phone_change(session=request.auth, ip=_client_ip(request), **body.validated_data)
        return Response(status=204)
