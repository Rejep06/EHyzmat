from datetime import timedelta

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone

from hyzmat.access_control.authorization import is_restricted
from hyzmat.accounts.models import User
from hyzmat.core.errors import DomainError

from .models import SavedCardDescriptor

MAX_ACTIVE_DESCRIPTORS = 5
MAX_DAILY_ADDS = 20
DELETION_RECEIPT_TTL = timedelta(days=1)


def own_descriptors(actor, *, include_deleted=False):
    rows = SavedCardDescriptor.objects.filter(user=actor)
    return rows if include_deleted else rows.filter(deleted_at__isnull=True)


@transaction.atomic
def save_descriptor(actor, *, key, brand, last4):
    User.objects.select_for_update(no_key=True).get(pk=actor.pk)
    all_descriptors = own_descriptors(actor, include_deleted=True)
    stored = all_descriptors.filter(key=key).first()
    if stored is not None:
        if stored.deleted_at is not None:
            raise DomainError("INVALID_TRANSITION", "Запись карты уже удалена.", status_code=409)
        if (stored.brand, stored.last4) != (brand, last4):
            raise DomainError(
                "IDEMPOTENCY_CONFLICT", "Ключ уже использован с другими данными.", status_code=409
            )
        return stored, False

    if is_restricted(actor, "billing.cards.create"):
        raise DomainError("FORBIDDEN_SCOPE", "Добавление записи карты недоступно.", status_code=403)
    now = timezone.now()
    if all_descriptors.filter(created_at__gt=now - DELETION_RECEIPT_TTL).count() >= MAX_DAILY_ADDS:
        raise DomainError(
            "RATE_LIMITED",
            "Достигнут суточный предел добавлений.",
            status_code=429,
            retryable=True,
        )
    if own_descriptors(actor).count() >= MAX_ACTIVE_DESCRIPTORS:
        raise DomainError(
            "CARD_LIMIT_REACHED", "Достигнут предел сохранённых записей.", status_code=409
        )

    descriptor = SavedCardDescriptor.objects.create(
        user=actor, key=key, brand=brand, last4=last4, created_at=now
    )
    return descriptor, True


@transaction.atomic
def delete_descriptor(actor, descriptor_id):
    User.objects.select_for_update(no_key=True).get(pk=actor.pk)
    row = get_object_or_404(own_descriptors(actor, include_deleted=True), pk=descriptor_id)
    if row.deleted_at is None:
        row.last4 = None
        row.brand = ""
        row.deleted_at = timezone.now()
        row.save(update_fields=["last4", "brand", "deleted_at"])


@transaction.atomic
def purge_deleted_cards(*, limit=100):
    rows = SavedCardDescriptor.objects.select_for_update(skip_locked=True).filter(
        deleted_at__lte=timezone.now() - DELETION_RECEIPT_TTL
    )
    ids = list(rows.order_by("deleted_at", "pk").values_list("pk", flat=True)[:limit])
    return SavedCardDescriptor.objects.filter(pk__in=ids).delete()[0]
