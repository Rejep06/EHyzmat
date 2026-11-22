from django.db import IntegrityError, transaction
from django.db.models import Max
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

from hyzmat.access_control.admin_scope import paginate_admin, require_scoped_action
from hyzmat.access_control.authentication import AdminSessionAuthentication
from hyzmat.access_control.authorization import require_permission, scoped_queryset
from hyzmat.audit.services import record_admin_action
from hyzmat.core.errors import DomainError
from hyzmat.core.views import ErrorEnvelopeSerializer
from hyzmat.geo.http import (
    IDEMPOTENCY_KEY,
    IF_MATCH,
    PAGE_PARAMS,
    check_version,
    collection_response,
    command_key,
    versioned_response,
)
from hyzmat.geo.models import City, Region

from . import services
from .models import (
    Category,
    CategoryAvailability,
    CategoryGroup,
    CategoryProposal,
    ProposalStatus,
)
from .serializers import (
    AdminCategoryPageSerializer,
    AdminCategorySerializer,
    AdminGroupPageSerializer,
    AdminGroupSerializer,
    AdminProposalReviewSerializer,
    AdminProposalStepInputSerializer,
    CategoryAvailabilityInputSerializer,
    CategoryAvailabilityScopeSerializer,
    CategoryAvailabilityStateSerializer,
    CategoryFilter,
    CategoryPageSerializer,
    CategoryPublicationPreviewSerializer,
    CategoryPublicationSerializer,
    ProposalInputSerializer,
    ProposalPageSerializer,
    ProposalSerializer,
    ProposalStepInputSerializer,
    ProposalStepSerializer,
    PublicCategorySerializer,
    PublicGroupPageSerializer,
    PublicGroupSerializer,
    RequirementPageSerializer,
    RequirementSerializer,
    WorkflowConfigPageSerializer,
    WorkflowConfigSerializer,
    public_proposal_input,
)

PUBLIC_ERRORS = {400: ErrorEnvelopeSerializer}
AUTH_ERRORS = {**PUBLIC_ERRORS, 401: ErrorEnvelopeSerializer, 403: ErrorEnvelopeSerializer}
OBJECT_ERRORS = {**AUTH_ERRORS, 404: ErrorEnvelopeSerializer}
WRITE_ERRORS = {**OBJECT_ERRORS, 409: ErrorEnvelopeSerializer, 412: ErrorEnvelopeSerializer}
MANAGE = "catalog.categories.manage"
REVIEW = "catalog.proposals.review"
ETAG = OpenApiParameter(
    "ETag",
    str,
    OpenApiParameter.HEADER,
    response=[200, 201],
    description="Quoted resource version.",
)


class CategoryListView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(
        operation_id="listCategories",
        tags=["catalog"],
        parameters=[
            *PAGE_PARAMS,
            CategoryFilter,
            OpenApiParameter("Accept-Language", str, OpenApiParameter.HEADER),
        ],
        responses={200: CategoryPageSerializer, **PUBLIC_ERRORS},
    )
    def get(self, request):
        params = CategoryFilter(data=request.query_params)
        params.is_valid(raise_exception=True)
        categories = services.available_categories(**params.validated_data)
        return collection_response(
            request, categories.select_related("group", "current_config"), PublicCategorySerializer
        )


class CategoryGroupListView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(
        operation_id="listCategoryGroups",
        tags=["catalog"],
        parameters=[
            *PAGE_PARAMS,
            OpenApiParameter("Accept-Language", str, OpenApiParameter.HEADER),
        ],
        responses={200: PublicGroupPageSerializer, **PUBLIC_ERRORS},
    )
    def get(self, request):
        return collection_response(
            request, CategoryGroup.objects.filter(is_published=True), PublicGroupSerializer
        )


class ProposalListView(APIView):
    @extend_schema(
        operation_id="listMyCategoryProposals",
        tags=["catalog-proposals"],
        parameters=PAGE_PARAMS,
        responses={200: ProposalPageSerializer, **AUTH_ERRORS},
    )
    def get(self, request):
        return collection_response(
            request, CategoryProposal.objects.filter(owner=request.user), ProposalSerializer
        )

    @extend_schema(
        operation_id="createCategoryProposal",
        tags=["catalog-proposals"],
        parameters=[IDEMPOTENCY_KEY, ETAG],
        request=ProposalInputSerializer,
        responses={201: ProposalSerializer, 409: ErrorEnvelopeSerializer, **AUTH_ERRORS},
    )
    def post(self, request):
        key = command_key(request)
        serializer = public_proposal_input(request)
        serializer.is_valid(raise_exception=True)
        proposal = services.create_proposal(
            request.user,
            key=key,
            values=serializer.validated_data,
        )
        return versioned_response(ProposalSerializer(proposal).data, proposal.version, status=201)


class ProposalDetailView(APIView):
    @extend_schema(
        operation_id="getMyCategoryProposal",
        tags=["catalog-proposals"],
        parameters=[ETAG],
        responses={200: ProposalSerializer, **OBJECT_ERRORS},
    )
    def get(self, request, pk):
        proposal = get_object_or_404(CategoryProposal, pk=pk, owner=request.user)
        return versioned_response(ProposalSerializer(proposal).data, proposal.version)

    @extend_schema(
        operation_id="updateMyCategoryProposal",
        tags=["catalog-proposals"],
        parameters=[IF_MATCH, ETAG],
        request=ProposalInputSerializer,
        responses={200: ProposalSerializer, **WRITE_ERRORS},
    )
    @transaction.atomic
    def patch(self, request, pk):
        proposal = get_object_or_404(
            CategoryProposal.objects.select_for_update(), pk=pk, owner=request.user
        )
        check_version(request, proposal.version)
        if proposal.status not in {ProposalStatus.DRAFT, ProposalStatus.NEEDS_INFORMATION}:
            raise DomainError(
                "INVALID_TRANSITION", "Заявка сейчас недоступна для правок.", status_code=409
            )
        serializer = public_proposal_input(request, instance=proposal, partial=True)
        serializer.is_valid(raise_exception=True)
        proposal = serializer.save(version=proposal.version + 1)
        return versioned_response(ProposalSerializer(proposal).data, proposal.version)


class ProposalSubmitView(APIView):
    @extend_schema(
        operation_id="submitCategoryProposal",
        tags=["catalog-proposals"],
        parameters=[IDEMPOTENCY_KEY, IF_MATCH, ETAG],
        request=ProposalStepInputSerializer,
        responses={200: ProposalStepSerializer, **WRITE_ERRORS},
    )
    def post(self, request, pk):
        proposal = get_object_or_404(CategoryProposal, pk=pk, owner=request.user)
        serializer = ProposalStepInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        step = services.transition_proposal(
            proposal,
            actor=request.user,
            key=command_key(request),
            target=ProposalStatus.SUBMITTED,
            reason=serializer.validated_data["reason"],
            verify_version=lambda version: check_version(request, version),
        )
        return versioned_response(ProposalStepSerializer(step).data, step.version)


class CatalogAdminView(APIView):
    authentication_classes = (AdminSessionAuthentication,)


def _moderated_proposals(user):
    return scoped_queryset(
        CategoryProposal.objects.all(),
        user,
        REVIEW,
        region_field="region_id",
        category_field="parent_category_id",
    )


class AdminProposalListView(CatalogAdminView):
    @extend_schema(
        operation_id="adminListCategoryProposals",
        tags=["admin-catalog"],
        parameters=PAGE_PARAMS,
        responses={200: ProposalPageSerializer, **AUTH_ERRORS},
    )
    def get(self, request):
        proposals = _moderated_proposals(request.user).exclude(status=ProposalStatus.DRAFT)
        return collection_response(request, proposals, ProposalSerializer)


class AdminProposalDetailView(CatalogAdminView):
    @extend_schema(
        operation_id="adminGetCategoryProposal",
        tags=["admin-catalog"],
        parameters=[ETAG],
        responses={200: ProposalSerializer, **OBJECT_ERRORS},
    )
    def get(self, request, pk):
        proposals = _moderated_proposals(request.user).exclude(status=ProposalStatus.DRAFT)
        proposal = get_object_or_404(proposals, pk=pk)
        return versioned_response(ProposalSerializer(proposal).data, proposal.version)


class AdminProposalReviewView(CatalogAdminView):
    @extend_schema(
        operation_id="adminGetCategoryProposalReview",
        tags=["admin-catalog"],
        parameters=[*PAGE_PARAMS, ETAG],
        responses={200: AdminProposalReviewSerializer, **OBJECT_ERRORS},
    )
    def get(self, request, pk):
        require_scoped_action(request.user, REVIEW)
        proposal = get_object_or_404(
            _moderated_proposals(request.user).exclude(status=ProposalStatus.DRAFT), pk=pk
        )
        actions = sorted(services.ADMIN_TRANSITIONS.get(proposal.status, ()))
        if proposal.owner_id == request.user.pk:
            blocker = "OWN_PROPOSAL"
        elif proposal.reviewer_id not in {None, request.user.pk}:
            blocker = "ASSIGNED_TO_ANOTHER"
        else:
            blocker = None if actions else "INVALID_TRANSITION"
        history, cursor = paginate_admin(
            request, proposal.transitions.all(), ordering=("-version", "-id"), default_limit=25
        )
        body = {
            "version": proposal.version,
            "available_actions": [] if blocker else actions,
            "action_blocker": blocker,
            "history": history,
            "next_cursor": cursor,
        }
        return versioned_response(AdminProposalReviewSerializer(body).data, proposal.version)


class AdminProposalTransitionView(CatalogAdminView):
    @extend_schema(
        operation_id="adminTransitionCategoryProposal",
        tags=["admin-catalog"],
        parameters=[IDEMPOTENCY_KEY, IF_MATCH, ETAG],
        request=AdminProposalStepInputSerializer,
        responses={200: ProposalStepSerializer, **WRITE_ERRORS},
    )
    @transaction.atomic
    def post(self, request, pk):
        proposals = (
            _moderated_proposals(request.user).exclude(status=ProposalStatus.DRAFT).values("pk")
        )
        proposal = get_object_or_404(
            CategoryProposal.objects.select_for_update().filter(pk__in=proposals), pk=pk
        )
        if not _moderated_proposals(request.user).filter(pk=proposal.pk).exists():
            raise DomainError("NOT_FOUND", "Заявка не найдена.", status_code=404)
        if proposal.owner_id == request.user.pk:
            raise DomainError(
                "FORBIDDEN_SCOPE", "Рассмотрение своей заявки запрещено.", status_code=403
            )
        serializer = AdminProposalStepInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        step = services.transition_proposal(
            proposal,
            actor=request.user,
            key=command_key(request),
            target=serializer.validated_data["to_status"],
            reason=serializer.validated_data["reason"],
            verify_version=lambda version: check_version(request, version),
            admin=True,
            on_transition=lambda: record_admin_action(
                request,
                REVIEW,
                "catalog.categoryproposal",
                proposal.pk,
                serializer.validated_data["reason"],
            ),
        )
        return versioned_response(ProposalStepSerializer(step).data, step.version)


def _managed_categories(user):
    return scoped_queryset(Category.objects.all(), user, MANAGE, category_field="pk")


def _locked_category(request, pk):
    scoped = _managed_categories(request.user).values("pk")
    return get_object_or_404(Category.objects.select_for_update().filter(pk__in=scoped), pk=pk)


def _category_response(category, *, status=200):
    return versioned_response(
        AdminCategorySerializer(category).data, category.version, status=status
    )


def _save_with_conflict(serializer, **kwargs):
    try:
        with transaction.atomic():
            return serializer.save(**kwargs)
    except IntegrityError:
        raise DomainError("CONFLICT", "Код уже используется.", status_code=409) from None


class AdminGroupListView(CatalogAdminView):
    @extend_schema(
        operation_id="adminListCategoryGroups",
        tags=["admin-catalog"],
        parameters=PAGE_PARAMS,
        responses={200: AdminGroupPageSerializer, **AUTH_ERRORS},
    )
    def get(self, request):
        require_permission(request.user, MANAGE)
        return collection_response(request, CategoryGroup.objects.all(), AdminGroupSerializer)

    @extend_schema(
        operation_id="adminCreateCategoryGroup",
        tags=["admin-catalog"],
        request=AdminGroupSerializer,
        responses={201: AdminGroupSerializer, 409: ErrorEnvelopeSerializer, **AUTH_ERRORS},
    )
    @transaction.atomic
    def post(self, request):
        require_permission(request.user, MANAGE)
        serializer = AdminGroupSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        group = _save_with_conflict(serializer)
        record_admin_action(request, "catalog.groups.create", "catalog.categorygroup", group.pk)
        return versioned_response(serializer.data, group.version, status=201)


class AdminGroupDetailView(CatalogAdminView):
    @extend_schema(
        operation_id="adminGetCategoryGroup",
        tags=["admin-catalog"],
        parameters=[ETAG],
        responses={200: AdminGroupSerializer, **OBJECT_ERRORS},
    )
    def get(self, request, pk):
        require_permission(request.user, MANAGE)
        group = get_object_or_404(CategoryGroup, pk=pk)
        return versioned_response(AdminGroupSerializer(group).data, group.version)

    @extend_schema(
        operation_id="adminUpdateCategoryGroup",
        tags=["admin-catalog"],
        parameters=[IF_MATCH, ETAG],
        request=AdminGroupSerializer,
        responses={200: AdminGroupSerializer, **WRITE_ERRORS},
    )
    @transaction.atomic
    def patch(self, request, pk):
        require_permission(request.user, MANAGE)
        group = get_object_or_404(CategoryGroup.objects.select_for_update(), pk=pk)
        check_version(request, group.version)
        serializer = AdminGroupSerializer(group, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        group = _save_with_conflict(serializer, version=group.version + 1)
        record_admin_action(request, "catalog.groups.update", "catalog.categorygroup", group.pk)
        return versioned_response(serializer.data, group.version)


class AdminCategoryListView(CatalogAdminView):
    @extend_schema(
        operation_id="adminListCategories",
        tags=["admin-catalog"],
        parameters=PAGE_PARAMS,
        responses={200: AdminCategoryPageSerializer, **AUTH_ERRORS},
    )
    def get(self, request):
        return collection_response(
            request, _managed_categories(request.user), AdminCategorySerializer
        )

    @extend_schema(
        operation_id="adminCreateCategory",
        tags=["admin-catalog"],
        parameters=[ETAG],
        request=AdminCategorySerializer,
        responses={201: AdminCategorySerializer, 409: ErrorEnvelopeSerializer, **AUTH_ERRORS},
    )
    @transaction.atomic
    def post(self, request):
        require_permission(request.user, MANAGE)
        serializer = AdminCategorySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        category = _save_with_conflict(serializer)
        record_admin_action(request, "catalog.categories.create", "catalog.category", category.pk)
        return _category_response(category, status=201)


class AdminCategoryDetailView(CatalogAdminView):
    @extend_schema(
        operation_id="adminGetCategory",
        tags=["admin-catalog"],
        parameters=[ETAG],
        responses={200: AdminCategorySerializer, **OBJECT_ERRORS},
    )
    def get(self, request, pk):
        return _category_response(get_object_or_404(_managed_categories(request.user), pk=pk))

    @extend_schema(
        operation_id="adminUpdateCategory",
        tags=["admin-catalog"],
        parameters=[IF_MATCH, ETAG],
        request=AdminCategorySerializer,
        responses={200: AdminCategorySerializer, **WRITE_ERRORS},
    )
    @transaction.atomic
    def patch(self, request, pk):
        category = _locked_category(request, pk)
        check_version(request, category.version)
        serializer = AdminCategorySerializer(category, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        category = _save_with_conflict(serializer, version=category.version + 1)
        record_admin_action(request, "catalog.categories.update", "catalog.category", category.pk)
        return _category_response(category)


class AdminCategoryConfigView(CatalogAdminView):
    @extend_schema(
        operation_id="adminListCategoryPolicies",
        tags=["admin-catalog"],
        parameters=PAGE_PARAMS,
        responses={200: WorkflowConfigPageSerializer, **OBJECT_ERRORS},
    )
    def get(self, request, pk):
        category = get_object_or_404(_managed_categories(request.user), pk=pk)
        return collection_response(request, category.configs.all(), WorkflowConfigSerializer)

    @extend_schema(
        operation_id="adminCreateCategoryPolicy",
        tags=["admin-catalog"],
        parameters=[IF_MATCH, ETAG],
        request=WorkflowConfigSerializer,
        responses={201: AdminCategorySerializer, **WRITE_ERRORS},
    )
    @transaction.atomic
    def post(self, request, pk):
        category = _locked_category(request, pk)
        check_version(request, category.version)
        serializer = WorkflowConfigSerializer(data=request.data, context={"category": category})
        serializer.is_valid(raise_exception=True)
        current = category.configs.aggregate(max_version=Max("version"))["max_version"] or 0
        config = serializer.save(category=category, version=current + 1, created_by=request.user)
        category.current_config = config
        category.version += 1
        category.save(update_fields=["current_config", "version", "updated_at"])
        record_admin_action(request, "catalog.policies.create", "catalog.category", category.pk)
        return _category_response(category, status=201)


class AdminCategoryPublicationView(CatalogAdminView):
    @extend_schema(
        operation_id="adminSetCategoryPublication",
        tags=["admin-catalog"],
        parameters=[IF_MATCH, ETAG],
        request=CategoryPublicationSerializer,
        responses={200: AdminCategorySerializer, **WRITE_ERRORS},
    )
    @transaction.atomic
    def put(self, request, pk):
        category = _locked_category(request, pk)
        if not _managed_categories(request.user).filter(pk=category.pk).exists():
            raise DomainError("NOT_FOUND", "Категория не найдена.", status_code=404)
        check_version(request, category.version)
        serializer = CategoryPublicationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        target = serializer.validated_data["is_published"]
        if target:
            services.require_publishable(category)
        if category.is_published != target:
            category.is_published = target
            category.version += 1
            category.save(update_fields=["is_published", "version", "updated_at"])
            record_admin_action(
                request,
                "catalog.categories.publish" if target else "catalog.categories.hide",
                "catalog.category",
                category.pk,
            )
        return _category_response(category)


class AdminCategoryPublicationPreviewView(CatalogAdminView):
    @extend_schema(
        operation_id="adminPreviewCategoryPublication",
        tags=["admin-catalog"],
        parameters=[ETAG],
        description=(
            "Checks category-wide publication prerequisites without mutating state. "
            "Requires authority to manage the category across territories."
        ),
        responses={200: CategoryPublicationPreviewSerializer, **OBJECT_ERRORS},
    )
    def get(self, request, pk):
        require_scoped_action(request.user, MANAGE)
        category = get_object_or_404(
            _managed_categories(request.user).select_related("group", "parent", "current_config"),
            pk=pk,
        )
        blockers = services.publication_blockers(category)
        data = {
            "publishable": not blockers,
            "blockers": [{"code": code, "scope": "CATEGORY"} for code in blockers],
            "version": category.version,
        }
        return versioned_response(CategoryPublicationPreviewSerializer(data).data, category.version)


class AdminCategoryAvailabilityView(CatalogAdminView):
    def scoped_values(self, request, pk, serializer):
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        region_id, city_id = values["region_id"], values["city_id"]
        require_permission(request.user, MANAGE, region_id=region_id, category_id=pk)
        if not Region.objects.filter(pk=region_id).exists():
            raise DomainError("NOT_FOUND", "Территория не найдена.", status_code=404)
        if city_id and not City.objects.filter(pk=city_id, region_id=region_id).exists():
            raise DomainError("NOT_FOUND", "Город не найден в территории.", status_code=404)
        return values

    def state_response(self, category, scope, state):
        return versioned_response(
            CategoryAvailabilityStateSerializer(
                {
                    "region_id": scope["region_id"],
                    "city_id": scope["city_id"],
                    "category_version": category.version,
                    "is_enabled": state.is_enabled if state else None,
                }
            ).data,
            category.version,
        )

    @extend_schema(
        operation_id="adminGetCategoryAvailability",
        tags=["admin-catalog"],
        parameters=[CategoryAvailabilityScopeSerializer, ETAG],
        responses={200: CategoryAvailabilityStateSerializer, **OBJECT_ERRORS},
    )
    def get(self, request, pk):
        values = self.scoped_values(
            request, pk, CategoryAvailabilityScopeSerializer(data=request.query_params)
        )
        category = get_object_or_404(Category, pk=pk)
        state = category.availability.filter(**values).first()
        return self.state_response(category, values, state)

    @extend_schema(
        operation_id="adminSetCategoryAvailability",
        tags=["admin-catalog"],
        parameters=[IF_MATCH, ETAG],
        request=CategoryAvailabilityInputSerializer,
        responses={200: CategoryAvailabilityStateSerializer, **WRITE_ERRORS},
    )
    @transaction.atomic
    def put(self, request, pk):
        values = self.scoped_values(
            request, pk, CategoryAvailabilityInputSerializer(data=request.data)
        )
        category = get_object_or_404(Category.objects.select_for_update(), pk=pk)
        check_version(request, category.version)
        state, created = CategoryAvailability.objects.get_or_create(
            category=category,
            region_id=values["region_id"],
            city_id=values["city_id"],
            defaults={"is_enabled": values["is_enabled"]},
        )
        changed = state.is_enabled != values["is_enabled"]
        if changed:
            state.is_enabled = values["is_enabled"]
            state.save(update_fields=["is_enabled", "updated_at"])
        if changed or created:
            category.version += 1
            category.save(update_fields=["version", "updated_at"])
            record_admin_action(
                request,
                "catalog.availability.enable"
                if state.is_enabled
                else "catalog.availability.disable",
                "catalog.category",
                category.pk,
                f"region={values['region_id']}, city={values['city_id']}",
            )
        return self.state_response(category, values, state)


class AdminCategoryRequirementView(CatalogAdminView):
    @extend_schema(
        operation_id="adminListCategoryRequirements",
        tags=["admin-catalog"],
        parameters=PAGE_PARAMS,
        responses={200: RequirementPageSerializer, **OBJECT_ERRORS},
    )
    def get(self, request, pk):
        category = get_object_or_404(_managed_categories(request.user), pk=pk)
        return collection_response(request, category.requirements.all(), RequirementSerializer)

    @extend_schema(
        operation_id="adminReviseCategoryRequirement",
        tags=["admin-catalog"],
        parameters=[IF_MATCH, ETAG],
        request=RequirementSerializer,
        responses={201: AdminCategorySerializer, **WRITE_ERRORS},
    )
    @transaction.atomic
    def post(self, request, pk):
        category = _locked_category(request, pk)
        check_version(request, category.version)
        serializer = RequirementSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        old_versions = category.requirements.filter(code=serializer.validated_data["code"])
        version = old_versions.aggregate(max_version=Max("version"))["max_version"] or 0
        old_versions.filter(is_active=True).update(is_active=False)
        requirement = serializer.save(category=category, version=version + 1)
        category.version += 1
        category.save(update_fields=["version", "updated_at"])
        record_admin_action(
            request,
            "catalog.requirements.revise",
            "catalog.categoryrequirement",
            requirement.pk,
        )
        return _category_response(category, status=201)
