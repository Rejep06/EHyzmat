from django.db import transaction
from django.http import FileResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.access_control.access_reason import AccessPurposeSerializer, get_access_reason
from hyzmat.access_control.admin_scope import paginate_admin
from hyzmat.access_control.authentication import AdminSessionAuthentication, require_recent_mfa
from hyzmat.access_control.models import Action
from hyzmat.audit.services import record_sensitive_access
from hyzmat.cases.services import get_assigned_complaint, get_participant_complaint
from hyzmat.core.errors import DomainError
from hyzmat.core.views import ErrorEnvelopeSerializer
from hyzmat.geo.http import IF_MATCH, PAGE_PARAMS, collection_response, versioned_response

from . import serializers as dto
from . import services
from .models import MAX_EVIDENCE_BYTES, EvidenceSource
from .scanning import payload_too_large

TAG = ["complaint-evidence"]
ADMIN_TAG = ["admin-complaint-evidence"]
ERRORS = dict.fromkeys((400, 401, 403, 404), ErrorEnvelopeSerializer)
WRITE_ERRORS = {**ERRORS, **dict.fromkeys((409, 429, 503), ErrorEnvelopeSerializer)}
CONTENT_RESPONSES = {
    (200, "image/jpeg"): OpenApiTypes.BINARY,
    (200, "image/png"): OpenApiTypes.BINARY,
    (200, "text/plain"): OpenApiTypes.BINARY,
    **ERRORS,
    503: ErrorEnvelopeSerializer,
}
EVIDENCE_ETAG = OpenApiParameter(
    "ETag", str, OpenApiParameter.HEADER, response=[200, 201], required=True
)
ACCESS_REASON = OpenApiParameter(
    "X-Access-Reason",
    str,
    OpenApiParameter.HEADER,
    required=True,
    description="Specific case handling purpose, maximum 500 characters.",
)
HOLD_ACCESS_REASON = OpenApiParameter(
    "X-Access-Reason",
    str,
    OpenApiParameter.HEADER,
    description="Legacy ASCII reason, required only when purpose and reason are absent from JSON.",
)


def _payload(request, serializer_class):
    serializer = serializer_class(data=request.data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def _receipt(evidence, *, status=200, serializer=dto.EvidenceReceiptSerializer):
    response = versioned_response(serializer(evidence).data, evidence.version, status=status)
    response["Cache-Control"] = "no-store"
    return response


def _private_page(request, queryset, serializer):
    response = collection_response(request, queryset, serializer)
    response["Cache-Control"] = "no-store"
    return response


class CaseEvidenceListView(APIView):
    @extend_schema(
        operation_id="listMyComplaintEvidence",
        tags=TAG,
        parameters=PAGE_PARAMS,
        responses={200: dto.EvidencePageSerializer, **ERRORS},
    )
    def get(self, request, complaint_id):
        rows = services.participant_evidence(request.user, complaint_id)
        return _private_page(request, rows, dto.EvidenceReceiptSerializer)

    @extend_schema(
        operation_id="initiateComplaintEvidenceUpload",
        tags=TAG,
        parameters=[EVIDENCE_ETAG],
        description=(
            "Create a case-scoped 24-hour upload. Upload bytes via PUT on its content endpoint "
            "and then finalize. Development/test image storage must be explicitly enabled."
        ),
        request=dto.EvidenceInitiateSerializer,
        responses={
            200: dto.EvidenceReceiptSerializer,
            201: dto.EvidenceReceiptSerializer,
            **WRITE_ERRORS,
        },
    )
    def post(self, request, complaint_id):
        get_participant_complaint(request.user, complaint_id)
        services.throttle_evidence(request.user)
        evidence, created = services.initiate_evidence(
            request.user, complaint_id, **_payload(request, dto.EvidenceInitiateSerializer)
        )
        return _receipt(evidence, status=201 if created else 200)


def _file_response(evidence):
    content_type = evidence.content_type
    suffix = {"image/jpeg": "jpg", "image/png": "png", "text/plain": "txt"}[content_type]
    if evidence.source != EvidenceSource.IMAGE_UPLOAD:
        content_type = "text/plain; charset=utf-8"
    response = FileResponse(
        services.open_content(evidence),
        content_type=content_type,
        as_attachment=True,
        filename=f"evidence-{evidence.pk}.{suffix}",
    )
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


class EvidenceDownloadView(APIView):
    def perform_content_negotiation(self, request, force=False):
        return self.get_renderers()[0], "application/json"


class MyEvidenceContentView(EvidenceDownloadView):
    parser_classes = (MultiPartParser,)

    @extend_schema(
        operation_id="uploadComplaintEvidenceContent",
        tags=TAG,
        parameters=[EVIDENCE_ETAG],
        request={"multipart/form-data": dto.EvidenceUploadSerializer},
        responses={
            200: dto.EvidenceReceiptSerializer,
            **WRITE_ERRORS,
            413: ErrorEnvelopeSerializer,
            415: ErrorEnvelopeSerializer,
        },
    )
    def put(self, request, complaint_id, evidence_id):
        target = services.upload_target(request.user, complaint_id, evidence_id)
        services.throttle_evidence(request.user)
        try:
            content_length = int(request.headers.get("Content-Length", 0))
        except ValueError as exc:
            raise DomainError("BAD_REQUEST", "Недействительный размер запроса.") from exc
        if content_length > MAX_EVIDENCE_BYTES + 64 * 1024:
            raise payload_too_large()
        if content_length < 0:
            raise DomainError("BAD_REQUEST", "Недействительный размер запроса.")
        upload = _payload(request, dto.EvidenceUploadSerializer)["file"]
        return _receipt(services.upload_evidence(request.user, complaint_id, target, upload))

    @extend_schema(
        operation_id="downloadMyComplaintEvidence",
        tags=TAG,
        responses=CONTENT_RESPONSES,
    )
    def get(self, request, complaint_id, evidence_id):
        get_participant_complaint(request.user, complaint_id)
        return _file_response(
            services.finalized_evidence(complaint_id, evidence_id, actor=request.user)
        )


class MyEvidenceFinalizeView(APIView):
    @extend_schema(
        operation_id="finalizeComplaintEvidenceUpload",
        tags=TAG,
        request=None,
        parameters=[EVIDENCE_ETAG],
        responses={200: dto.EvidenceReceiptSerializer, **WRITE_ERRORS},
    )
    def post(self, request, complaint_id, evidence_id):
        get_participant_complaint(request.user, complaint_id)
        services.throttle_evidence(request.user)
        return _receipt(services.finalize_evidence(request.user, complaint_id, evidence_id))


class CaseMessageCaptureView(APIView):
    @extend_schema(
        operation_id="captureComplaintMessageEvidence",
        tags=TAG,
        parameters=[EVIDENCE_ETAG],
        description=(
            "Copy one accessible message's text and provenance into this case. "
            "Available for an order or job application complaint."
        ),
        request=dto.EvidenceCaptureMessageSerializer,
        responses={
            200: dto.EvidenceReceiptSerializer,
            201: dto.EvidenceReceiptSerializer,
            **WRITE_ERRORS,
        },
    )
    def post(self, request, complaint_id):
        get_participant_complaint(request.user, complaint_id)
        services.throttle_evidence(request.user)
        evidence, created = services.capture_message(
            request.user, complaint_id, **_payload(request, dto.EvidenceCaptureMessageSerializer)
        )
        return _receipt(evidence, status=201 if created else 200)


class AdminEvidenceListView(APIView):
    authentication_classes = (AdminSessionAuthentication,)

    @extend_schema(
        operation_id="listAdminComplaintEvidence",
        tags=ADMIN_TAG,
        parameters=[*PAGE_PARAMS, ACCESS_REASON],
        responses={200: dto.AdminEvidencePageSerializer, **ERRORS},
    )
    def get(self, request, complaint_id):
        return self._read(request, complaint_id)

    @extend_schema(
        operation_id="readAdminComplaintEvidenceWithReason",
        tags=ADMIN_TAG,
        parameters=PAGE_PARAMS,
        request=AccessPurposeSerializer,
        responses={200: dto.AdminEvidencePageSerializer, **ERRORS},
    )
    def post(self, request, complaint_id):
        return self._read(request, complaint_id)

    @transaction.atomic
    def _read(self, request, complaint_id):
        get_assigned_complaint(
            request.user, complaint_id, action=Action.COMPLAINTS_EVIDENCE_READ, lock=True
        )
        require_recent_mfa(request)
        reason = get_access_reason(request)
        rows, cursor = paginate_admin(
            request, services.admin_evidence(complaint_id), ordering=("id",), default_limit=25
        )
        response = Response(
            {
                "results": dto.AdminEvidenceReceiptSerializer(rows, many=True).data,
                "next_cursor": cursor,
            }
        )
        response["Cache-Control"] = "no-store"
        record_sensitive_access(
            request,
            "case.evidence.listed",
            "complaint",
            complaint_id,
            reason=reason,
            case_id=complaint_id,
        )
        return response


class AdminEvidenceContentView(EvidenceDownloadView):
    authentication_classes = (AdminSessionAuthentication,)

    @extend_schema(
        operation_id="downloadAdminComplaintEvidence",
        tags=ADMIN_TAG,
        parameters=[ACCESS_REASON],
        description=(
            "Available to the assigned complaint reviewer, or to an active sanction appeal "
            "reviewer for the exact evidence linked to that appeal. Scoped evidence permission "
            "and recent MFA are required."
        ),
        responses=CONTENT_RESPONSES,
    )
    def get(self, request, complaint_id, evidence_id):
        return self._read(request, complaint_id, evidence_id)

    @extend_schema(
        operation_id="readAdminComplaintEvidenceContentWithReason",
        tags=ADMIN_TAG,
        request=AccessPurposeSerializer,
        responses=CONTENT_RESPONSES,
    )
    def post(self, request, complaint_id, evidence_id):
        return self._read(request, complaint_id, evidence_id)

    @transaction.atomic
    def _read(self, request, complaint_id, evidence_id):
        services.authorize_admin_evidence_download(request.user, complaint_id, evidence_id)
        require_recent_mfa(request)
        reason = get_access_reason(request)
        evidence = services.finalized_evidence(complaint_id, evidence_id)
        response = _file_response(evidence)
        try:
            services.authorize_admin_evidence_download(request.user, complaint_id, evidence_id)
            require_recent_mfa(request)
            record_sensitive_access(
                request,
                "case.evidence.downloaded",
                "case_evidence",
                evidence.pk,
                reason=reason,
                case_id=complaint_id,
            )
        except Exception:
            response.close()
            raise
        return response


class AdminEvidenceHoldView(APIView):
    authentication_classes = (AdminSessionAuthentication,)

    @extend_schema(
        operation_id="changeAdminComplaintEvidenceHold",
        tags=ADMIN_TAG,
        parameters=[IF_MATCH, EVIDENCE_ETAG, HOLD_ACCESS_REASON],
        description="Set a hold of up to 365 days, or release it using null.",
        request=dto.EvidenceHoldSerializer,
        responses={200: dto.AdminEvidenceReceiptSerializer, **ERRORS, 412: ErrorEnvelopeSerializer},
    )
    def put(self, request, complaint_id, evidence_id):
        get_assigned_complaint(request.user, complaint_id, action=Action.COMPLAINTS_EVIDENCE_HOLD)
        require_recent_mfa(request)
        payload = _payload(request, dto.EvidenceHoldSerializer)
        if "purpose" in payload:
            request.access_purpose = payload["purpose"]
        reason = payload.get("reason") or get_access_reason(request)
        evidence = services.change_hold(
            request,
            complaint_id,
            evidence_id,
            until=payload["hold_until"],
            reason=reason,
        )
        return _receipt(evidence, serializer=dto.AdminEvidenceReceiptSerializer)
