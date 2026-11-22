import hashlib
import json

from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q

from hyzmat.core.errors import DomainError
from hyzmat.geo.services import launched_cities

from .models import (
    Category,
    CategoryAvailability,
    CategoryProposal,
    CategoryRequirement,
    ProposalStatus,
    RequirementKind,
    Workflow,
)

# A workflow enters this registry when its order engine and launch tests exist.
IMPLEMENTED_WORKFLOWS: frozenset[Workflow] = frozenset(
    {Workflow.HOME_SERVICE, Workflow.TAXI, Workflow.DELIVERY, Workflow.APPOINTMENT}
)

OWNER_TRANSITIONS = {
    ProposalStatus.DRAFT: {ProposalStatus.SUBMITTED},
    ProposalStatus.NEEDS_INFORMATION: {ProposalStatus.SUBMITTED},
}
ADMIN_TRANSITIONS = {
    ProposalStatus.SUBMITTED: {ProposalStatus.IN_REVIEW},
    ProposalStatus.IN_REVIEW: {
        ProposalStatus.NEEDS_INFORMATION,
        ProposalStatus.APPROVED,
        ProposalStatus.REJECTED,
    },
}


def required_vehicle_requirements(category_id):
    return CategoryRequirement.objects.filter(
        category_id=category_id, is_active=True, is_required=True, kind=RequirementKind.VEHICLE
    )


def published_categories():
    from hyzmat.delivery.policy import effective_delivery_policies

    # Keep the config FK bound to the same category even if provisioned outside the API.
    return (
        Category.objects.filter(
            is_published=True,
            group__is_published=True,
            workflow__in=IMPLEMENTED_WORKFLOWS,
            current_config__category_id=F("pk"),
        )
        .filter(Q(parent__isnull=True) | Q(parent__is_published=True))
        .filter(
            ~Q(workflow=Workflow.TAXI) | Q(Exists(required_vehicle_requirements(OuterRef("pk"))))
        )
        .filter(
            ~Q(workflow=Workflow.DELIVERY) | Q(Exists(effective_delivery_policies(OuterRef("pk"))))
        )
    )


def _coverage(cities, category_ref, city_field, region_field):
    local = CategoryAvailability.objects.filter(
        category_id=category_ref,
        city_id=OuterRef(city_field),
        region_id=OuterRef(region_field),
    )
    regional = CategoryAvailability.objects.filter(
        category_id=category_ref,
        region_id=OuterRef(region_field),
        city__isnull=True,
        is_enabled=True,
    )
    return cities.filter(
        Q(Exists(local.filter(is_enabled=True))) | (~Q(Exists(local)) & Q(Exists(regional)))
    )


def available_categories(*, region_id=None, city_id=None):
    cities = launched_cities()
    if region_id is not None:
        cities = cities.filter(region_id=region_id)
    if city_id is not None:
        cities = cities.filter(pk=city_id)
    coverage = _coverage(cities, OuterRef(OuterRef("pk")), "pk", "region_id")
    return published_categories().filter(Exists(coverage))


def has_launched_coverage(category_id):
    return _coverage(launched_cities(), category_id, "pk", "region_id").exists()


def category_available(category_id, *, region_id=None, city_id=None) -> bool:
    return (
        available_categories(region_id=region_id, city_id=city_id).filter(pk=category_id).exists()
    )


def visible_in_service_city(queryset):
    queryset = queryset.filter(category__in=published_categories(), city__in=launched_cities())
    return _coverage(queryset, OuterRef("category_id"), "city_id", "city__region_id")


def _fingerprint(value) -> str:
    raw = json.dumps(value, cls=DjangoJSONEncoder, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def create_proposal(owner, *, key, values):
    comparable = {field: getattr(value, "pk", value) for field, value in values.items()}
    fingerprint = _fingerprint(comparable)
    proposal, _ = CategoryProposal.objects.get_or_create(
        owner=owner,
        create_key=key,
        defaults={"create_fingerprint": fingerprint, **values},
    )
    if proposal.create_fingerprint != fingerprint:
        raise DomainError(
            "IDEMPOTENCY_CONFLICT", "Ключ уже использован с другими параметрами.", status_code=409
        )
    return proposal


@transaction.atomic
def transition_proposal(
    proposal, *, actor, key, target, reason, verify_version, admin=False, on_transition=None
):
    proposal = CategoryProposal.objects.select_for_update().get(pk=proposal.pk)
    fingerprint = _fingerprint([target, reason])
    previous = proposal.transitions.filter(actor=actor, command_key=key).first()
    if previous:
        if previous.command_fingerprint != fingerprint:
            raise DomainError(
                "IDEMPOTENCY_CONFLICT",
                "Ключ уже использован с другими параметрами.",
                status_code=409,
            )
        return previous
    verify_version(proposal.version)
    if admin and proposal.reviewer_id not in {None, actor.pk}:
        raise DomainError(
            "FORBIDDEN_SCOPE", "Дело закреплено за другим сотрудником.", status_code=403
        )
    transitions = ADMIN_TRANSITIONS if admin else OWNER_TRANSITIONS
    if target not in transitions.get(proposal.status, set()):
        raise DomainError("INVALID_TRANSITION", "Недопустимый переход статуса.", status_code=409)
    step = proposal.transitions.create(
        actor=actor,
        command_key=key,
        command_fingerprint=fingerprint,
        from_status=proposal.status,
        to_status=target,
        reason=reason,
        version=proposal.version + 1,
    )
    proposal.status = target
    proposal.version = step.version
    if admin and proposal.reviewer_id is None:
        proposal.reviewer_id = actor.pk
    proposal.save(update_fields=["status", "version", "reviewer", "updated_at"])
    if on_transition is not None:
        on_transition()
    return step


def publication_blockers(category):
    blockers = []
    if category.workflow not in IMPLEMENTED_WORKFLOWS:
        blockers.append("WORKFLOW_UNAVAILABLE")
    if not category.current_config_id or category.current_config.category_id != category.pk:
        blockers.append("WORKFLOW_POLICY_REQUIRED")
    if not category.group.is_published:
        blockers.append("GROUP_NOT_PUBLISHED")
    if category.parent_id and not category.parent.is_published:
        blockers.append("PARENT_NOT_PUBLISHED")
    if (
        category.workflow == Workflow.TAXI
        and not required_vehicle_requirements(category.pk).exists()
    ):
        blockers.append("VEHICLE_REQUIREMENT_REQUIRED")
    if category.workflow == Workflow.DELIVERY:
        from hyzmat.delivery.policy import effective_delivery_policies

        if not effective_delivery_policies(category.pk).exists():
            blockers.append("DELIVERY_POLICY_REQUIRED")
    if not has_launched_coverage(category.pk):
        blockers.append("NO_LAUNCHED_COVERAGE")
    return blockers


def require_publishable(category):
    blockers = publication_blockers(category)
    if not blockers:
        return
    first = blockers[0]
    if first == "WORKFLOW_UNAVAILABLE":
        raise DomainError(
            "WORKFLOW_UNAVAILABLE", "Сценарий ещё не доступен к запуску.", status_code=409
        )
    if first == "VEHICLE_REQUIREMENT_REQUIRED":
        raise DomainError(
            "INVALID_TRANSITION",
            "Для запуска такси настройте обязательное подтверждение автомобиля.",
            status_code=409,
        )
    if first == "DELIVERY_POLICY_REQUIRED":
        raise DomainError(
            "WORKFLOW_UNAVAILABLE",
            "Для доставки нужна утверждённая политика допустимых отправлений.",
            status_code=409,
        )
    if first == "NO_LAUNCHED_COVERAGE":
        raise DomainError(
            "INVALID_TRANSITION",
            "Настройте доступность категории хотя бы в одном открытом городе.",
            status_code=409,
        )
    raise DomainError(
        "INVALID_TRANSITION",
        "Настройте сценарий и опубликуйте родительский раздел.",
        status_code=409,
    )
