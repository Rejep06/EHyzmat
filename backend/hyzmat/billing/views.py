from uuid import UUID

from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.access_control.authentication import require_recent_mfa
from hyzmat.access_control.authorization import require_permission
from hyzmat.access_control.models import Action, Role
from hyzmat.access_control.views import ERROR, AdminView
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

from . import entitlements, policy
from .commands import execute
from .models import (
    CONFIG_ID,
    BillingPolicyVersion,
    JobBoardPolicyVersion,
    ManualAccessGrant,
    MigrationGraceGrant,
    PlanCode,
    PlanVersion,
    PolicyState,
    TrialGrant,
)
from .serializers import (
    AdminManualGrantDetails,
    AdminManualGrantPage,
    AdminPlanVersion,
    AdminPlanVersionPage,
    BillingConfigurationDetails,
    BillingConfigurationInput,
    BillingPolicyDetails,
    BillingPolicyInput,
    BillingPolicyPage,
    CommandReceipt,
    JobBoardPolicyDetails,
    ManualGrantDetails,
    ManualGrantInput,
    ManualGrantPage,
    PaidPeriod,
    PaidPeriodPage,
    PlanApprovalInput,
    PlanVersionInput,
    PolicyScheduleInput,
    PublicPlanPage,
    ReasonInput,
    SubscriptionOverview,
)

CONFIGURE = "billing.configure"
GRANTS_MANAGE = "billing.grants.manage"
MOBILE = ["subscriptions"]
ADMIN = ["admin-billing"]
ETAG = OpenApiParameter("ETag", str, OpenApiParameter.HEADER, response=[200, 201], required=True)
VERSIONED = [IDEMPOTENCY_KEY, IF_MATCH, ETAG]
CREATE = [IDEMPOTENCY_KEY, ETAG]
READ_ERRORS = {400: ERROR, 401: ERROR, 403: ERROR, 404: ERROR}
COMMAND_ERRORS = {**READ_ERRORS, 409: ERROR, 412: ERROR, 428: ERROR, 503: ERROR}


def _command(request, operation, data, apply, *, created=False):
    object_id, version, replayed = execute(request, operation, command_key(request), data, apply)
    receipt = CommandReceipt(
        {"object_id": object_id, "version": version, "replayed": replayed}
    ).data
    return versioned_response(receipt, version, status=201 if created and not replayed else 200)


def _versioned(serializer, value):
    return versioned_response(serializer(value).data, value.version)


def _correlation(request):
    value = getattr(request, "request_id", None)
    return UUID(str(value)) if value else None


class PublicPlans(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()

    @extend_schema(
        operation_id="listSubscriptionPlans", tags=MOBILE, responses={200: PublicPlanPage}
    )
    def get(self, request):
        return Response(
            PublicPlanPage({"results": policy.visible_plans(), "next_cursor": None}).data
        )


class OwnSubscriptions(APIView):
    @extend_schema(
        operation_id="listMySubscriptionPeriods",
        tags=MOBILE,
        parameters=PAGE_PARAMS,
        responses={200: PaidPeriodPage, **READ_ERRORS},
    )
    def get(self, request):
        rows = entitlements.paid_periods().filter(user=request.user).select_related("plan_version")
        return collection_response(request, rows, PaidPeriod)


class OwnManualGrants(APIView):
    @extend_schema(
        operation_id="listMyManualSubscriptionGrants",
        tags=MOBILE,
        parameters=PAGE_PARAMS,
        responses={200: ManualGrantPage, **READ_ERRORS},
    )
    def get(self, request):
        rows = ManualAccessGrant.objects.filter(entitlement__user=request.user)
        return collection_response(request, rows.select_related("entitlement"), ManualGrantDetails)


class OwnSubscriptionOverview(APIView):
    @extend_schema(
        operation_id="getMySubscriptionOverview",
        tags=MOBILE,
        responses={200: SubscriptionOverview, **READ_ERRORS},
    )
    def get(self, request):
        actor = request.user
        scheduled = (
            BillingPolicyVersion.objects.filter(
                state=PolicyState.SCHEDULED,
                executor_paid_access_enforced=True,
                transitionnotice__user=actor,
            )
            .values_list("scheduled_for", flat=True)
            .first()
        )
        return Response(
            SubscriptionOverview(
                {
                    "trial": TrialGrant.objects.filter(user=actor).first(),
                    "migration_grace": MigrationGraceGrant.objects.filter(user=actor).first(),
                    "scheduled_enforcement_at": scheduled,
                    "client_pro_access": entitlements.has_pro_access(actor, PlanCode.CLIENT_PRO),
                    "executor_pro_access": entitlements.has_pro_access(
                        actor, PlanCode.EXECUTOR_PRO
                    ),
                }
            ).data,
            headers={"Cache-Control": "private, no-store"},
        )


class OwnerBillingView(AdminView):
    permission = CONFIGURE

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        require_permission(request.user, self.permission, roles=(Role.SUPER_ADMIN,))
        require_recent_mfa(request)


class AdminBillingConfiguration(OwnerBillingView):
    @extend_schema(
        operation_id="getBillingConfiguration",
        tags=ADMIN,
        parameters=[ETAG],
        responses={200: BillingConfigurationDetails, **READ_ERRORS},
    )
    def get(self, request):
        return _versioned(BillingConfigurationDetails, policy.configuration())

    @extend_schema(
        operation_id="updateBillingConfiguration",
        tags=ADMIN,
        parameters=VERSIONED,
        request=BillingConfigurationInput,
        responses={200: CommandReceipt, **COMMAND_ERRORS},
    )
    def patch(self, request):
        data = validated(BillingConfigurationInput, request)
        expected = job_version(request)
        return _command(
            request,
            "billing.configuration.update",
            {**data, "expected": expected},
            lambda: policy.update_configuration(
                expected_version=expected, changes={k: v for k, v in data.items() if k != "reason"}
            ),
        )


class ActivateFreeMode(OwnerBillingView):
    permission = Action.FREE_MODE_ACTIVATE

    @extend_schema(
        operation_id="activatePlatformFreeMode",
        tags=ADMIN,
        parameters=VERSIONED,
        request=ReasonInput,
        responses={200: CommandReceipt, **COMMAND_ERRORS},
    )
    def post(self, request):
        data = validated(ReasonInput, request)
        expected = job_version(request)
        return _command(
            request,
            Action.FREE_MODE_ACTIVATE,
            {**data, "expected": expected},
            lambda: policy.activate_free_mode(expected_version=expected),
        )


class AdminJobBoardPolicy(OwnerBillingView):
    @extend_schema(
        operation_id="getJobBoardMonetizationPolicy",
        tags=ADMIN,
        responses={200: JobBoardPolicyDetails, **READ_ERRORS},
    )
    def get(self, request):
        row = JobBoardPolicyVersion.objects.filter(pk=CONFIG_ID).first() or JobBoardPolicyVersion()
        return Response(JobBoardPolicyDetails(row).data)


class AdminPlanVersions(OwnerBillingView):
    @extend_schema(
        operation_id="listAdminPlanVersions",
        tags=ADMIN,
        parameters=PAGE_PARAMS,
        responses={200: AdminPlanVersionPage, **READ_ERRORS},
    )
    def get(self, request):
        return collection_response(request, PlanVersion.objects.all(), AdminPlanVersion)

    @extend_schema(
        operation_id="createAdminPlanVersion",
        tags=ADMIN,
        parameters=CREATE,
        request=PlanVersionInput,
        responses={200: CommandReceipt, 201: CommandReceipt, **COMMAND_ERRORS},
    )
    def post(self, request):
        data = validated(PlanVersionInput, request)
        return _command(
            request,
            "billing.plan.create",
            data,
            lambda: policy.create_plan_version(
                plan_code=data["plan_code"],
                price_minor=data["price_minor"],
                duration_days=data["duration_days"],
            ),
            created=True,
        )


class AdminPlanVersionDetail(OwnerBillingView):
    @extend_schema(
        operation_id="getAdminPlanVersion",
        tags=ADMIN,
        parameters=[ETAG],
        responses={200: AdminPlanVersion, **READ_ERRORS},
    )
    def get(self, request, version_id):
        return _versioned(AdminPlanVersion, get_object_or_404(PlanVersion, pk=version_id))


class ApprovePlanVersion(OwnerBillingView):
    @extend_schema(
        operation_id="approveAdminPlanVersion",
        tags=ADMIN,
        parameters=VERSIONED,
        request=PlanApprovalInput,
        responses={200: CommandReceipt, **COMMAND_ERRORS},
    )
    def post(self, request, version_id):
        data = validated(PlanApprovalInput, request)
        expected = job_version(request)
        return _command(
            request,
            "billing.plan.approve",
            {**data, "id": version_id, "expected": expected},
            lambda: policy.approve_plan_version(
                request.user,
                version_id,
                expected_version=expected,
                effective_at=data.get("effective_at"),
            ),
        )


class AdminBillingPolicies(OwnerBillingView):
    @extend_schema(
        operation_id="listAdminBillingPolicies",
        tags=ADMIN,
        parameters=PAGE_PARAMS,
        responses={200: BillingPolicyPage, **READ_ERRORS},
    )
    def get(self, request):
        return collection_response(
            request, BillingPolicyVersion.objects.all(), BillingPolicyDetails
        )

    @extend_schema(
        operation_id="createAdminBillingPolicy",
        tags=ADMIN,
        parameters=CREATE,
        request=BillingPolicyInput,
        responses={200: CommandReceipt, 201: CommandReceipt, **COMMAND_ERRORS},
    )
    def post(self, request):
        data = validated(BillingPolicyInput, request)
        return _command(
            request,
            "billing.policy.create",
            data,
            lambda: BillingPolicyVersion.objects.create(
                **{k: v for k, v in data.items() if k != "reason"}
            ),
            created=True,
        )


class AdminBillingPolicyDetail(OwnerBillingView):
    @extend_schema(
        operation_id="getAdminBillingPolicy",
        tags=ADMIN,
        parameters=[ETAG],
        responses={200: BillingPolicyDetails, **READ_ERRORS},
    )
    def get(self, request, policy_id):
        return _versioned(
            BillingPolicyDetails, get_object_or_404(BillingPolicyVersion, pk=policy_id)
        )


class PreviewBillingPolicy(OwnerBillingView):
    @extend_schema(
        operation_id="previewAdminBillingPolicy",
        tags=ADMIN,
        parameters=VERSIONED,
        request=ReasonInput,
        responses={200: CommandReceipt, **COMMAND_ERRORS},
    )
    def post(self, request, policy_id):
        data = validated(ReasonInput, request)
        expected = job_version(request)
        return _command(
            request,
            "billing.policy.preview",
            {**data, "id": policy_id, "expected": expected},
            lambda: policy.preview(policy_id, expected_version=expected),
        )


class ScheduleBillingPolicy(OwnerBillingView):
    @extend_schema(
        operation_id="scheduleAdminBillingPolicy",
        tags=ADMIN,
        parameters=VERSIONED,
        request=PolicyScheduleInput,
        responses={200: CommandReceipt, **COMMAND_ERRORS},
    )
    def post(self, request, policy_id):
        data = validated(PolicyScheduleInput, request)
        expected = job_version(request)
        return _command(
            request,
            "billing.policy.schedule",
            {**data, "id": policy_id, "expected": expected},
            lambda: policy.schedule(
                request.user,
                policy_id,
                expected_version=expected,
                scheduled_for=data["scheduled_for"],
            ),
        )


class AdminManualGrants(OwnerBillingView):
    permission = GRANTS_MANAGE

    @extend_schema(
        operation_id="listAdminManualSubscriptionGrants",
        tags=ADMIN,
        parameters=PAGE_PARAMS,
        responses={200: AdminManualGrantPage, **READ_ERRORS},
    )
    def get(self, request):
        rows = ManualAccessGrant.objects.select_related("entitlement")
        return collection_response(request, rows, AdminManualGrantDetails)

    @extend_schema(
        operation_id="createAdminManualSubscriptionGrant",
        tags=ADMIN,
        parameters=CREATE,
        request=ManualGrantInput,
        responses={200: CommandReceipt, 201: CommandReceipt, **COMMAND_ERRORS},
    )
    def post(self, request):
        data = validated(ManualGrantInput, request)
        return _command(
            request,
            "billing.manual_grant.issue",
            data,
            lambda: entitlements.issue_manual_grant(
                request.user, **data, correlation_id=_correlation(request)
            ),
            created=True,
        )


class AdminManualGrantDetail(OwnerBillingView):
    permission = GRANTS_MANAGE

    @extend_schema(
        operation_id="getAdminManualSubscriptionGrant",
        tags=ADMIN,
        parameters=[ETAG],
        responses={200: AdminManualGrantDetails, **READ_ERRORS},
    )
    def get(self, request, grant_id):
        grant = get_object_or_404(
            ManualAccessGrant.objects.select_related("entitlement"), pk=grant_id
        )
        return _versioned(AdminManualGrantDetails, grant)


class RevokeManualGrant(OwnerBillingView):
    permission = GRANTS_MANAGE

    @extend_schema(
        operation_id="revokeAdminManualSubscriptionGrant",
        tags=ADMIN,
        parameters=VERSIONED,
        request=ReasonInput,
        responses={200: CommandReceipt, **COMMAND_ERRORS},
    )
    def post(self, request, grant_id):
        data = validated(ReasonInput, request)
        expected = job_version(request)
        grant = get_object_or_404(
            ManualAccessGrant.objects.select_related("entitlement"), pk=grant_id
        )
        return _command(
            request,
            "billing.manual_grant.revoke",
            {**data, "id": grant_id, "expected": expected},
            lambda: entitlements.revoke_manual_grant(
                request.user,
                grant=grant,
                expected_version=expected,
                correlation_id=_correlation(request),
            ),
        )
