from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


class ReviewTargetRole(models.TextChoices):
    CLIENT = "CLIENT"
    EXECUTOR = "EXECUTOR"


class ReviewTextState(models.TextChoices):
    NO_TEXT = "NO_TEXT"
    PENDING = "PENDING"
    PUBLISHED = "PUBLISHED"
    HIDDEN = "HIDDEN"


class VisitState(models.TextChoices):
    PROPOSED = "PROPOSED"
    ACCEPTED = "ACCEPTED"
    DECLINED = "DECLINED"
    CANCELLED = "CANCELLED"
    COMPLETED = "COMPLETED"
    EXPIRED = "EXPIRED"


ACTIVE_VISIT_STATES = (VisitState.PROPOSED, VisitState.ACCEPTED)


class Review(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    order = models.ForeignKey("orders.Order", on_delete=models.PROTECT, related_name="reviews")
    category = models.ForeignKey("catalog.Category", on_delete=models.PROTECT)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    target = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    target_role = models.CharField(max_length=8, choices=ReviewTargetRole.choices)
    score = models.PositiveSmallIntegerField()
    text = models.CharField(max_length=2000, blank=True)
    text_state = models.CharField(max_length=12, choices=ReviewTextState.choices)
    rating_included = models.BooleanField(default=True)
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("order", "author"), name="reputation_review_once"),
            models.CheckConstraint(
                condition=Q(score__gte=1, score__lte=5, version__gte=1)
                & ~Q(author=F("target"))
                & Q(target_role__in=ReviewTargetRole.values),
                name="reputation_valid_score",
            ),
            models.CheckConstraint(
                condition=Q(text="", text_state=ReviewTextState.NO_TEXT)
                | (~Q(text="") & Q(text_state__in=("PENDING", "PUBLISHED", "HIDDEN"))),
                name="reputation_review_text_state",
            ),
        )
        indexes = (
            models.Index(fields=("author", "id"), name="reputation_author_page"),
            models.Index(
                fields=("target", "category", "id"),
                condition=Q(rating_included=True, target_role=ReviewTargetRole.EXECUTOR),
                name="reputation_category_scores",
            ),
        )

    def __str__(self):
        return str(self.pk)


class RemedialVisit(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    order = models.ForeignKey(
        "orders.Order", on_delete=models.PROTECT, related_name="remedial_visits"
    )
    complaint = models.ForeignKey(
        "cases.Complaint", on_delete=models.PROTECT, related_name="remedial_visits"
    )
    executor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    scope = models.CharField(max_length=1000)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    status = models.CharField(
        max_length=12, choices=VisitState.choices, default=VisitState.PROPOSED
    )
    version = models.PositiveIntegerField(default=1)
    accepted_at = models.DateTimeField(null=True)
    resolved_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("order",),
                condition=Q(status__in=ACTIVE_VISIT_STATES),
                name="reputation_one_active_visit",
            ),
            models.CheckConstraint(
                condition=Q(
                    starts_at__lt=F("ends_at"), version__gte=1, status__in=VisitState.values
                )
                & ~Q(scope=""),
                name="reputation_valid_visit",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status=VisitState.PROPOSED,
                        accepted_at__isnull=True,
                        resolved_at__isnull=True,
                    )
                    | Q(
                        status=VisitState.ACCEPTED,
                        accepted_at__isnull=False,
                        resolved_at__isnull=True,
                    )
                    | Q(
                        status=VisitState.DECLINED,
                        accepted_at__isnull=True,
                        resolved_at__isnull=False,
                    )
                    | Q(
                        status=VisitState.COMPLETED,
                        accepted_at__isnull=False,
                        resolved_at__isnull=False,
                    )
                    | Q(
                        status__in=(VisitState.CANCELLED, VisitState.EXPIRED),
                        resolved_at__isnull=False,
                    )
                ),
                name="reputation_visit_decision_shape",
            ),
        )
        indexes = (models.Index(fields=("status", "starts_at", "ends_at")),)

    def __str__(self):
        return str(self.pk)

    @property
    def additional_charge_minor(self):
        return 0


class ReputationCommand(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    operation = models.CharField(max_length=24)
    key = models.UUIDField()
    payload_hash = models.CharField(max_length=64)
    object_id = models.UUIDField()
    version = models.PositiveIntegerField()
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("actor", "operation", "key"), name="reputation_unique_command"
            ),
        )
        indexes = (models.Index(fields=("actor", "operation", "created_at")),)

    def __str__(self):
        return f"{self.operation}:{self.object_id}"
