from uuid import uuid4

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.utils import timezone


class AuditEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name="+"
    )
    action = models.CharField(max_length=100)
    target_type = models.CharField(max_length=70)
    target_id = models.UUIDField(null=True)
    request_id = models.UUIDField(null=True)
    region_id = models.UUIDField(null=True, editable=False)
    category_id = models.UUIDField(null=True, editable=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        indexes = (
            models.Index(fields=("action", "-created_at")),
            models.Index(fields=("target_type", "target_id", "-created_at")),
            models.Index(
                fields=("region_id", "category_id", "-created_at", "-id"), name="audit_scope_time"
            ),
        )

    def __str__(self):
        return f"{self.action}:{self.id}"


class AdminAction(models.Model):
    event = models.OneToOneField(
        AuditEvent, on_delete=models.PROTECT, primary_key=True, related_name="admin_action"
    )
    reason = models.CharField(max_length=500, blank=True)

    def __str__(self):
        return str(self.event_id)


class AccessLog(models.Model):
    event = models.OneToOneField(
        AuditEvent, on_delete=models.PROTECT, primary_key=True, related_name="sensitive_access"
    )
    case_id = models.UUIDField()
    reason = models.CharField(max_length=500)
    purpose = models.CharField(max_length=24, blank=True)

    def __str__(self):
        return str(self.event_id)


class AuditExport(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    access_revision = models.CharField(max_length=128)
    command_key = models.UUIDField()
    request_hash = models.CharField(max_length=64)
    event_ids = ArrayField(models.UUIDField(), default=list)
    expires_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        indexes = (models.Index(fields=("actor", "-created_at"), name="audit_export_actor_time"),)
        constraints = (
            models.UniqueConstraint(fields=("actor", "command_key"), name="audit_export_actor_key"),
        )

    def __str__(self):
        return str(self.pk)
