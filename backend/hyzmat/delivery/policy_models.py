from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q

MAX_LIMIT_INTEGER = (2**31) - 1
MAX_DECLARED_VALUE_MINOR = 10**12


class DeliveryPolicy(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    category = models.ForeignKey(
        "catalog.Category", on_delete=models.PROTECT, related_name="delivery_policies"
    )
    version = models.PositiveIntegerField()
    allowed_content_codes = models.JSONField()
    prohibited_content_codes = models.JSONField(default=list)
    max_weight_grams = models.PositiveIntegerField()
    max_length_cm = models.PositiveIntegerField()
    max_width_cm = models.PositiveIntegerField()
    max_height_cm = models.PositiveIntegerField()
    max_declared_value_minor = models.PositiveBigIntegerField()
    legal_reference = models.CharField(max_length=500)
    development_only = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    create_key = models.UUIDField(default=uuid4)
    create_fingerprint = models.CharField(max_length=64, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", null=True
    )
    approved_at = models.DateTimeField(null=True)
    approval_key = models.UUIDField(null=True)
    approval_reason = models.CharField(max_length=500, blank=True)
    approval_category_version = models.PositiveIntegerField(null=True)
    retired_at = models.DateTimeField(null=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("category", "version"), name="delivery_unique_policy_version"
            ),
            models.UniqueConstraint(
                fields=("category", "created_by", "create_key"),
                name="delivery_unique_policy_create_key",
            ),
            models.UniqueConstraint(
                fields=("category", "approved_by", "approval_key"),
                condition=Q(approval_key__isnull=False),
                name="delivery_unique_policy_approve_key",
            ),
            models.UniqueConstraint(
                fields=("category",),
                condition=Q(approved_at__isnull=False, retired_at__isnull=True),
                name="delivery_one_active_policy",
            ),
            models.CheckConstraint(
                condition=Q(
                    version__gte=1,
                    max_weight_grams__gte=1,
                    max_length_cm__gte=1,
                    max_width_cm__gte=1,
                    max_height_cm__gte=1,
                    max_declared_value_minor__lte=MAX_DECLARED_VALUE_MINOR,
                )
                & ~Q(legal_reference=""),
                name="delivery_valid_policy_limits",
            ),
            models.CheckConstraint(
                condition=Q(
                    approved_at__isnull=True,
                    approved_by__isnull=True,
                    approval_key__isnull=True,
                    approval_reason="",
                    approval_category_version__isnull=True,
                    retired_at__isnull=True,
                )
                | (
                    Q(
                        approved_at__isnull=False,
                        approved_by__isnull=False,
                        approval_key__isnull=False,
                        approval_category_version__isnull=False,
                        approval_category_version__gte=1,
                    )
                    & ~Q(approval_reason="")
                    & (Q(retired_at__isnull=True) | Q(retired_at__gte=F("approved_at")))
                ),
                name="delivery_policy_approval_shape",
            ),
        )

    def __str__(self):
        return f"{self.category_id}:{self.version}"
