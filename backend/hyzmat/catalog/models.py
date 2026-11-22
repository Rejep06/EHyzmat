from typing import ClassVar
from uuid import uuid4

from django.conf import settings
from django.db import models


class Workflow(models.TextChoices):
    TAXI = "TAXI", "Такси"
    DELIVERY = "DELIVERY", "Доставка"
    HOME_SERVICE = "HOME_SERVICE", "Бытовая услуга"
    APPOINTMENT = "APPOINTMENT", "Запись"


class AssignmentMode(models.TextChoices):
    DIRECT = "DIRECT", "Прямой выбор"
    FIRST_AVAILABLE = "FIRST_AVAILABLE", "Первый доступный"
    BIDDING = "BIDDING", "Предложения"


class PricingModel(models.TextChoices):
    FIXED = "FIXED", "Фиксированная"
    NEGOTIATED = "NEGOTIATED", "Договорная"
    DIAGNOSTIC_THEN_QUOTE = "DIAGNOSTIC_THEN_QUOTE", "Диагностика и смета"


class RequirementKind(models.TextChoices):
    DOCUMENT = "DOCUMENT", "Документ"
    QUALIFICATION = "QUALIFICATION", "Квалификация"
    VEHICLE = "VEHICLE", "Транспорт"
    DECLARATION = "DECLARATION", "Декларация"


class CategoryGroup(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    code = models.SlugField(max_length=64, unique=True)
    name_ru = models.CharField(max_length=120)
    name_tk = models.CharField(max_length=120)
    is_published = models.BooleanField(default=False)
    version = models.PositiveIntegerField(default=1)

    def __str__(self) -> str:
        return self.code


class Category(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    code = models.SlugField(max_length=64, unique=True)
    group = models.ForeignKey(CategoryGroup, on_delete=models.PROTECT)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT)
    name_ru = models.CharField(max_length=120)
    name_tk = models.CharField(max_length=120)
    workflow = models.CharField(max_length=16, choices=Workflow)
    is_published = models.BooleanField(default=False)
    current_config = models.ForeignKey(
        "CategoryWorkflowConfig",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    version = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes: ClassVar = [
            models.Index(fields=["group", "is_published"], name="catalog_group_public")
        ]

    def __str__(self) -> str:
        return self.code


class CategoryWorkflowConfig(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="configs")
    version = models.PositiveIntegerField(default=1)
    assignment_modes = models.JSONField(default=list)
    default_assignment_mode = models.CharField(max_length=16, choices=AssignmentMode)
    pricing_models = models.JSONField(default=list)
    order_form_schema = models.JSONField(default=dict)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["category", "version"], name="catalog_category_config_version"
            )
        ]

    def __str__(self) -> str:
        return f"{self.category_id}:{self.version}"


class CategoryAvailability(models.Model):
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="availability")
    region = models.ForeignKey("geo.Region", on_delete=models.PROTECT)
    city = models.ForeignKey("geo.City", null=True, blank=True, on_delete=models.PROTECT)
    is_enabled = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["category", "region", "city"],
                name="catalog_category_territory",
                nulls_distinct=False,
            )
        ]
        indexes: ClassVar = [
            models.Index(fields=["region", "city", "is_enabled"], name="catalog_territory_enabled")
        ]

    def __str__(self) -> str:
        return f"{self.category_id}:{self.region_id}:{self.city_id}"


class CategoryRequirement(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="requirements")
    code = models.SlugField(max_length=64)
    kind = models.CharField(max_length=16, choices=RequirementKind)
    name_ru = models.CharField(max_length=120)
    name_tk = models.CharField(max_length=120)
    is_required = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["category", "code", "version"], name="catalog_category_requirement_revision"
            ),
            models.UniqueConstraint(
                fields=["category", "code"],
                condition=models.Q(is_active=True),
                name="catalog_category_requirement_active",
            ),
        ]

    def __str__(self) -> str:
        return self.code


class ProposalStatus(models.TextChoices):
    DRAFT = "DRAFT", "Черновик"
    SUBMITTED = "SUBMITTED", "Подано"
    IN_REVIEW = "IN_REVIEW", "На рассмотрении"
    NEEDS_INFORMATION = "NEEDS_INFORMATION", "Нужны уточнения"
    APPROVED = "APPROVED", "Одобрено"
    REJECTED = "REJECTED", "Отклонено"


class CategoryProposal(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=120)
    description = models.TextField(max_length=4000)
    group = models.ForeignKey(CategoryGroup, on_delete=models.PROTECT)
    parent_category = models.ForeignKey(
        Category, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    region = models.ForeignKey("geo.Region", null=True, blank=True, on_delete=models.PROTECT)
    workflow = models.CharField(max_length=16, null=True, blank=True, choices=Workflow)  # noqa: DJ001
    proposed_workflow = models.CharField(max_length=120, blank=True)
    additional_requirements = models.TextField(max_length=2000, blank=True)
    wants_to_manage = models.BooleanField(default=False)
    status = models.CharField(max_length=20, choices=ProposalStatus, default=ProposalStatus.DRAFT)
    version = models.PositiveIntegerField(default=1)
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name="+"
    )
    create_key = models.UUIDField()
    create_fingerprint = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["owner", "create_key"], name="catalog_proposal_replay"),
            models.CheckConstraint(
                condition=(
                    models.Q(workflow__isnull=False, proposed_workflow="")
                    | (models.Q(workflow__isnull=True) & ~models.Q(proposed_workflow=""))
                ),
                name="catalog_proposal_workflow_kind",
            ),
        ]
        indexes: ClassVar = [
            models.Index(fields=["status", "created_at"], name="catalog_proposal_state")
        ]

    def __str__(self) -> str:
        return str(self.pk)


class CategoryProposalTransition(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    proposal = models.ForeignKey(
        CategoryProposal, on_delete=models.PROTECT, related_name="transitions"
    )
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    command_key = models.UUIDField()
    command_fingerprint = models.CharField(max_length=64)
    from_status = models.CharField(max_length=20, choices=ProposalStatus)
    to_status = models.CharField(max_length=20, choices=ProposalStatus)
    reason = models.CharField(max_length=1000, blank=True)
    version = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["proposal", "version"], name="catalog_proposal_transition_version"
            ),
            models.UniqueConstraint(
                fields=["proposal", "actor", "command_key"], name="catalog_proposal_command_replay"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.proposal_id}:{self.version}"
