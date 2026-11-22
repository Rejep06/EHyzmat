from typing import ClassVar
from uuid import uuid4

from django.conf import settings
from django.db import models

MAX_AMOUNT_MINOR = 10**12


class ServiceKind(models.TextChoices):
    PLUMBING = "PLUMBING", "Сантехника"
    ELECTRICAL = "ELECTRICAL", "Электрика"
    CLEANING = "CLEANING", "Клининг"
    OTHER = "OTHER", "Другая бытовая услуга"


class HomeServicePhase(models.TextChoices):
    REQUESTED = "REQUESTED"
    VISIT_AGREED = "VISIT_AGREED"
    DIAGNOSTICS_IN_PROGRESS = "DIAGNOSTICS_IN_PROGRESS"
    REPAIR_PROPOSED = "REPAIR_PROPOSED"
    DIAGNOSTICS_COMPLETE = "DIAGNOSTICS_COMPLETE"
    WORK_APPROVED = "WORK_APPROVED"
    WORK_IN_PROGRESS = "WORK_IN_PROGRESS"
    REPORTED = "REPORTED"
    CONFIRMED = "CONFIRMED"
    PROBLEM_REPORTED = "PROBLEM_REPORTED"
    AUTO_CLOSED = "AUTO_CLOSED"
    CANCELLED = "CANCELLED"


class AgreementKind(models.TextChoices):
    DIAGNOSTIC_VISIT = "DIAGNOSTIC_VISIT"
    WORK = "WORK"


class AgreementSide(models.TextChoices):
    CLIENT = "CLIENT"
    EXECUTOR = "EXECUTOR"


class LineItemKind(models.TextChoices):
    WORK = "WORK"
    MATERIAL = "MATERIAL"
    DIAGNOSTIC = "DIAGNOSTIC"
    OTHER = "OTHER"


class HomeRecord(models.Model):
    class Meta:
        abstract = True

    def __str__(self) -> str:
        return str(self.pk)


class HomeServiceDetails(HomeRecord):
    order = models.OneToOneField(
        "orders.Order", on_delete=models.PROTECT, related_name="home_service", primary_key=True
    )
    service_kind = models.CharField(max_length=16, choices=ServiceKind)
    description = models.TextField(max_length=4000)
    address = models.CharField(max_length=300)
    landmark = models.CharField(max_length=300, blank=True)
    cleaning_type = models.CharField(max_length=120, blank=True)
    approximate_area_sq_m = models.PositiveIntegerField(null=True, blank=True)
    rooms_count = models.PositiveSmallIntegerField(null=True, blank=True)
    additional_tasks = models.JSONField(default=list)
    provide_supplies = models.BooleanField(null=True, blank=True)
    phase = models.CharField(
        max_length=25, choices=HomeServicePhase, default=HomeServicePhase.REQUESTED
    )
    diagnostic_report = models.TextField(max_length=4000, blank=True)
    completion_report = models.TextField(max_length=4000, blank=True)
    completion_note = models.TextField(max_length=2000, blank=True)
    diagnostics_only_completed = models.BooleanField(default=False)

    class Meta:
        constraints: ClassVar = [
            models.CheckConstraint(
                condition=(
                    (models.Q(service_kind=ServiceKind.CLEANING) & ~models.Q(cleaning_type=""))
                    | models.Q(
                        ~models.Q(service_kind=ServiceKind.CLEANING),
                        cleaning_type="",
                        approximate_area_sq_m__isnull=True,
                        rooms_count__isnull=True,
                        provide_supplies__isnull=True,
                    )
                ),
                name="home_cleaning_detail_shape",
            ),
        ]


class OrderAgreement(HomeRecord):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    order = models.ForeignKey("orders.Order", on_delete=models.PROTECT, related_name="agreements")
    version = models.PositiveIntegerField()
    kind = models.CharField(max_length=20, choices=AgreementKind)
    amount_minor = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3, default="TMT")
    scope = models.TextField(max_length=4000)
    snapshot = models.JSONField()
    snapshot_hash = models.CharField(max_length=64)
    proposed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    rejected_at = models.DateTimeField(null=True, blank=True)
    rejected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", null=True, blank=True
    )

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["order", "version"], name="agreement_order_version"),
            models.CheckConstraint(
                condition=models.Q(
                    version__gte=1, amount_minor__lte=MAX_AMOUNT_MINOR, currency="TMT"
                ),
                name="agreement_price_and_version",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(rejected_by__isnull=True, rejected_at__isnull=True)
                    | models.Q(rejected_by__isnull=False, rejected_at__isnull=False)
                ),
                name="agreement_rejection_shape",
            ),
        ]
        ordering = ("version",)


class AgreementAcceptance(HomeRecord):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    agreement = models.ForeignKey(
        OrderAgreement, on_delete=models.PROTECT, related_name="acceptances"
    )
    side = models.CharField(max_length=8, choices=AgreementSide)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    accepted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["agreement", "side"], name="agreement_acceptance_side"),
            models.UniqueConstraint(
                fields=["agreement", "actor"], name="agreement_acceptance_actor"
            ),
        ]
        ordering = ("accepted_at", "id")


class AgreementLineItem(HomeRecord):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    agreement = models.ForeignKey(
        OrderAgreement, on_delete=models.PROTECT, related_name="line_items"
    )
    position = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=12, choices=LineItemKind)
    description = models.CharField(max_length=250)
    amount_minor = models.PositiveBigIntegerField()

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["agreement", "position"], name="agreement_item_position"
            ),
            models.CheckConstraint(
                condition=models.Q(amount_minor__lte=MAX_AMOUNT_MINOR),
                name="agreement_item_amount",
            ),
        ]
        ordering = ("position",)
