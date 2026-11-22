from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.views import APIView

from hyzmat.audit.services import record_sensitive_access
from hyzmat.geo.http import (
    IDEMPOTENCY_KEY,
    IF_MATCH,
    PAGE_PARAMS,
    collection_response,
    command_key,
    versioned_response,
)
from hyzmat.jobs.http import job_version
from hyzmat.orders.api_http import validated

from . import sanctions
from .access_reason import AccessPurposeSerializer, get_access_reason
from .authentication import require_recent_mfa
from .sanction_serializers import (
    AdminRestrictionAppealItemSerializer,
    AdminRestrictionAppealPageSerializer,
    AdminRestrictionAppealSerializer,
    AdminRestrictionPageSerializer,
    AdminRestrictionSerializer,
    RestrictionAppealDecisionSerializer,
    RestrictionAppealPageSerializer,
    RestrictionAppealSerializer,
    RestrictionAppealSubmitSerializer,
    RestrictionIssueSerializer,
    RestrictionPageSerializer,
    RestrictionRevokeSerializer,
    RestrictionSerializer,
)
from .views import CSRF, ERROR, AdminView

ETAG = OpenApiParameter("ETag", str, OpenApiParameter.HEADER, response=[200, 201], required=True)
MUTATION_HEADERS = [IDEMPOTENCY_KEY, IF_MATCH, ETAG]
CASE_VERSION = OpenApiParameter(
    "If-Match",
    str,
    OpenApiParameter.HEADER,
    required=True,
    description="Quoted version of the dispute case from its admin detail response.",
)
APPEAL_ACCESS_REASON = OpenApiParameter(
    "X-Access-Reason",
    str,
    OpenApiParameter.HEADER,
    required=True,
    description="Operational reason for accessing the appeal statement, up to 500 characters.",
)
READ_ERRORS = {400: ERROR, 401: ERROR, 403: ERROR, 404: ERROR}
COMMAND_ERRORS = {**READ_ERRORS, 409: ERROR, 412: ERROR, 428: ERROR}


def _command_args(request):
    return {"key": str(command_key(request)), "expected_version": job_version(request)}


def _versioned(serializer, obj, *, created=False):
    return versioned_response(serializer(obj).data, obj.version, status=201 if created else 200)


class RestrictionsView(APIView):
    @extend_schema(
        operation_id="restrictionsList",
        tags=["restrictions"],
        parameters=PAGE_PARAMS,
        responses={200: RestrictionPageSerializer, **READ_ERRORS},
    )
    def get(self, request):
        return collection_response(
            request, sanctions.own_restrictions(request.user), RestrictionSerializer
        )


class RestrictionView(APIView):
    @extend_schema(
        operation_id="restrictionsRetrieve",
        tags=["restrictions"],
        parameters=[ETAG],
        responses={200: RestrictionSerializer, **READ_ERRORS},
    )
    def get(self, request, restriction_id):
        restriction = get_object_or_404(sanctions.own_restrictions(request.user), pk=restriction_id)
        return _versioned(RestrictionSerializer, restriction)

    @extend_schema(
        operation_id="restrictionAppealsSubmit",
        tags=["restrictions"],
        parameters=MUTATION_HEADERS,
        request=RestrictionAppealSubmitSerializer,
        responses={
            200: RestrictionAppealSerializer,
            201: RestrictionAppealSerializer,
            **COMMAND_ERRORS,
        },
    )
    def post(self, request, restriction_id):
        data = validated(RestrictionAppealSubmitSerializer, request)
        appeal, created = sanctions.submit_appeal(
            request, restriction_id, **_command_args(request), **data
        )
        return _versioned(RestrictionAppealSerializer, appeal, created=created)


class RestrictionAppealsView(APIView):
    @extend_schema(
        operation_id="restrictionAppealsList",
        tags=["restrictions"],
        parameters=PAGE_PARAMS,
        responses={200: RestrictionAppealPageSerializer, **READ_ERRORS},
    )
    def get(self, request):
        return collection_response(
            request, sanctions.own_appeals(request.user), RestrictionAppealSerializer
        )


class RestrictionAppealView(APIView):
    @extend_schema(
        operation_id="restrictionAppealsRetrieve",
        tags=["restrictions"],
        parameters=[ETAG],
        responses={200: RestrictionAppealSerializer, **READ_ERRORS},
    )
    def get(self, request, appeal_id):
        appeal = get_object_or_404(sanctions.own_appeals(request.user), pk=appeal_id)
        return _versioned(RestrictionAppealSerializer, appeal)


class AdminRestrictionsView(AdminView):
    @extend_schema(
        operation_id="adminRestrictionsList",
        tags=["admin-restrictions"],
        parameters=PAGE_PARAMS,
        responses={200: AdminRestrictionPageSerializer, **READ_ERRORS},
    )
    def get(self, request):
        return collection_response(
            request, sanctions.admin_restrictions(request.user), AdminRestrictionSerializer
        )

    @extend_schema(
        operation_id="adminRestrictionsIssue",
        tags=["admin-restrictions"],
        parameters=[CSRF, IDEMPOTENCY_KEY, CASE_VERSION, ETAG],
        request=RestrictionIssueSerializer,
        responses={
            200: AdminRestrictionSerializer,
            201: AdminRestrictionSerializer,
            **COMMAND_ERRORS,
        },
    )
    def post(self, request):
        require_recent_mfa(request)
        restriction, created = sanctions.issue_restriction(
            request, data=validated(RestrictionIssueSerializer, request), **_command_args(request)
        )
        return _versioned(AdminRestrictionSerializer, restriction, created=created)


class AdminRestrictionView(AdminView):
    @extend_schema(
        operation_id="adminRestrictionsRetrieve",
        tags=["admin-restrictions"],
        parameters=[ETAG],
        responses={200: AdminRestrictionSerializer, **READ_ERRORS},
    )
    def get(self, request, restriction_id):
        restriction = get_object_or_404(
            sanctions.admin_restrictions(request.user), pk=restriction_id
        )
        return _versioned(AdminRestrictionSerializer, restriction)


class AdminRestrictionRevokeView(AdminView):
    @extend_schema(
        operation_id="adminRestrictionsRevoke",
        tags=["admin-restrictions"],
        parameters=[CSRF, *MUTATION_HEADERS],
        request=RestrictionRevokeSerializer,
        responses={200: AdminRestrictionSerializer, **COMMAND_ERRORS},
    )
    def post(self, request, restriction_id):
        require_recent_mfa(request)
        data = validated(RestrictionRevokeSerializer, request)
        restriction = sanctions.revoke_restriction(
            request, restriction_id, **_command_args(request), **data
        )
        return _versioned(AdminRestrictionSerializer, restriction)


class AdminRestrictionAppealsView(AdminView):
    @extend_schema(
        operation_id="adminRestrictionAppealsList",
        tags=["admin-restrictions"],
        parameters=PAGE_PARAMS,
        responses={200: AdminRestrictionAppealPageSerializer, **READ_ERRORS},
    )
    def get(self, request):
        return collection_response(
            request,
            sanctions.reviewable_appeals(request.user),
            AdminRestrictionAppealItemSerializer,
        )


def _read_appeal(request, appeal_id):
    require_recent_mfa(request)
    reason = get_access_reason(request)
    appeal = get_object_or_404(
        sanctions.reviewable_appeals(request.user).select_related("restriction__case__dispute"),
        pk=appeal_id,
    )
    record_sensitive_access(
        request,
        "access.restriction_appeal.read",
        "Appeal",
        appeal.pk,
        reason=reason,
        case_id=appeal.restriction.case.dispute.pk,
    )
    response = _versioned(AdminRestrictionAppealSerializer, appeal)
    response["Cache-Control"] = "no-store"
    return response


class AdminRestrictionAppealView(AdminView):
    @extend_schema(
        operation_id="adminRestrictionAppealsRetrieve",
        tags=["admin-restrictions"],
        parameters=[ETAG, APPEAL_ACCESS_REASON],
        responses={200: AdminRestrictionAppealSerializer, **READ_ERRORS},
    )
    def get(self, request, appeal_id):
        return _read_appeal(request, appeal_id)

    @extend_schema(
        operation_id="adminRestrictionAppealsDecide",
        tags=["admin-restrictions"],
        parameters=[CSRF, *MUTATION_HEADERS],
        request=RestrictionAppealDecisionSerializer,
        responses={200: AdminRestrictionAppealSerializer, **COMMAND_ERRORS},
    )
    def post(self, request, appeal_id):
        require_recent_mfa(request)
        data = validated(RestrictionAppealDecisionSerializer, request)
        appeal = sanctions.decide_appeal(request, appeal_id, **_command_args(request), **data)
        return _versioned(AdminRestrictionAppealSerializer, appeal)


class AdminRestrictionAppealReadView(AdminView):
    @extend_schema(
        operation_id="readAdminRestrictionAppealWithReason",
        tags=["admin-restrictions"],
        parameters=[ETAG, CSRF],
        request=AccessPurposeSerializer,
        responses={200: AdminRestrictionAppealSerializer, **READ_ERRORS},
    )
    def post(self, request, appeal_id):
        return _read_appeal(request, appeal_id)
