"""Audited production handoff: OTP plaintext only appears in the one-time reveal response."""
from datetime import timedelta
from uuid import uuid4

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.response import Response

from hyzmat.access_control.authentication import require_recent_mfa
from hyzmat.access_control.authorization import require_permission
from hyzmat.access_control.models import Action
from hyzmat.access_control.views import AdminView
from hyzmat.audit.services import record_admin_action
from hyzmat.core.errors import DomainError

from .manual_otp import OPERATOR_ROLES, operator_sms_available, release_code
from .models import ManualOtpRequest
from .otp import provider_error


def authorize(request):
    require_permission(request.user, Action.MANUAL_OTP_HANDOFF, roles=OPERATOR_ROLES)
    require_recent_mfa(request)
    if not operator_sms_available():
        raise provider_error()


def response(data):
    return Response(data, headers={"Cache-Control": "no-store, private", "Pragma": "no-cache"})


class SendInput(serializers.Serializer):
    phone_confirmed = serializers.BooleanField()

    def validate_phone_confirmed(self, value):
        if value is not True:
            raise serializers.ValidationError("Подтвердите отправку на номер из заявки.")
        return value


class OperatorSmsQueueView(AdminView):
    schema = None  # Additive endpoints are described in contracts/launch-openapi.json.

    def get(self, request):
        authorize(request)
        now = timezone.now()
        rows = ManualOtpRequest.objects.select_related("challenge").filter(
            challenge__expires_at__gt=now,
            challenge__created_at__gt=now - timedelta(minutes=5),
            challenge__consumed_at__isnull=True,
            challenge__invalidated_at__isnull=True,
            challenge__delivery_failed_at__isnull=True,
        ).order_by("challenge__created_at")[:100]
        results = [{
            "id": str(row.pk), "phone": row.challenge.phone,
            "created_at": row.challenge.created_at,
            "expires_at": row.challenge.expires_at,
            "state": "SENT" if row.operator_sent_at else "RELEASED" if row.released_at else "WAITING",
            "mine": row.operator_id == request.user.pk,
        } for row in rows]
        record_admin_action(request, "auth.manual_otp.queue.read", "User", request.user.pk,
                            "Operator SMS queue")
        return response({"results": results, "server_time": now, "limit": 100})


class OperatorSmsRevealView(AdminView):
    schema = None

    def post(self, request, challenge_id):
        authorize(request)
        body = SendInput(data=request.data)
        body.is_valid(raise_exception=True)
        manual = get_object_or_404(ManualOtpRequest.objects.select_related("challenge"), pk=challenge_id)
        code, expires = release_code(
            request, challenge_id=challenge_id, phone=manual.challenge.phone,
            reason="OPERATOR_SEND_SMS_TO_REQUESTED_PHONE", verification_reference=uuid4(),
        )
        return response({"phone": manual.challenge.phone, "code": code,
                         "message": f"Hyzmat: {code}. Не сообщайте код другим людям.",
                         "expires_at": expires, "server_time": timezone.now()})


class OperatorSmsSentView(AdminView):
    schema = None

    @transaction.atomic
    def post(self, request, challenge_id):
        authorize(request)
        row = get_object_or_404(ManualOtpRequest.objects.select_for_update(), pk=challenge_id)
        if row.operator_id != request.user.pk or row.released_at is None:
            raise DomainError("FORBIDDEN_SCOPE", "Отметить отправку может только выдавший код оператор.", status_code=403)
        if row.operator_sent_at is None:
            row.operator_sent_at = timezone.now()
            row.save(update_fields=["operator_sent_at"])
            record_admin_action(request, "auth.manual_otp.sent", "OtpChallenge", row.pk,
                                "Operator confirms sending; not a carrier delivery receipt")
        return response({"operator_sent_at": row.operator_sent_at})
