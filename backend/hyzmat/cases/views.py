from uuid import UUID

from django.db.models import Case, CharField, F, Value, When
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.access_control.access_reason import (
    AccessPurposeSerializer,
    get_access_reason,
    parse_access_purpose,
)
from hyzmat.access_control.admin_scope import paginate_admin
from hyzmat.access_control.authentication import AdminSessionAuthentication, require_recent_mfa
from hyzmat.access_control.authorization import has_permission
from hyzmat.access_control.models import Action
from hyzmat.access_control.sanctions import preview_restriction
from hyzmat.audit.services import record_sensitive_access
from hyzmat.core.errors import DomainError
from hyzmat.core.views import ErrorEnvelopeSerializer
from hyzmat.geo.http import (
    IDEMPOTENCY_KEY,
    IF_MATCH,
    PAGE_PARAMS,
    collection_response,
    command_key,
    versioned_response,
)
from hyzmat.orders.api_http import order_page, validated

from . import serializers as dto
from . import services
from .models import CaseCommandType, CaseStatement

MOBILE_TAG = ["complaints"]
ADMIN_TAG = ["admin-complaints"]
READ_ERRORS = dict.fromkeys((400, 401, 403, 404), ErrorEnvelopeSerializer)
WRITE_ERRORS = {**READ_ERRORS, **dict.fromkeys((409, 412, 428, 429), ErrorEnvelopeSerializer)}
ETAG = OpenApiParameter("ETag", str, OpenApiParameter.HEADER, response=[200, 201], required=True)
ACCESS_REASON = OpenApiParameter(
    "X-Access-Reason",
    str,
    OpenApiParameter.HEADER,
    required=True,
    description="Operational reason for access to the assigned complaint, up to 500 characters.",
)
COMMAND_HEADERS = [IDEMPOTENCY_KEY, IF_MATCH, ETAG]


def _expected_version(request):
    value = request.headers.get("If-Match", "")
    if not value:
        raise DomainError(
            "PRECONDITION_REQUIRED", "Передайте версию жалобы в If-Match.", status_code=428
        )
    version = value[1:-1]
    if (
        not value.startswith('"')
        or not value.endswith('"')
        or not (1 <= len(version) <= 10 and version.isascii() and version.isdecimal())
        or version[0] == "0"
    ):
        raise DomainError("BAD_REQUEST", "Укажите одну версию в кавычках.")
    return int(version)


def _command(request):
    return {"key": command_key(request), "expected": _expected_version(request)}


def _receipt(result, *, status=200):
    return versioned_response(
        dto.ComplaintReceiptSerializer(result).data, result.version, status=status
    )


def _no_store(response):
    response["Cache-Control"] = "no-store"
    return response


class ComplaintCollection(APIView):
    @extend_schema(
        operation_id="listComplaints",
        tags=MOBILE_TAG,
        parameters=PAGE_PARAMS,
        responses={200: dto.ComplaintPageSerializer, **READ_ERRORS},
    )
    def get(self, request):
        queryset = services.visible_complaints(request.user).select_related("dispute")
        return collection_response(request, queryset, dto.ComplaintSummarySerializer)

    @extend_schema(
        operation_id="createComplaint",
        tags=MOBILE_TAG,
        parameters=[IDEMPOTENCY_KEY, ETAG],
        request=dto.ComplaintCreateSerializer,
        responses={201: dto.ComplaintReceiptSerializer, **WRITE_ERRORS},
    )
    def post(self, request):
        result = services.create_complaint(
            actor=request.user,
            key=command_key(request),
            fields=validated(dto.ComplaintCreateSerializer, request),
        )
        return _receipt(result, status=201)


class ComplaintDetail(APIView):
    @extend_schema(
        operation_id="getComplaint",
        tags=MOBILE_TAG,
        parameters=[ETAG],
        responses={200: dto.ComplaintDetailSerializer, **READ_ERRORS},
    )
    def get(self, request, complaint_id: UUID):
        complaint = services.get_participant_complaint(request.user, complaint_id)
        return versioned_response(
            dto.ComplaintDetailSerializer(complaint, context={"request": request}).data,
            complaint.dispute.version,
        )


class CaseParticipantHistory(APIView):
    @extend_schema(
        operation_id="listComplaintHistory",
        tags=MOBILE_TAG,
        parameters=PAGE_PARAMS,
        responses={200: dto.CaseParticipantHistorySerializer, **READ_ERRORS},
    )
    def get(self, request, complaint_id: UUID):
        complaint = services.get_participant_complaint(request.user, complaint_id)
        history = complaint.dispute.actions.exclude(participant_note="")
        if complaint.reporter_id != request.user.pk:
            history = history.filter(created_at__gte=complaint.dispute.respondent_visible_at)
        return order_page(
            request,
            history,
            sort_field="version",
            serializer=dto.CaseParticipantActionSerializer,
        )


class CaseStatements(APIView):
    @extend_schema(
        operation_id="listOwnComplaintStatements",
        tags=MOBILE_TAG,
        parameters=PAGE_PARAMS,
        responses={200: dto.CaseStatementPageSerializer, **READ_ERRORS},
    )
    def get(self, request, complaint_id: UUID):
        complaint = services.get_participant_complaint(request.user, complaint_id)
        queryset = services.CaseStatement.objects.filter(
            action__dispute=complaint.dispute, action__actor=request.user
        ).select_related("action")
        return collection_response(request, queryset, dto.CasePrivateStatementSerializer)

    @extend_schema(
        operation_id="submitComplaintStatement",
        tags=MOBILE_TAG,
        parameters=COMMAND_HEADERS,
        request=dto.CaseStatementInputSerializer,
        responses={200: dto.ComplaintReceiptSerializer, **WRITE_ERRORS},
    )
    def post(self, request, complaint_id: UUID):
        result = services.add_statement(
            request.user,
            complaint_id,
            **_command(request),
            **validated(dto.CaseStatementInputSerializer, request),
        )
        return _receipt(result)


class CaseResolutionResponse(APIView):
    @extend_schema(
        operation_id="respondToComplaintResolution",
        tags=MOBILE_TAG,
        parameters=COMMAND_HEADERS,
        request=dto.CaseResolutionResponseSerializer,
        responses={200: dto.ComplaintReceiptSerializer, **WRITE_ERRORS},
    )
    def post(self, request, complaint_id: UUID):
        result = services.respond_to_resolution(
            request.user,
            complaint_id,
            **_command(request),
            **validated(dto.CaseResolutionResponseSerializer, request),
        )
        return _receipt(result)


class CaseAppeals(APIView):
    @extend_schema(
        operation_id="getComplaintAppeal",
        tags=MOBILE_TAG,
        responses={200: dto.CaseAppealSerializer, **READ_ERRORS},
    )
    def get(self, request, complaint_id: UUID):
        from rest_framework.exceptions import NotFound

        complaint = services.get_participant_complaint(request.user, complaint_id)
        appeal = getattr(complaint.dispute, "appeal", None)
        if appeal is None or appeal.action.actor_id != request.user.pk:
            raise NotFound()
        return Response(dto.CaseAppealSerializer(appeal).data)

    @extend_schema(
        operation_id="submitComplaintAppeal",
        tags=MOBILE_TAG,
        parameters=COMMAND_HEADERS,
        request=dto.CaseAppealInputSerializer,
        responses={201: dto.ComplaintReceiptSerializer, **WRITE_ERRORS},
    )
    def post(self, request, complaint_id: UUID):
        result = services.submit_appeal(
            request.user,
            complaint_id,
            **_command(request),
            **validated(dto.CaseAppealInputSerializer, request),
        )
        return _receipt(result, status=201)


class AdminCaseView(APIView):
    authentication_classes = (AdminSessionAuthentication,)

    def page(self, request, queryset, serializer, *, ordering=("id",), **context):
        rows, cursor = paginate_admin(request, queryset, ordering=ordering, default_limit=25)
        return Response(
            {
                "results": serializer(
                    rows, many=True, context={"request": request, **context}
                ).data,
                "next_cursor": cursor,
            }
        )

    def record_read(self, request, complaint, action, reason):
        record_sensitive_access(
            request,
            action,
            "Complaint",
            complaint.pk,
            reason=reason,
            case_id=complaint.dispute.pk,
        )

    def assigned_with_audit(self, request, complaint_id, action, *, permission=None):
        require_recent_mfa(request)
        reason = get_access_reason(request)
        complaint = services.get_assigned_complaint(request.user, complaint_id, action=permission)
        self.record_read(request, complaint, action, reason)
        return complaint


class AdminComplaintCollection(AdminCaseView):
    @extend_schema(
        operation_id="listAdminComplaints",
        tags=ADMIN_TAG,
        parameters=[*PAGE_PARAMS, dto.AdminCaseFilterSerializer],
        responses={200: dto.AdminComplaintPageSerializer, **READ_ERRORS},
    )
    def get(self, request):
        serializer = dto.AdminCaseFilterSerializer(data=request.query_params.dict())
        serializer.is_valid(raise_exception=True)
        filters = dict(serializer.validated_data)
        queryset = services.staff_complaints(request.user).select_related("dispute")
        if "assigned_to_me" in filters:
            mine = filters.pop("assigned_to_me")
            queryset = (
                queryset.filter(dispute__assigned_to=request.user)
                if mine
                else queryset.exclude(dispute__assigned_to=request.user)
            )
        if "due_before" in filters:
            queryset = queryset.filter(dispute__deadline_at__lte=filters.pop("due_before"))
        if "status" in filters:
            filters["dispute__status"] = filters.pop("status")
        return self.page(request, queryset.filter(**filters), dto.AdminComplaintSummarySerializer)


class AdminComplaintDetail(AdminCaseView):
    @extend_schema(
        operation_id="getAdminComplaint",
        tags=ADMIN_TAG,
        parameters=[ETAG, ACCESS_REASON],
        responses={200: dto.AdminComplaintDetailSerializer, **READ_ERRORS},
    )
    def get(self, request, complaint_id: UUID):
        return self._read(request, complaint_id)

    @extend_schema(
        operation_id="readAdminComplaintWithReason",
        tags=ADMIN_TAG,
        parameters=[ETAG],
        request=AccessPurposeSerializer,
        responses={200: dto.AdminComplaintDetailSerializer, **READ_ERRORS},
    )
    def post(self, request, complaint_id: UUID):
        return self._read(request, complaint_id)

    def _read(self, request, complaint_id):
        complaint = self.assigned_with_audit(request, complaint_id, "complaints.detail.read")
        return _no_store(
            versioned_response(
                dto.AdminComplaintDetailSerializer(complaint).data, complaint.dispute.version
            )
        )


class AdminCaseHistory(AdminCaseView):
    @extend_schema(
        operation_id="listAdminComplaintHistory",
        tags=ADMIN_TAG,
        parameters=[*PAGE_PARAMS, ACCESS_REASON],
        responses={200: dto.AdminCaseHistoryPageSerializer, **READ_ERRORS},
    )
    def get(self, request, complaint_id: UUID):
        return self._read(request, complaint_id)

    @extend_schema(
        operation_id="readAdminComplaintHistoryWithReason",
        tags=ADMIN_TAG,
        parameters=PAGE_PARAMS,
        request=AccessPurposeSerializer,
        responses={200: dto.AdminCaseHistoryPageSerializer, **READ_ERRORS},
    )
    def post(self, request, complaint_id: UUID):
        return self._read(request, complaint_id)

    def _read(self, request, complaint_id):
        complaint = self.assigned_with_audit(request, complaint_id, "complaints.history.read")
        show_statements = has_permission(
            request.user,
            Action.COMPLAINTS_STATEMENTS_READ,
            region_id=complaint.region_id,
            category_id=complaint.category_id,
        )
        queryset = complaint.dispute.actions.all()
        if show_statements:
            queryset = queryset.select_related("statement")
        return _no_store(
            self.page(
                request,
                queryset,
                dto.AdminCaseHistorySerializer,
                ordering=("version", "id"),
                show_statements=show_statements,
            )
        )


class AdminComplaintActionState(AdminCaseView):
    @extend_schema(
        operation_id="getAdminComplaintActionState",
        tags=ADMIN_TAG,
        parameters=[ETAG],
        responses={200: dto.AdminComplaintActionStateSerializer, **READ_ERRORS},
    )
    def get(self, request, complaint_id: UUID):
        actor = request.user
        complaint = get_object_or_404(
            services.staff_complaints(actor).select_related("dispute__appeal__original_decision"),
            pk=complaint_id,
        )
        may_arbitrate = has_permission(
            actor,
            Action.COMPLAINTS_ARBITRATE,
            region_id=complaint.region_id,
            category_id=complaint.category_id,
        )
        actions = []
        for cmd in CaseCommandType:
            unavailable = services.command_unavailable(
                actor, complaint, cmd, may_arbitrate=may_arbitrate
            )
            actions.append(
                {
                    "command": cmd,
                    "allowed": unavailable is None,
                    "unavailable_reason": unavailable,
                    "requires_recent_mfa": True,
                }
            )
        version = complaint.dispute.version
        data = dto.AdminComplaintActionStateSerializer(
            {
                "version": version,
                "assigned_to_me": complaint.dispute.assigned_to_id == actor.pk,
                "available_actions": actions,
            }
        ).data
        return _no_store(versioned_response(data, version))


class AdminComplaintCandidates(AdminCaseView):
    @extend_schema(
        operation_id="listAdminComplaintAssignmentCandidates",
        tags=ADMIN_TAG,
        parameters=PAGE_PARAMS,
        request=AccessPurposeSerializer,
        responses={
            200: dto.AdminComplaintCandidatePageSerializer,
            **READ_ERRORS,
            409: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request, complaint_id: UUID):
        require_recent_mfa(request)
        complaint = get_object_or_404(
            services.staff_complaints(request.user).select_related("dispute"),
            pk=complaint_id,
        )
        reason = get_access_reason(request)
        candidates = services.assignment_candidates(request.user, complaint)
        response = self.page(request, candidates, dto.AdminComplaintCandidateSerializer)
        self.record_read(request, complaint, "complaints.assignment_candidates.read", reason)
        return _no_store(response)


class AdminComplaintStatements(AdminCaseView):
    @extend_schema(
        operation_id="readAdminComplaintStatements",
        tags=ADMIN_TAG,
        parameters=PAGE_PARAMS,
        request=AccessPurposeSerializer,
        responses={200: dto.AdminComplaintStatementPageSerializer, **READ_ERRORS},
    )
    def post(self, request, complaint_id: UUID):
        complaint = self.assigned_with_audit(
            request,
            complaint_id,
            "complaints.statements.read",
            permission=Action.COMPLAINTS_STATEMENTS_READ,
        )
        statements = (
            CaseStatement.objects.filter(
                action__dispute=complaint.dispute,
                action__actor_id__in=services.participant_ids(complaint),
            )
            .select_related("action")
            .annotate(
                side=Case(
                    When(action__actor_id=complaint.reporter_id, then=Value("REPORTER")),
                    default=Value("RESPONDENT"),
                    output_field=CharField(),
                ),
                case_version=F("action__version"),
            )
        )
        return _no_store(
            self.page(
                request,
                statements,
                dto.AdminComplaintStatementSerializer,
                ordering=("case_version", "id"),
            )
        )


class AdminComplaintRemedialVisits(AdminCaseView):
    @extend_schema(
        operation_id="listAdminComplaintRemedialVisits",
        tags=ADMIN_TAG,
        parameters=PAGE_PARAMS,
        request=AccessPurposeSerializer,
        responses={200: dto.AdminRemedialVisitPageSerializer, **READ_ERRORS},
    )
    def post(self, request, complaint_id: UUID):
        complaint = self.assigned_with_audit(
            request, complaint_id, "complaints.remedial_visits.read"
        )
        visits = complaint.remedial_visits.filter(
            order_id=complaint.order_id, accepted_at__isnull=False
        ).select_related("order__city")
        return _no_store(
            self.page(
                request, visits, dto.AdminRemedialVisitSerializer, ordering=("accepted_at", "id")
            )
        )


class AdminComplaintRestrictionPreview(AdminCaseView):
    @extend_schema(
        operation_id="previewAdminComplaintRestriction",
        tags=ADMIN_TAG,
        request=dto.AdminRestrictionPreviewInput,
        responses={
            200: dto.AdminRestrictionPreviewSerializer,
            **READ_ERRORS,
            409: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request, complaint_id: UUID):
        require_recent_mfa(request)
        params = parse_access_purpose(request, dto.AdminRestrictionPreviewInput)
        complaint = services.get_assigned_complaint(
            request.user, complaint_id, action=Action.RESTRICTIONS_MANAGE
        )
        data = preview_restriction(
            request.user, complaint, params["sanction"], params.get("expires_at")
        )
        self.record_read(request, complaint, "access.restriction.preview", params["reason"])
        return _no_store(Response(dto.AdminRestrictionPreviewSerializer(data).data))


class AdminComplaintActions(AdminCaseView):
    @extend_schema(
        operation_id="actOnAdminComplaint",
        tags=ADMIN_TAG,
        parameters=COMMAND_HEADERS,
        request=dto.AdminCaseActionInputSerializer,
        responses={200: dto.ComplaintReceiptSerializer, **WRITE_ERRORS},
    )
    def post(self, request, complaint_id: UUID):
        result = services.administer_complaint(
            request,
            complaint_id,
            **_command(request),
            data=validated(dto.AdminCaseActionInputSerializer, request),
        )
        return _receipt(result)
