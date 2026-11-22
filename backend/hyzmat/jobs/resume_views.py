from django.http import FileResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.core.errors import DomainError
from hyzmat.core.views import ErrorEnvelopeSerializer
from hyzmat.geo.http import IDEMPOTENCY_KEY, IF_MATCH, command_key, versioned_response

from . import resumes
from .http import job_version
from .resume_models import MAX_RESUME_FILE_BYTES, RESUME_FILE_TYPE
from .resume_serializers import (
    ResumeFileSerializer,
    ResumeFileUploadSerializer,
    ResumeReplaceSerializer,
    ResumeSnapshotSerializer,
)

RESUME_ERRORS = {
    401: ErrorEnvelopeSerializer,
    403: ErrorEnvelopeSerializer,
    404: ErrorEnvelopeSerializer,
}
RESUME_ETAG = OpenApiParameter(
    "ETag",
    str,
    OpenApiParameter.HEADER,
    response=[200],
    required=True,
    description="Current or replayed resume revision.",
)
RESUME_FILE_RESPONSES = {
    (200, RESUME_FILE_TYPE): OpenApiTypes.BINARY,
    **RESUME_ERRORS,
    503: ErrorEnvelopeSerializer,
}


class MyResumeView(APIView):
    @extend_schema(
        operation_id="getMyJobResume",
        tags=["jobs-resume"],
        parameters=[RESUME_ETAG],
        responses={200: ResumeSnapshotSerializer, **RESUME_ERRORS},
    )
    def get(self, request):
        revision = resumes.current_resume_version(request.user)
        return versioned_response(ResumeSnapshotSerializer(revision).data, revision.version)

    @extend_schema(
        operation_id="replaceMyJobResume",
        tags=["jobs-resume"],
        parameters=[IF_MATCH, IDEMPOTENCY_KEY, RESUME_ETAG],
        description='Use If-Match "0" for creation, then the current revision ETag.',
        request=ResumeReplaceSerializer,
        responses={
            200: ResumeSnapshotSerializer,
            400: ErrorEnvelopeSerializer,
            **RESUME_ERRORS,
            409: ErrorEnvelopeSerializer,
            412: ErrorEnvelopeSerializer,
            428: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def put(self, request):
        serializer = ResumeReplaceSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        revision = resumes.replace_resume(
            request.user,
            expected_version=job_version(request),
            key=command_key(request),
            **serializer.validated_data,
        )
        return versioned_response(ResumeSnapshotSerializer(revision).data, revision.version)


class MyResumeFileUploadView(APIView):
    parser_classes = (MultiPartParser,)

    @extend_schema(
        operation_id="uploadMyJobResumeFile",
        tags=["jobs-resume"],
        description="Stage 6 file upload requires explicitly enabled development/test storage.",
        request={"multipart/form-data": ResumeFileUploadSerializer},
        responses={
            201: ResumeFileSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            413: ErrorEnvelopeSerializer,
            415: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
            503: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request):
        resumes.throttle_resume_upload(request.user)
        try:
            request_bytes = int(request.headers.get("Content-Length", 0))
        except ValueError as exc:
            raise DomainError("BAD_REQUEST", "Недействительный размер запроса.") from exc
        if request_bytes > MAX_RESUME_FILE_BYTES + 64 * 1024:
            raise DomainError(
                "PAYLOAD_TOO_LARGE", "Размер файла превышает 512 КиБ.", status_code=413
            )
        serializer = ResumeFileUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        file = resumes.upload_resume_file(request.user, serializer.validated_data["file"])
        return Response(ResumeFileSerializer(file).data, status=201)


def resume_file_response(file, *, rescan=False):
    stream = resumes.open_resume_file(file, rescan=rescan)
    response = FileResponse(
        stream,
        as_attachment=True,
        content_type=f"{RESUME_FILE_TYPE}; charset=utf-8",
        filename="resume.txt",
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "no-store"
    return response


class ResumeFileDownloadView(APIView):
    def perform_content_negotiation(self, request, force=False):
        return self.get_renderers()[0], "application/json"


class MyResumeFileDownloadView(ResumeFileDownloadView):
    @extend_schema(
        operation_id="downloadMyJobResumeFile",
        tags=["jobs-resume"],
        responses=RESUME_FILE_RESPONSES,
    )
    def get(self, request, file_id):
        resumes.require_resume_access(request.user, resumes.RESUME_READ)
        return resume_file_response(resumes.owned_resume_file(request.user, file_id))
