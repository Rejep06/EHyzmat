from django.utils.http import parse_etags
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from .admin_scope import access_revision, access_snapshot
from .authorization import has_permission
from .models import Action, RestrictionKind, Role, Sanction
from .views import ERROR, AdminView

REVISION_HEADER = OpenApiParameter(
    "ETag",
    str,
    OpenApiParameter.HEADER,
    response=[200, 304],
    description="Access snapshot revision.",
)
CONDITIONAL_HEADER = OpenApiParameter(
    "If-None-Match",
    str,
    OpenApiParameter.HEADER,
    description="Previous ETag. An unchanged snapshot returns 304.",
)


class AccessRuleScope(serializers.Serializer):
    region_id = serializers.UUIDField(allow_null=True)
    category_id = serializers.UUIDField(allow_null=True)
    valid_from = serializers.DateTimeField()
    valid_until = serializers.DateTimeField(allow_null=True)


class EffectiveGrant(AccessRuleScope):
    grant_id = serializers.UUIDField()
    role = serializers.ChoiceField(choices=Role.choices)
    actions = serializers.ListField(child=serializers.CharField())


class EffectiveRestriction(AccessRuleScope):
    restriction_id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=RestrictionKind)
    action = serializers.CharField(allow_null=True)
    sanction = serializers.ChoiceField(choices=Sanction, allow_null=True)
    jobs_scope = serializers.BooleanField()


class EffectiveAccess(serializers.Serializer):
    access_revision = serializers.CharField()
    rules = EffectiveGrant(many=True)
    restrictions = EffectiveRestriction(many=True)


class AccessCheckQuery(serializers.Serializer):
    action = serializers.ChoiceField(choices=Action)
    region_id = serializers.UUIDField(required=False)
    category_id = serializers.UUIDField(required=False)


class AccessCheckResult(serializers.Serializer):
    access_revision = serializers.CharField()
    allowed = serializers.BooleanField()


class EffectiveAccessView(AdminView):
    @extend_schema(
        operation_id="adminGetEffectiveAccess",
        tags=["admin-access"],
        parameters=[CONDITIONAL_HEADER, REVISION_HEADER],
        responses={
            200: EffectiveAccess,
            304: OpenApiResponse(description="Access unchanged"),
            401: ERROR,
        },
    )
    def get(self, request):
        snapshot = access_snapshot(request.user)
        etag = f'"{snapshot["access_revision"]}"'
        headers = {"ETag": etag, "Cache-Control": "private, no-cache", "Vary": "Cookie"}
        candidates = parse_etags(request.headers.get("If-None-Match", ""))
        if "*" in candidates or any(
            candidate.removeprefix("W/") == etag for candidate in candidates
        ):
            return Response(status=304, headers=headers)
        return Response(EffectiveAccess(snapshot).data, headers=headers)


class AccessCheckView(AdminView):
    @extend_schema(
        operation_id="adminCheckEffectiveAccess",
        tags=["admin-access"],
        parameters=[AccessCheckQuery],
        responses={200: AccessCheckResult, 400: ERROR, 401: ERROR},
        description="Checks only current grants and restrictions for a supplied scope, "
        "without resolving region, category, or any object identifiers.",
    )
    def get(self, request):
        query = AccessCheckQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        response = {
            "access_revision": access_revision(request.user),
            "allowed": has_permission(request.user, **query.validated_data),
        }
        return Response(AccessCheckResult(response).data, headers={"Cache-Control": "no-store"})
