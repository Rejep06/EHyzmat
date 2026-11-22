import hashlib
import json

from django.conf import settings
from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.catalog.models import Category, Workflow
from hyzmat.core.errors import DomainError

from .policy_models import DeliveryPolicy

PARCEL_LIMITS = {
    "weight_grams": "max_weight_grams",
    "length_cm": "max_length_cm",
    "width_cm": "max_width_cm",
    "height_cm": "max_height_cm",
    "declared_value_minor": "max_declared_value_minor",
}


def _unavailable_policy():
    return DomainError(
        "WORKFLOW_UNAVAILABLE",
        "Для доставки нужна утверждённая политика допустимых отправлений.",
        status_code=409,
    )


def effective_delivery_policies(category_id):
    queryset = DeliveryPolicy.objects.filter(
        category_id=category_id, approved_at__isnull=False, retired_at__isnull=True
    )
    if settings.ENVIRONMENT == "production":
        queryset = queryset.filter(development_only=False)
    return queryset


def require_delivery_policy(category_id, *, lock=False):
    if lock:
        Category.objects.select_for_update(no_key=True).get(pk=category_id)
    policy = effective_delivery_policies(category_id).first()
    if policy is None:
        raise _unavailable_policy()
    return policy


def validate_parcel(category, parcel, *, policy=None):
    if policy is None:
        policy = require_delivery_policy(category.pk)
    if policy.category_id != category.pk:
        raise DomainError("BAD_REQUEST", "Политика относится к другой категории.")
    if policy.approved_at is None or (
        settings.ENVIRONMENT == "production" and policy.development_only
    ):
        raise _unavailable_policy()
    code = parcel.get("content_code")
    if code not in policy.allowed_content_codes or code in policy.prohibited_content_codes:
        raise DomainError(
            "INVALID_INPUT",
            "Вид отправления не разрешён действующей политикой.",
            fields={"content_code": "Выберите допустимый вид отправления."},
        )
    fields = {}
    for name, bound in PARCEL_LIMITS.items():
        value = parcel.get(name)
        if name == "declared_value_minor" and value is None:
            continue
        minimum = 0 if name == "declared_value_minor" else 1
        if type(value) is not int or not minimum <= value <= getattr(policy, bound):
            fields[name] = f"Допустимый диапазон от {minimum} до {getattr(policy, bound)}."
    if fields:
        raise DomainError(
            "INVALID_INPUT", "Параметры отправления выходят за пределы.", fields=fields
        )
    return policy


def _conflict(message):
    return DomainError("INVALID_TRANSITION", message, status_code=409)


def _idempotency_conflict():
    return DomainError(
        "IDEMPOTENCY_CONFLICT", "Ключ уже использован с другими параметрами.", status_code=409
    )


def _version(request_version, current_version):
    if request_version != f'"{current_version}"':
        raise DomainError(
            "STALE_VERSION",
            "Версия категории изменилась или отсутствует If-Match.",
            status_code=412,
            fields={"version": current_version},
        )


def _delivery_category(category):
    if category.workflow != Workflow.DELIVERY:
        raise NotFound()


def _bump_category(category):
    category.version += 1
    category.save(update_fields=["version", "updated_at"])


@transaction.atomic
def create_delivery_policy(category, *, actor, key, request_version, values):
    category = Category.objects.select_for_update().get(pk=category.pk)
    _delivery_category(category)
    comparable = json.dumps([request_version, values], sort_keys=True, separators=(",", ":"))
    fingerprint = hashlib.sha256(comparable.encode()).hexdigest()
    prior = category.delivery_policies.filter(created_by=actor, create_key=key).first()
    if prior is not None:
        if prior.create_fingerprint != fingerprint:
            raise _idempotency_conflict()
        return prior, int(request_version[1:-1]) + 1, True
    _version(request_version, category.version)
    if settings.ENVIRONMENT == "production" and values["development_only"]:
        raise _conflict("Тестовая политика доступна в среде разработки.")
    previous = category.delivery_policies.aggregate(version=Max("version"))["version"] or 0
    policy = DeliveryPolicy.objects.create(
        category=category,
        version=previous + 1,
        created_by=actor,
        create_key=key,
        create_fingerprint=fingerprint,
        **values,
    )
    _bump_category(category)
    return policy, category.version, False


@transaction.atomic
def approve_delivery_policy(category, policy_id, *, actor, key, request_version, reason):
    category = Category.objects.select_for_update().get(pk=category.pk)
    _delivery_category(category)
    policy = category.delivery_policies.filter(pk=policy_id).first()
    if policy is None:
        raise NotFound()
    prior = category.delivery_policies.filter(approved_by=actor, approval_key=key).first()
    if prior is not None:
        if (
            prior.pk != policy.pk
            or prior.approval_reason != reason
            or request_version != f'"{prior.approval_category_version}"'
        ):
            raise _idempotency_conflict()
        return prior, prior.approval_category_version + 1, True
    _version(request_version, category.version)
    if policy.approved_at is not None:
        raise _conflict("Эта версия политики уже рассмотрена.")
    if settings.ENVIRONMENT == "production" and policy.development_only:
        raise _conflict("Тестовую политику можно утвердить в среде разработки.")
    current = category.delivery_policies.filter(
        approved_at__isnull=False, retired_at__isnull=True
    ).first()
    if current and policy.version <= current.version:
        raise _conflict("Новая политика должна иметь более позднюю версию.")
    if current and not current.development_only and policy.development_only:
        raise _conflict("Тестовая политика не заменяет действующую рабочую версию.")
    now = timezone.now()
    if current:
        current.retired_at = now
        current.save(update_fields=["retired_at"])
    policy.approved_by = actor
    policy.approved_at = now
    policy.approval_key = key
    policy.approval_reason = reason
    policy.approval_category_version = category.version
    policy.save(
        update_fields=[
            "approved_by",
            "approved_at",
            "approval_key",
            "approval_reason",
            "approval_category_version",
        ]
    )
    _bump_category(category)
    return policy, category.version, False
