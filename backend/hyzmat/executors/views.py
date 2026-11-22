import hashlib
import json
import re
from datetime import timedelta

from django.conf import settings
from django.core import signing
from django.db.models import Case, DateTimeField, Exists, F, OuterRef, Q, UUIDField, Value, When
from django.db.models.functions import Coalesce
from django.http import FileResponse
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiRequest, extend_schema
from rest_framework import status
from rest_framework.exceptions import NotFound
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.access_control.admin_scope import access_revision
from hyzmat.access_control.authentication import AdminSessionAuthentication, require_recent_mfa
from hyzmat.access_control.authorization import has_permission, require_permission
from hyzmat.audit.services import record_admin_action, record_sensitive_access
from hyzmat.catalog.models import CategoryRequirement
from hyzmat.core.errors import DomainError
from hyzmat.core.views import ErrorEnvelopeSerializer

from . import serializers as dto
from . import services
from .documents import MAX_KYC_BYTES, open_document, throttle_upload, upload_document
from .models import (
    ExecutorService,
    Vehicle,
    VerificationCommand,
    VerificationKind,
    VerificationState,
)

TAGS = ("executors",)
KYC_TAGS = ("executor verification",)
ADMIN_TAGS = ("admin executor verification",)

AUTH_ERROR = {401: ErrorEnvelopeSerializer}
VALIDATION_ERROR = {400: ErrorEnvelopeSerializer}
NOT_FOUND_ERROR = {404: ErrorEnvelopeSerializer}
PROVIDER_ERROR = {503: ErrorEnvelopeSerializer}
CASE_ERRORS = {
    **VALIDATION_ERROR,
    **AUTH_ERROR,
    403: ErrorEnvelopeSerializer,
    **NOT_FOUND_ERROR,
    409: ErrorEnvelopeSerializer,
    412: ErrorEnvelopeSerializer,
    428: ErrorEnvelopeSerializer,
}
CASE_HEADERS = (
    OpenApiParameter("Idempotency-Key", str, OpenApiParameter.HEADER, required=True),
    OpenApiParameter(
        "If-Match",
        str,
        OpenApiParameter.HEADER,
        required=True,
        description='A quoted, strong case version, e.g. "3".',
    ),
)
VERSION_HEADER = OpenApiParameter(
    "ETag", str, OpenApiParameter.HEADER, response=[200, 201], required=True
)
DOWNLOAD_RESPONSES = {
    (200, "image/jpeg"): OpenApiTypes.BINARY,
    (200, "image/png"): OpenApiTypes.BINARY,
    **AUTH_ERROR,
    **NOT_FOUND_ERROR,
    **PROVIDER_ERROR,
}


def validated(serializer, data):
    instance = serializer(data=data)
    instance.is_valid(raise_exception=True)
    return instance.validated_data


def _page(queryset, serializer, params, request, *, order="id", admin=False, tie_break_id=False):
    cursor = params.get("cursor")
    page_size = params.get("page_size", 20)
    scope = hashlib.sha256(
        json.dumps(
            [
                request.path,
                str(getattr(request.user, "pk", "")),
                {k: v for k, v in params.items() if k not in {"cursor", "page_size"}},
                *([access_revision(request.user)] if admin else []),
            ],
            sort_keys=True,
            default=str,
        ).encode()
    ).hexdigest()
    if cursor:
        try:
            previous = signing.loads(cursor, salt="hyzmat.executors.page")
            if previous["scope"] != scope:
                raise ValueError("Wrong cursor scope")
            after = Q(**{f"{order}__gt": previous["last"]})
            if tie_break_id:
                after |= Q(**{order: previous["last"], "id__gt": previous["id"]})
            queryset = queryset.filter(after)
        except (signing.BadSignature, KeyError, TypeError, ValueError) as exc:
            raise DomainError("BAD_REQUEST", "Курсор недействителен.") from exc
    ordering = (order, "id") if tie_break_id else (order,)
    records = list(queryset.order_by(*ordering)[: page_size + 1])
    next_cursor = None
    if len(records) > page_size:
        records.pop()
        next_cursor = signing.dumps(
            {
                "last": str(getattr(records[-1], order)),
                "scope": scope,
                **({"id": str(records[-1].pk)} if tie_break_id else {}),
            },
            salt="hyzmat.executors.page",
        )
    return Response({"results": serializer(records, many=True).data, "next_cursor": next_cursor})


def _version_response(data, version, *, http_status=200):
    return Response(data, status=http_status, headers={"ETag": f'"{version}"'})


def _command_headers(request):
    key = request.headers.get("Idempotency-Key", "")
    if not re.fullmatch(r"[A-Za-z0-9._~-]{1,128}", key):
        raise DomainError("BAD_REQUEST", "Передайте корректный заголовок Idempotency-Key.")
    header = request.headers.get("If-Match")
    if header is None:
        raise DomainError("PRECONDITION_REQUIRED", "Передайте версию в If-Match.", status_code=428)
    if not re.fullmatch(r'"[1-9][0-9]{0,9}"', header):
        raise DomainError("BAD_REQUEST", "Передайте версию в кавычках в If-Match.")
    return {"key": key, "expected_version": int(header[1:-1])}


def _service_details(queryset):
    return queryset.annotate(
        eligible=Exists(
            services._eligible_services(
                ExecutorService.objects.filter(pk=OuterRef("pk")), now=timezone.now()
            )
        )
    )


def _profile_response(profile, user):
    profile.identity_verified = services.has_verified_identity(user)
    return Response(dto.ProfileOutput(profile).data)


class PublicExecutors(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()

    @extend_schema(
        operation_id="listPublicExecutors",
        tags=TAGS,
        parameters=[dto.PublicFilters],
        responses={200: dto.PublicProfilesPage, **VALIDATION_ERROR},
    )
    def get(self, request):
        filters = validated(dto.PublicFilters, request.query_params.dict())
        return _page(services.public_profiles(filters), dto.PublicProfileOutput, filters, request)


class PublicExecutor(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()

    @extend_schema(
        operation_id="getPublicExecutor",
        tags=TAGS,
        responses={200: dto.PublicProfileOutput, **NOT_FOUND_ERROR},
    )
    def get(self, request, profile_id):
        profile = services.public_profiles({}).filter(pk=profile_id).first()
        if profile is None:
            raise NotFound()
        return Response(dto.PublicProfileOutput(profile).data)


class MyProfile(APIView):
    @extend_schema(
        operation_id="getExecutorProfile",
        tags=TAGS,
        responses={200: dto.ProfileOutput, **AUTH_ERROR, **NOT_FOUND_ERROR},
    )
    def get(self, request):
        return _profile_response(services.require_profile(request.user), request.user)

    @extend_schema(
        operation_id="putExecutorProfile",
        tags=TAGS,
        request=dto.ProfileInput,
        responses={200: dto.ProfileOutput, **AUTH_ERROR, **VALIDATION_ERROR},
    )
    def put(self, request):
        profile = services.put_profile(request.user, **validated(dto.ProfileInput, request.data))
        return _profile_response(profile, request.user)


class MyVehicles(APIView):
    @extend_schema(
        operation_id="listExecutorVehicles",
        tags=TAGS,
        parameters=[dto.PageInput],
        responses={200: dto.VehiclesPage, **AUTH_ERROR, **VALIDATION_ERROR, **NOT_FOUND_ERROR},
    )
    def get(self, request):
        profile = services.require_profile(request.user)
        params = validated(dto.PageInput, request.query_params.dict())
        return _page(profile.vehicles.all(), dto.VehicleOutput, params, request)

    @extend_schema(
        operation_id="createExecutorVehicle",
        tags=TAGS,
        request=dto.VehicleInput,
        responses={201: dto.VehicleOutput, **AUTH_ERROR, **VALIDATION_ERROR, **NOT_FOUND_ERROR},
    )
    def post(self, request):
        profile = services.require_profile(request.user)
        vehicle = Vehicle.objects.create(
            profile=profile, **validated(dto.VehicleInput, request.data)
        )
        return Response(dto.VehicleOutput(vehicle).data, status=status.HTTP_201_CREATED)


class MyVehicleCapacity(APIView):
    @extend_schema(
        operation_id="setExecutorVehicleCapacity",
        tags=TAGS,
        summary="Set passenger and luggage capacity for a previously unconfigured vehicle",
        request=dto.VehicleCapacityInput,
        responses={
            200: dto.VehicleOutput,
            409: ErrorEnvelopeSerializer,
            **AUTH_ERROR,
            **VALIDATION_ERROR,
            **NOT_FOUND_ERROR,
        },
    )
    def put(self, request, vehicle_id):
        vehicle = services.set_vehicle_capacity(
            request.user, vehicle_id, **validated(dto.VehicleCapacityInput, request.data)
        )
        return Response(dto.VehicleOutput(vehicle).data)


class MyServices(APIView):
    @extend_schema(
        operation_id="listExecutorServices",
        tags=TAGS,
        parameters=[dto.PageInput],
        responses={200: dto.ServicesPage, **AUTH_ERROR, **VALIDATION_ERROR, **NOT_FOUND_ERROR},
    )
    def get(self, request):
        profile = services.require_profile(request.user)
        params = validated(dto.PageInput, request.query_params.dict())
        return _page(_service_details(profile.services.all()), dto.ServiceOutput, params, request)

    @extend_schema(
        operation_id="registerExecutorService",
        tags=TAGS,
        request=dto.ServiceInput,
        responses={
            200: dto.ServiceOutput,
            **AUTH_ERROR,
            **VALIDATION_ERROR,
            **NOT_FOUND_ERROR,
            403: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request):
        service = services.create_service(request.user, **validated(dto.ServiceInput, request.data))
        service = _service_details(ExecutorService.objects.all()).get(pk=service.pk)
        return Response(dto.ServiceOutput(service).data)


class MyServiceActivation(APIView):
    @extend_schema(
        operation_id="setExecutorServiceActivation",
        tags=TAGS,
        request=dto.ActivationInput,
        responses={
            200: dto.ServiceOutput,
            **AUTH_ERROR,
            **VALIDATION_ERROR,
            **NOT_FOUND_ERROR,
            403: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
        },
    )
    def put(self, request, service_id):
        service = services.set_service_active(
            request.user, service_id, **validated(dto.ActivationInput, request.data)
        )
        service = _service_details(ExecutorService.objects.all()).get(pk=service.pk)
        return Response(dto.ServiceOutput(service).data)


class MyServiceSchedule(APIView):
    @extend_schema(
        operation_id="getExecutorServiceSchedule",
        tags=TAGS,
        responses={200: dto.ScheduleOutput, **AUTH_ERROR, **NOT_FOUND_ERROR},
    )
    def get(self, request, service_id):
        profile = services.require_profile(request.user)
        service = services.get_own_service(profile, service_id)
        return self._response(service.schedule.order_by("weekday", "starts_at"))

    @extend_schema(
        operation_id="putExecutorServiceSchedule",
        tags=TAGS,
        request=dto.ScheduleInput,
        responses={
            200: dto.ScheduleOutput,
            **AUTH_ERROR,
            **VALIDATION_ERROR,
            **NOT_FOUND_ERROR,
            409: ErrorEnvelopeSerializer,
        },
    )
    def put(self, request, service_id):
        windows = validated(dto.ScheduleInput, request.data)["windows"]
        return self._response(services.replace_schedule(request.user, service_id, windows))

    @staticmethod
    def _response(windows):
        return Response(
            dto.ScheduleOutput({"time_zone": settings.BUSINESS_TIME_ZONE, "windows": windows}).data
        )


class MyAvailability(APIView):
    @extend_schema(
        operation_id="listExecutorAvailability",
        tags=TAGS,
        parameters=[dto.PageInput],
        responses={200: dto.AvailabilityPage, **AUTH_ERROR, **VALIDATION_ERROR, **NOT_FOUND_ERROR},
    )
    def get(self, request):
        profile = services.require_profile(request.user)
        params = validated(dto.PageInput, request.query_params.dict())
        return _page(services.availability_for(profile), dto.AvailabilityOutput, params, request)

    @extend_schema(
        operation_id="setExecutorAvailability",
        tags=TAGS,
        request=dto.ExecutorAvailabilityInput,
        responses={
            200: dto.AvailabilityOutput,
            204: None,
            **AUTH_ERROR,
            **VALIDATION_ERROR,
            **NOT_FOUND_ERROR,
            403: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
        },
    )
    def put(self, request):
        lease = services.set_availability(
            request.user, **validated(dto.ExecutorAvailabilityInput, request.data)
        )
        if lease is None:
            return Response(status=status.HTTP_204_NO_CONTENT)
        return Response(dto.AvailabilityOutput(lease).data)


class MyVerifications(APIView):
    @extend_schema(
        operation_id="listExecutorVerifications",
        tags=KYC_TAGS,
        parameters=[dto.PageInput],
        responses={200: dto.VerificationPage, **AUTH_ERROR, **VALIDATION_ERROR, **NOT_FOUND_ERROR},
    )
    def get(self, request):
        profile = services.require_profile(request.user)
        params = validated(dto.PageInput, request.query_params.dict())
        return _page(profile.verification_cases.all(), dto.VerificationOutput, params, request)

    @extend_schema(
        operation_id="createExecutorVerification",
        tags=KYC_TAGS,
        parameters=[VERSION_HEADER],
        request=dto.VerificationCreateInput,
        responses={
            200: dto.VerificationOutput,
            **AUTH_ERROR,
            **VALIDATION_ERROR,
            **NOT_FOUND_ERROR,
            403: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request):
        payload = validated(dto.VerificationCreateInput, request.data)
        case = services.create_verification(request.user, payload["service_id"])
        return _version_response(dto.VerificationOutput(case).data, case.version)


def _case_response(case, *, disclose_documents=True, serializer=dto.VerificationDetails):
    case.active_requirements = CategoryRequirement.objects.filter(
        category_id=case.category_id, is_active=True
    ).order_by("code")
    data = serializer(case, context={"disclose_documents": disclose_documents}).data
    return _version_response(data, case.version)


class MyVerification(APIView):
    @extend_schema(
        operation_id="getExecutorVerification",
        tags=KYC_TAGS,
        parameters=[VERSION_HEADER],
        responses={200: dto.VerificationDetails, **AUTH_ERROR, **NOT_FOUND_ERROR},
    )
    def get(self, request, case_id):
        case = services.get_owned_case(request.user, case_id)
        return _case_response(case)


class MyVerificationHistory(APIView):
    @extend_schema(
        operation_id="listExecutorVerificationHistory",
        tags=KYC_TAGS,
        parameters=[dto.PageInput],
        responses={200: dto.TransitionPage, **AUTH_ERROR, **VALIDATION_ERROR, **NOT_FOUND_ERROR},
    )
    def get(self, request, case_id):
        case = services.get_owned_case(request.user, case_id)
        params = validated(dto.PageInput, request.query_params.dict())
        return _page(case.history.all(), dto.TransitionOutput, params, request, order="version")


class MyVerificationDocuments(APIView):
    parser_classes = (MultiPartParser,)

    @extend_schema(
        operation_id="uploadExecutorVerificationDocument",
        tags=KYC_TAGS,
        parameters=[VERSION_HEADER],
        request=OpenApiRequest(
            dto.DocumentInput, encoding={"file": {"contentType": "image/jpeg, image/png"}}
        ),
        responses={
            200: dto.DocumentOutput,
            **AUTH_ERROR,
            **VALIDATION_ERROR,
            **NOT_FOUND_ERROR,
            **PROVIDER_ERROR,
            403: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            413: ErrorEnvelopeSerializer,
            415: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request, case_id):
        throttle_upload(request.user)
        try:
            request_bytes = int(request.headers.get("Content-Length", 0))
        except ValueError as exc:
            raise DomainError("BAD_REQUEST", "Недействительный размер запроса.") from exc
        if request_bytes > MAX_KYC_BYTES + 64 * 1024:
            raise DomainError("PAYLOAD_TOO_LARGE", "Размер файла превышает 5 МиБ.", status_code=413)
        data = validated(dto.DocumentInput, request.data)
        document, version = upload_document(
            request.user, case_id, data["requirement_id"], data["file"]
        )
        return _version_response(dto.DocumentOutput(document).data, version)


class DocumentContentView(APIView):
    def perform_content_negotiation(self, request, force=False):
        # Binary responses stream directly. Authentication and other errors stay JSON.
        return self.get_renderers()[0], "application/json"

    @staticmethod
    def response(document, stream):
        extension = "png" if document.content_type == "image/png" else "jpg"
        response = FileResponse(
            stream,
            as_attachment=True,
            content_type=document.content_type,
            filename=f"document.{extension}",
        )
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "no-store"
        return response


class MyVerificationDocumentContent(DocumentContentView):
    @extend_schema(
        operation_id="downloadExecutorVerificationDocument",
        tags=KYC_TAGS,
        responses=DOWNLOAD_RESPONSES,
    )
    def get(self, request, case_id, document_id):
        case = services.get_owned_case(request.user, case_id)
        document = case.documents.filter(pk=document_id).first()
        if document is None:
            raise NotFound()
        return self.response(document, open_document(document))


class MyVerificationSubmit(APIView):
    @extend_schema(
        operation_id="submitExecutorVerification",
        tags=KYC_TAGS,
        parameters=[*CASE_HEADERS, VERSION_HEADER],
        request=None,
        responses={200: dto.CaseCommandOutput, **CASE_ERRORS},
    )
    def post(self, request, case_id):
        case = services.get_owned_case(request.user, case_id)

        def authorize(locked_case):
            if locked_case.profile.user_id != request.user.pk:
                raise NotFound()

        result = services.run_case_command(
            case, request.user, "submit", {}, authorize=authorize, **_command_headers(request)
        )
        return _version_response(result, result["version"])


def _with_admin_fields(cases, actor):
    return services.with_submission_time(cases).annotate(
        assigned_to_me=Exists(cases.model.objects.filter(pk=OuterRef("pk"), reviewer_id=actor.pk)),
        review_due_at=Value(None, output_field=DateTimeField()),
    )


def _review_actions(case, actor):
    in_review = case.state == VerificationState.UNDER_REVIEW
    assigned = case.reviewer_id == actor.pk
    reassign = services.may_recover_verification(case, actor)
    commands = (
        ("START", False, None if case.state == VerificationState.SUBMITTED else "WRONG_STATE"),
        ("DECIDE", True, (None if assigned else "NOT_ASSIGNED") if in_review else "WRONG_STATE"),
        (
            "REASSIGN",
            True,
            None if reassign else "REVIEWER_ACTIVE" if in_review else "WRONG_STATE",
        ),
    )
    return [
        {
            "command": command,
            "allowed": unavailable is None,
            "unavailable_reason": unavailable,
            "requires_recent_mfa": mfa,
        }
        for command, mfa, unavailable in commands
    ]


class AdminCaseView(APIView):
    authentication_classes = (AdminSessionAuthentication,)

    def cases(self, request):
        return services.staff_verification_cases(request.user)

    def get_case(self, request, case_id):
        case = self.cases(request).filter(pk=case_id).first()
        if case is None:
            raise NotFound()
        return case

    def require_review(self, request, case):
        if case.profile.user_id == request.user.pk:
            raise NotFound()
        require_permission(
            request.user,
            services.review_permission(case),
            region_id=case.region_id,
            category_id=case.category_id,
        )


class AdminVerifications(AdminCaseView):
    @extend_schema(
        operation_id="listAdminExecutorVerifications",
        tags=ADMIN_TAGS,
        parameters=[dto.AdminVerificationFilters],
        responses={200: dto.AdminVerificationPage, **AUTH_ERROR, **VALIDATION_ERROR},
    )
    def get(self, request):
        params = validated(dto.AdminVerificationFilters, request.query_params.dict())
        filters = {k: v for k, v in params.items() if k in {"state", "region_id", "category_id"}}
        cases = _with_admin_fields(self.cases(request).filter(**filters), request.user)
        if "submitted_since" in params:
            cases = cases.filter(submitted_at__gte=params["submitted_since"])
        if "submitted_before" in params:
            cases = cases.filter(submitted_at__lt=params["submitted_before"])
        # No review deadline has been approved; null deadlines are never overdue.
        if params.get("overdue"):
            cases = cases.none()
        by_submission = params.get("sort") == "submitted_at"
        if by_submission:
            cases = cases.annotate(submission_order=Coalesce("submitted_at", "created_at"))
        return _page(
            cases,
            dto.AdminVerificationOutput,
            params,
            request,
            order="submission_order" if by_submission else "id",
            admin=True,
            tie_break_id=by_submission,
        )


class AdminVerification(AdminCaseView):
    @extend_schema(
        operation_id="getAdminExecutorVerification",
        tags=ADMIN_TAGS,
        parameters=[VERSION_HEADER],
        responses={200: dto.AdminVerificationDetails, **AUTH_ERROR, **NOT_FOUND_ERROR},
    )
    def get(self, request, case_id):
        case = _with_admin_fields(self.cases(request), request.user).filter(pk=case_id).first()
        if case is None:
            raise NotFound()
        case.available_actions = _review_actions(case, request.user)
        case.admission_verified = (
            services.has_verified_identity(case.profile.user)
            if case.kind == VerificationKind.IDENTITY
            else services.has_current_qualification(case.service_id)
        )
        can_read_documents = case.state != VerificationState.NEEDS_INFORMATION and has_permission(
            request.user,
            services.review_permission(case, documents=True),
            region_id=case.region_id,
            category_id=case.category_id,
        )
        return _case_response(
            case, disclose_documents=can_read_documents, serializer=dto.AdminVerificationDetails
        )


class AdminVerificationHistory(AdminCaseView):
    @extend_schema(
        operation_id="listAdminExecutorVerificationHistory",
        tags=ADMIN_TAGS,
        parameters=[dto.PageInput],
        responses={
            200: dto.AdminVerificationHistoryPage,
            **AUTH_ERROR,
            **VALIDATION_ERROR,
            **NOT_FOUND_ERROR,
        },
    )
    def get(self, request, case_id):
        case = self.get_case(request, case_id)
        params = validated(dto.PageInput, request.query_params.dict())
        rows = case.history.annotate(
            staff_actor_id=Case(
                When(command__in=("start", "decide", "reassign"), then=F("actor_id")),
                default=Value(None),
                output_field=UUIDField(),
            )
        )
        return _page(
            rows, dto.AdminVerificationTransition, params, request, order="version", admin=True
        )


class AdminVerificationReceipt(AdminCaseView):
    @extend_schema(
        operation_id="readAdminExecutorVerificationReceipt",
        tags=ADMIN_TAGS,
        parameters=[VERSION_HEADER],
        request=dto.VerificationReceiptInput,
        responses={
            200: dto.VerificationReceiptOutput,
            **AUTH_ERROR,
            **VALIDATION_ERROR,
            **NOT_FOUND_ERROR,
        },
    )
    def post(self, request, case_id):
        lookup = validated(dto.VerificationReceiptInput, request.data)
        now = timezone.now()
        window = timedelta(days=7)
        receipt = VerificationCommand.objects.filter(
            case_id=case_id,
            case_id__in=self.cases(request).values("pk"),
            actor=request.user,
            key=lookup["idempotency_key"],
            command__in=("start", "decide", "reassign"),
            created_at__gt=now - window,
        ).first()
        if receipt is None:
            raise NotFound()
        output = dto.VerificationReceiptOutput(
            {
                **receipt.result,
                "command": receipt.command,
                "outcome": "ACCEPTED",
                "accepted_at": receipt.created_at,
                "expires_at": receipt.created_at + window,
            }
        )
        response = _version_response(output.data, receipt.result["version"])
        response["Cache-Control"] = "no-store"
        return response


class AdminVerificationCommand(AdminCaseView):
    command = ""

    def perform(self, request, case_id, payload):
        case = self.get_case(request, case_id)

        def authorize(locked_case):
            self.require_review(request, locked_case)
            if self.command != "start":
                require_recent_mfa(request)
            if payload.get("proofs"):
                require_permission(
                    request.user,
                    services.review_permission(locked_case, documents=True),
                    region_id=locked_case.region_id,
                    category_id=locked_case.category_id,
                )

        def audit(locked_case):
            record_admin_action(
                request,
                f"executor.verification.{self.command}",
                "verification_case",
                locked_case.pk,
                locked_case.reason[:500],
            )

        result = services.run_case_command(
            case,
            request.user,
            self.command,
            payload,
            authorize=authorize,
            audit=audit,
            **_command_headers(request),
        )
        return _version_response(result, result["version"])


class AdminVerificationStart(AdminVerificationCommand):
    command = "start"

    @extend_schema(
        operation_id="startAdminExecutorVerification",
        tags=ADMIN_TAGS,
        parameters=[*CASE_HEADERS, VERSION_HEADER],
        request=None,
        responses={200: dto.CaseCommandOutput, **CASE_ERRORS},
    )
    def post(self, request, case_id):
        return self.perform(request, case_id, {})


class AdminVerificationDecision(AdminVerificationCommand):
    command = "decide"

    @extend_schema(
        operation_id="decideAdminExecutorVerification",
        tags=ADMIN_TAGS,
        parameters=[*CASE_HEADERS, VERSION_HEADER],
        request=dto.DecisionInput,
        responses={200: dto.CaseCommandOutput, **CASE_ERRORS},
    )
    def post(self, request, case_id):
        return self.perform(request, case_id, validated(dto.DecisionInput, request.data))


class AdminVerificationReassign(AdminVerificationCommand):
    command = "reassign"

    @extend_schema(
        operation_id="reassignAdminExecutorVerification",
        tags=ADMIN_TAGS,
        parameters=[*CASE_HEADERS, VERSION_HEADER],
        request=dto.AccessReasonInput,
        responses={200: dto.CaseCommandOutput, **CASE_ERRORS},
    )
    def post(self, request, case_id):
        return self.perform(request, case_id, validated(dto.AccessReasonInput, request.data))


class AdminVerificationDocumentContent(AdminCaseView, DocumentContentView):
    @extend_schema(
        operation_id="readAdminExecutorVerificationDocument",
        tags=ADMIN_TAGS,
        request=dto.KycDocumentAccessInput,
        responses={**DOWNLOAD_RESPONSES, **VALIDATION_ERROR, 403: ErrorEnvelopeSerializer},
    )
    def post(self, request, case_id, document_id):
        case = self.get_case(request, case_id)
        if case.state == VerificationState.NEEDS_INFORMATION:
            raise NotFound()
        action = services.review_permission(case, documents=True)
        require_permission(
            request.user, action, region_id=case.region_id, category_id=case.category_id
        )
        require_recent_mfa(request)
        purpose = validated(dto.KycDocumentAccessInput, request.data)
        request.access_purpose = purpose.get("purpose", "")
        document = case.documents.filter(pk=document_id).first()
        if document is None:
            raise NotFound()
        stream = open_document(document)
        try:
            # Scope or MFA may have changed during an external scanner round-trip.
            rechecked = self.get_case(request, case_id)
            if rechecked.state == VerificationState.NEEDS_INFORMATION:
                raise NotFound()
            require_permission(
                request.user,
                action,
                region_id=rechecked.region_id,
                category_id=rechecked.category_id,
            )
            require_recent_mfa(request)
            record_sensitive_access(
                request,
                action,
                "verification_document",
                document.pk,
                reason=purpose["reason"],
                case_id=case.pk,
            )
        except Exception:
            stream.close()
            raise
        return self.response(document, stream)
