from uuid import uuid4

from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateTimeRangeField, RangeOperators
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from hyzmat.catalog.models import AssignmentMode, PricingModel, Workflow


class OrderStatus(models.TextChoices):
    DRAFT = "DRAFT"
    SEARCHING = "SEARCHING"
    NEGOTIATING = "NEGOTIATING"
    ASSIGNED = "ASSIGNED"
    EN_ROUTE = "EN_ROUTE"
    ARRIVED = "ARRIVED"
    IN_PROGRESS = "IN_PROGRESS"
    AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


class CompletionOutcome(models.TextChoices):
    CLIENT_CONFIRMED = "CLIENT_CONFIRMED"
    CLIENT_REPORTED_PROBLEM = "CLIENT_REPORTED_PROBLEM"
    AUTO_CLOSED_NO_RESPONSE = "AUTO_CLOSED_NO_RESPONSE"


class InvitationStatus(models.TextChoices):
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    DECLINED = "DECLINED"
    CLOSED = "CLOSED"
    EXPIRED = "EXPIRED"


class OrderRecord(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)

    class Meta:
        abstract = True

    def __str__(self):
        return str(self.pk)


def public_order_number():
    return f"HZ-{uuid4().hex[:16].upper()}"


class Order(OrderRecord):
    public_number = models.CharField(
        max_length=19, unique=True, default=public_order_number, editable=False
    )
    client = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="placed_orders"
    )
    category = models.ForeignKey("catalog.Category", on_delete=models.PROTECT)
    category_config = models.ForeignKey(
        "catalog.CategoryWorkflowConfig", on_delete=models.PROTECT, null=True, blank=True
    )
    custom_fields = models.JSONField(default=dict)
    city = models.ForeignKey("geo.City", on_delete=models.PROTECT)
    service_area = models.ForeignKey(
        "geo.ServiceArea", on_delete=models.PROTECT, null=True, blank=True
    )
    workflow = models.CharField(max_length=16, choices=Workflow.choices)
    assignment_mode = models.CharField(max_length=24, choices=AssignmentMode.choices)
    pricing_model = models.CharField(max_length=32, choices=PricingModel.choices)
    status = models.CharField(max_length=32, choices=OrderStatus.choices, default=OrderStatus.DRAFT)
    status_version = models.PositiveIntegerField(default=1)
    search_round = models.PositiveIntegerField(default=0)
    scheduled_at = models.DateTimeField(null=True, blank=True)
    scheduled_until = models.DateTimeField(null=True, blank=True)
    dispatch_at = models.DateTimeField(null=True, blank=True)
    dispatch_executor_profile = models.ForeignKey(
        "executors.ExecutorProfile",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    active_agreement_version = models.PositiveIntegerField(null=True, blank=True)
    pending_agreement_version = models.PositiveIntegerField(null=True, blank=True)
    completion_outcome = models.CharField(  # noqa: DJ001 - null denotes no recorded outcome
        max_length=32, choices=CompletionOutcome.choices, null=True, blank=True
    )
    completion_due_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=(
                    Q(scheduled_at__isnull=True, scheduled_until__isnull=True)
                    | Q(
                        scheduled_at__isnull=False,
                        scheduled_until__isnull=False,
                        scheduled_until__gt=F("scheduled_at"),
                    )
                ),
                name="orders_valid_schedule",
            ),
            models.CheckConstraint(
                condition=Q(status__in=OrderStatus.values, status_version__gte=1),
                name="orders_valid_status_version",
            ),
            models.CheckConstraint(
                condition=Q(completion_outcome__isnull=True) | Q(status=OrderStatus.COMPLETED),
                name="orders_outcome_requires_completion",
            ),
            models.CheckConstraint(
                condition=(
                    Q(dispatch_at__isnull=True, dispatch_executor_profile__isnull=True)
                    | (
                        Q(
                            dispatch_at__isnull=False,
                            workflow=Workflow.TAXI,
                            scheduled_at__isnull=False,
                            dispatch_at__lte=F("scheduled_at"),
                            status__in=(OrderStatus.SEARCHING, OrderStatus.NEGOTIATING),
                        )
                        & (
                            Q(
                                assignment_mode=AssignmentMode.DIRECT,
                                dispatch_executor_profile__isnull=False,
                            )
                            | (
                                ~Q(assignment_mode=AssignmentMode.DIRECT)
                                & Q(dispatch_executor_profile__isnull=True)
                            )
                        )
                    )
                ),
                name="orders_valid_deferred_dispatch",
            ),
        )
        indexes = (
            models.Index(fields=("client", "-created_at", "-id")),
            models.Index(fields=("city", "category", "status", "-created_at")),
            models.Index(fields=("status", "completion_due_at")),
            models.Index(
                fields=("dispatch_at", "id"),
                condition=Q(dispatch_at__isnull=False),
                name="orders_due_dispatch",
            ),
        )


class SearchRound(OrderRecord):
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="search_rounds")
    number = models.PositiveIntegerField()
    assignment_mode = models.CharField(max_length=24, choices=AssignmentMode.choices)
    agreement_version = models.PositiveIntegerField()
    started_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    closed_at = models.DateTimeField(null=True, blank=True)
    waves_sent = models.PositiveSmallIntegerField(default=0)
    next_wave_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("order", "number"), name="orders_unique_search_round"),
            models.UniqueConstraint(
                fields=("order",),
                condition=Q(closed_at__isnull=True),
                name="orders_single_open_search_round",
            ),
            models.CheckConstraint(
                condition=Q(number__gte=1, agreement_version__gte=1),
                name="orders_valid_search_versions",
            ),
        )
        indexes = (models.Index(fields=("closed_at", "next_wave_at", "expires_at")),)


class Invitation(OrderRecord):
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="invitations")
    search_round = models.ForeignKey(
        SearchRound, on_delete=models.PROTECT, related_name="invitations"
    )
    executor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="order_invitations"
    )
    executor_service = models.ForeignKey(
        "executors.ExecutorService",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    agreement_version = models.PositiveIntegerField()
    status = models.CharField(
        max_length=16, choices=InvitationStatus.choices, default=InvitationStatus.PENDING
    )
    created_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    responded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("search_round", "executor"), name="orders_invite_executor_once_per_round"
            ),
        )
        indexes = (models.Index(fields=("executor", "status", "expires_at")),)


class OrderAssignment(OrderRecord):
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="assignments")
    search_round = models.ForeignKey(
        SearchRound, on_delete=models.PROTECT, related_name="assignments"
    )
    executor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="order_assignments"
    )
    assigned_at = models.DateTimeField()
    released_at = models.DateTimeField(null=True, blank=True)
    is_executing = models.BooleanField(default=False)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("order",),
                condition=Q(released_at__isnull=True),
                name="orders_one_active_assignment",
            ),
            models.UniqueConstraint(
                fields=("executor",),
                condition=Q(is_executing=True),
                name="orders_one_executing_per_person",
            ),
            models.CheckConstraint(
                condition=Q(released_at__isnull=True) | Q(is_executing=False),
                name="orders_released_assignment_not_executing",
            ),
        )


class CapacityReservation(OrderRecord):
    assignment = models.OneToOneField(
        OrderAssignment, on_delete=models.PROTECT, related_name="reservation", null=True
    )
    remedial_visit = models.OneToOneField(
        "reputation.RemedialVisit", on_delete=models.PROTECT, related_name="reservation", null=True
    )
    executor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="capacity_reservations"
    )
    period = DateTimeRangeField(default_bounds="[)")
    released_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = (
            ExclusionConstraint(
                name="orders_no_overlapping_capacity",
                expressions=(
                    ("executor", RangeOperators.EQUAL),
                    ("period", RangeOperators.OVERLAPS),
                ),
                condition=Q(released_at__isnull=True),
            ),
            models.CheckConstraint(
                condition=Q(period__isempty=False), name="orders_capacity_not_empty"
            ),
            models.CheckConstraint(
                condition=Q(assignment__isnull=False, remedial_visit__isnull=True)
                | Q(assignment__isnull=True, remedial_visit__isnull=False),
                name="orders_capacity_one_source",
            ),
        )


class OrderEvent(OrderRecord):
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="events")
    type = models.CharField(max_length=48)
    entity_id = models.UUIDField()
    entity_version = models.PositiveIntegerField()
    order_version = models.PositiveIntegerField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True)
    source = models.CharField(max_length=8)
    correlation_id = models.UUIDField()
    occurred_at = models.DateTimeField(default=timezone.now, editable=False)
    payload = models.JSONField(default=dict)
    # Private operational note. API projections whitelist the public envelope.
    private_note = models.CharField(max_length=800, blank=True)

    class Meta:
        indexes = (models.Index(fields=("order", "occurred_at", "id")),)


class IdempotencyRecord(OrderRecord):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    command = models.CharField(max_length=64)
    key_digest = models.CharField(max_length=64)
    payload_digest = models.CharField(max_length=64)
    order = models.ForeignKey(Order, on_delete=models.PROTECT)
    status_version = models.PositiveIntegerField()
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        indexes = (models.Index(fields=("actor", "command", "created_at")),)
        constraints = (
            models.UniqueConstraint(
                fields=("actor", "command", "key_digest"), name="orders_unique_command_key"
            ),
        )
