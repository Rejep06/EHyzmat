import json

from jsonschema import Draft202012Validator, SchemaError
from rest_framework import serializers

from hyzmat.geo.http import localized_name
from hyzmat.geo.models import Region
from hyzmat.geo.services import launched_regions

from .models import (
    AssignmentMode,
    Category,
    CategoryGroup,
    CategoryProposal,
    CategoryProposalTransition,
    CategoryRequirement,
    CategoryWorkflowConfig,
    PricingModel,
    ProposalStatus,
    Workflow,
)
from .services import published_categories


class CategoryFilter(serializers.Serializer):
    region_id = serializers.UUIDField(required=False)
    city_id = serializers.UUIDField(required=False)


class PublicGroupSerializer(serializers.ModelSerializer):
    name = serializers.SerializerMethodField()

    def get_name(self, obj) -> str:
        return localized_name(obj, self.context.get("request"))

    class Meta:
        model = CategoryGroup
        fields = ("id", "code", "name")


class PublicGroupPageSerializer(serializers.Serializer):
    results = PublicGroupSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class PublicCategorySerializer(serializers.ModelSerializer):
    group = PublicGroupSerializer(read_only=True)
    parent_id = serializers.UUIDField(read_only=True, allow_null=True)
    name = serializers.SerializerMethodField()
    assignment_modes = serializers.ListField(
        source="current_config.assignment_modes",
        child=serializers.ChoiceField(choices=AssignmentMode.choices),
        read_only=True,
    )
    default_assignment_mode = serializers.ChoiceField(
        choices=AssignmentMode.choices,
        source="current_config.default_assignment_mode",
        read_only=True,
    )
    pricing_models = serializers.ListField(
        source="current_config.pricing_models",
        child=serializers.ChoiceField(choices=PricingModel.choices),
        read_only=True,
    )
    config_version = serializers.IntegerField(source="current_config.version", read_only=True)

    def get_name(self, obj) -> str:
        return localized_name(obj, self.context.get("request"))

    class Meta:
        model = Category
        fields = (
            "id",
            "code",
            "group",
            "parent_id",
            "name",
            "workflow",
            "assignment_modes",
            "default_assignment_mode",
            "pricing_models",
            "config_version",
        )


class CategoryPageSerializer(serializers.Serializer):
    results = PublicCategorySerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class ProposalInputSerializer(serializers.ModelSerializer):
    group = serializers.PrimaryKeyRelatedField(queryset=CategoryGroup.objects.all())
    parent_category = serializers.PrimaryKeyRelatedField(
        queryset=Category.objects.all(), required=False, allow_null=True, default=None
    )
    region = serializers.PrimaryKeyRelatedField(
        queryset=Region.objects.all(), required=False, allow_null=True, default=None
    )
    workflow = serializers.ChoiceField(
        choices=Workflow.choices,
        allow_null=True,
        required=False,
        default=None,
    )
    proposed_workflow = serializers.CharField(max_length=120, allow_blank=True, default="")
    additional_requirements = serializers.CharField(max_length=2000, allow_blank=True, default="")
    wants_to_manage = serializers.BooleanField(default=False)

    def validate(self, attrs):
        instance = self.instance
        workflow = attrs.get("workflow", instance.workflow if instance else None)
        proposed = attrs.get("proposed_workflow", instance.proposed_workflow if instance else "")
        parent = attrs.get("parent_category", instance.parent_category if instance else None)
        group = attrs.get("group", instance.group if instance else None)
        if bool(workflow) == bool(proposed):
            raise serializers.ValidationError(
                {"workflow": "Выберите один готовый сценарий или опишите новый."}
            )
        if (
            instance
            and instance.status != ProposalStatus.DRAFT
            and any(
                field in attrs and attrs[field] != getattr(instance, field)
                for field in ("region", "group", "parent_category")
            )
        ):
            raise serializers.ValidationError(
                {"region": "Область заявки закреплена после первой подачи."}
            )
        if parent and (parent.parent_id is not None or parent.group_id != group.pk):
            raise serializers.ValidationError(
                {"parent_category": "Укажите категорию верхнего уровня из этой группы."}
            )
        return attrs

    class Meta:
        model = CategoryProposal
        fields = (
            "name",
            "description",
            "group",
            "parent_category",
            "region",
            "workflow",
            "proposed_workflow",
            "additional_requirements",
            "wants_to_manage",
        )


class ProposalSerializer(ProposalInputSerializer):
    owner_id = serializers.UUIDField(read_only=True)

    class Meta:
        model = CategoryProposal
        fields = (
            "id",
            "owner_id",
            *ProposalInputSerializer.Meta.fields,
            "status",
            "version",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "status", "version", "created_at", "updated_at")


class ProposalPageSerializer(serializers.Serializer):
    results = ProposalSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class ProposalStepInputSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=1000, required=False, allow_blank=True, default="")


class AdminProposalStepInputSerializer(serializers.Serializer):
    to_status = serializers.ChoiceField(
        choices=[
            ProposalStatus.IN_REVIEW,
            ProposalStatus.NEEDS_INFORMATION,
            ProposalStatus.APPROVED,
            ProposalStatus.REJECTED,
        ]
    )
    reason = serializers.CharField(max_length=1000)


class ProposalStepSerializer(serializers.ModelSerializer):
    proposal_id = serializers.UUIDField(read_only=True)

    class Meta:
        model = CategoryProposalTransition
        fields = (
            "id",
            "proposal_id",
            "from_status",
            "to_status",
            "version",
            "reason",
            "created_at",
        )


class AdminProposalHistoryItemSerializer(serializers.Serializer):
    from_status = serializers.ChoiceField(choices=ProposalStatus.choices)
    to_status = serializers.ChoiceField(choices=ProposalStatus.choices)
    occurred_at = serializers.DateTimeField(source="created_at")
    reason = serializers.CharField(allow_blank=True)
    version = serializers.IntegerField()


class AdminProposalReviewSerializer(serializers.Serializer):
    version = serializers.IntegerField()
    available_actions = serializers.ListField(
        child=serializers.ChoiceField(choices=ProposalStatus.choices)
    )
    action_blocker = serializers.ChoiceField(
        choices=("OWN_PROPOSAL", "ASSIGNED_TO_ANOTHER", "INVALID_TRANSITION"),
        allow_null=True,
    )
    history = AdminProposalHistoryItemSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class CategoryPublicationBlockerSerializer(serializers.Serializer):
    code = serializers.ChoiceField(
        choices=(
            "WORKFLOW_UNAVAILABLE",
            "WORKFLOW_POLICY_REQUIRED",
            "GROUP_NOT_PUBLISHED",
            "PARENT_NOT_PUBLISHED",
            "VEHICLE_REQUIREMENT_REQUIRED",
            "DELIVERY_POLICY_REQUIRED",
            "NO_LAUNCHED_COVERAGE",
        )
    )
    scope = serializers.ChoiceField(choices=("CATEGORY",))


class CategoryPublicationPreviewSerializer(serializers.Serializer):
    publishable = serializers.BooleanField()
    blockers = CategoryPublicationBlockerSerializer(many=True)
    version = serializers.IntegerField()


class AdminGroupSerializer(serializers.ModelSerializer):
    class Meta:
        model = CategoryGroup
        fields = ("id", "code", "name_ru", "name_tk", "is_published", "version")
        read_only_fields = ("id", "version")


class AdminGroupPageSerializer(serializers.Serializer):
    results = AdminGroupSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class AdminCategorySerializer(serializers.ModelSerializer):
    config_id = serializers.UUIDField(source="current_config_id", allow_null=True, read_only=True)

    def validate(self, attrs):
        instance = self.instance
        if instance and any(
            field in attrs and attrs[field] != getattr(instance, field)
            for field in ("group", "parent", "workflow")
        ):
            raise serializers.ValidationError(
                {"workflow": "Группа, родитель и сценарий установлены при создании."}
            )
        parent = attrs.get("parent", instance.parent if instance else None)
        group = attrs.get("group", instance.group if instance else None)
        if parent and (parent.parent_id is not None or parent.group_id != group.pk):
            raise serializers.ValidationError(
                {"parent": "Укажите категорию верхнего уровня из этой группы."}
            )
        return attrs

    class Meta:
        model = Category
        fields = (
            "id",
            "code",
            "group",
            "parent",
            "name_ru",
            "name_tk",
            "workflow",
            "is_published",
            "config_id",
            "version",
        )
        read_only_fields = ("id", "is_published", "version")


class AdminCategoryPageSerializer(serializers.Serializer):
    results = AdminCategorySerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


ASSIGNMENT_BY_WORKFLOW = {
    Workflow.TAXI: frozenset(AssignmentMode.values),
    Workflow.DELIVERY: {AssignmentMode.DIRECT, AssignmentMode.FIRST_AVAILABLE},
    Workflow.HOME_SERVICE: {AssignmentMode.DIRECT, AssignmentMode.FIRST_AVAILABLE},
    Workflow.APPOINTMENT: {AssignmentMode.DIRECT},
}
PRICE_BY_WORKFLOW = {
    Workflow.TAXI: {PricingModel.FIXED, PricingModel.NEGOTIATED},
    Workflow.DELIVERY: {PricingModel.FIXED, PricingModel.NEGOTIATED},
    Workflow.HOME_SERVICE: frozenset(PricingModel.values),
    Workflow.APPOINTMENT: {PricingModel.FIXED},
}


def _reject_external_schema_refs(value):
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, dict):
            for keyword in ("$ref", "$dynamicRef"):
                if keyword in item and not str(item[keyword]).startswith("#"):
                    raise serializers.ValidationError("Разрешены только ссылки внутри схемы.")
            if "$id" in item:
                raise serializers.ValidationError("Встраиваемая схема не может задавать URI.")
            if "$schema" in item and item["$schema"] != Draft202012Validator.META_SCHEMA["$id"]:
                raise serializers.ValidationError("Используйте JSON Schema Draft 2020-12.")
            pending.extend(item.values())


class WorkflowConfigSerializer(serializers.ModelSerializer):
    assignment_modes = serializers.ListField(
        child=serializers.ChoiceField(choices=AssignmentMode.choices),
        allow_empty=False,
        max_length=3,
    )
    pricing_models = serializers.ListField(
        child=serializers.ChoiceField(choices=PricingModel.choices),
        allow_empty=False,
        max_length=3,
    )
    order_form_schema = serializers.DictField(required=False, default=dict)

    def validate_order_form_schema(self, value):
        try:
            if len(json.dumps(value)) > 16_000:
                raise serializers.ValidationError("Слишком большая схема.")
            _reject_external_schema_refs(value)
            Draft202012Validator.check_schema(value)
        except (SchemaError, RecursionError):
            raise serializers.ValidationError("Некорректная схема формы.") from None
        if value and value.get("type") != "object":
            raise serializers.ValidationError("Схема должна описывать объект.")
        return value

    def validate(self, attrs):
        workflow = self.context["category"].workflow
        modes = attrs["assignment_modes"]
        prices = attrs["pricing_models"]
        default = attrs["default_assignment_mode"]
        if len(set(modes)) != len(modes) or not set(modes) <= ASSIGNMENT_BY_WORKFLOW[workflow]:
            raise serializers.ValidationError(
                {"assignment_modes": "Недопустимый режим назначения."}
            )
        if default not in modes:
            raise serializers.ValidationError(
                {"default_assignment_mode": "Режим должен присутствовать в настройке."}
            )
        if (
            workflow == Workflow.TAXI
            and AssignmentMode.FIRST_AVAILABLE in modes
            and default != AssignmentMode.FIRST_AVAILABLE
        ):
            raise serializers.ValidationError(
                {"default_assignment_mode": "Для быстрого поиска такси выберите FIRST_AVAILABLE."}
            )
        if len(set(prices)) != len(prices) or not set(prices) <= PRICE_BY_WORKFLOW[workflow]:
            raise serializers.ValidationError({"pricing_models": "Недопустимая модель цены."})
        return attrs

    class Meta:
        model = CategoryWorkflowConfig
        fields = (
            "id",
            "version",
            "assignment_modes",
            "default_assignment_mode",
            "pricing_models",
            "order_form_schema",
        )
        read_only_fields = ("id", "version")


class WorkflowConfigPageSerializer(serializers.Serializer):
    results = WorkflowConfigSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class CategoryPublicationSerializer(serializers.Serializer):
    is_published = serializers.BooleanField()


class CategoryAvailabilityScopeSerializer(serializers.Serializer):
    region_id = serializers.UUIDField()
    city_id = serializers.UUIDField(allow_null=True, required=False, default=None)


class CategoryAvailabilityInputSerializer(CategoryAvailabilityScopeSerializer):
    is_enabled = serializers.BooleanField()


class CategoryAvailabilityStateSerializer(CategoryAvailabilityScopeSerializer):
    is_enabled = serializers.BooleanField(
        allow_null=True, help_text="Null means no explicit setting for this territory."
    )
    category_version = serializers.IntegerField()


class RequirementSerializer(serializers.ModelSerializer):
    class Meta:
        model = CategoryRequirement
        fields = ("id", "code", "kind", "name_ru", "name_tk", "is_required", "is_active", "version")
        read_only_fields = ("id", "version")


class RequirementPageSerializer(serializers.Serializer):
    results = RequirementSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


def public_proposal_input(request, **kwargs):
    serializer = ProposalInputSerializer(data=request.data, **kwargs)
    groups = CategoryGroup.objects.filter(is_published=True)
    serializer.fields["group"].queryset = groups
    serializer.fields["parent_category"].queryset = published_categories()
    serializer.fields["region"].queryset = launched_regions()
    return serializer
