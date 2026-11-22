from collections.abc import Mapping

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from hyzmat.access_control.views import CSRF, AdminView
from hyzmat.core.views import ErrorEnvelopeSerializer

from .manual_otp import operator_sms_available, release_code
from .phones import normalize_phone


class ManualOtpHandoffInput(serializers.Serializer):
    phone = serializers.CharField(max_length=16)
    reason = serializers.ChoiceField(choices=("TEST_SIGN_IN", "PILOT_SIGN_IN"))
    verification_reference = serializers.UUIDField()

    def to_internal_value(self, data):
        if isinstance(data, Mapping) and data.keys() - self.fields.keys():
            raise serializers.ValidationError(
                {"non_field_errors": ["Запрос содержит неизвестные поля."]}
            )
        return super().to_internal_value(data)

    def validate_phone(self, value):
        try:
            if normalize_phone(value) == value:
                return value
        except ValueError:
            pass
        raise serializers.ValidationError("Укажите номер в формате E.164.")

    def validate_verification_reference(self, value):
        if not value.int:
            raise serializers.ValidationError("Требуется ссылка на подтверждение личности.")
        return value


class ManualOtpHandoffResult(serializers.Serializer):
    code = serializers.CharField(read_only=True, min_length=6, max_length=6)
    expires_at = serializers.DateTimeField(read_only=True)


class ManualOtpHandoffView(AdminView):
    @extend_schema(
        operation_id="adminReleaseManualSignInOtp",
        tags=["admin-authentication"],
        summary="Reveal one manual sign-in code for a pre-approved test recipient",
        description=(
            "Development/test only. Requires an explicit global permission, recent MFA, "
            "and an out-of-band identity check bound to the known challenge and phone. "
            "The secret is returned once; repeating the reveal returns 409. "
            "The endpoint does not send an SMS and never applies to administrative login."
        ),
        parameters=[CSRF],
        request=ManualOtpHandoffInput,
        responses={
            200: ManualOtpHandoffResult,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
            503: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request, challenge_id):
        if operator_sms_available():
            from .otp import provider_error
            raise provider_error()
        body = ManualOtpHandoffInput(data=request.data)
        body.is_valid(raise_exception=True)
        code, expires_at = release_code(request, challenge_id=challenge_id, **body.validated_data)
        data = ManualOtpHandoffResult({"code": code, "expires_at": expires_at}).data
        return Response(data, headers={"Cache-Control": "no-store, private"})
