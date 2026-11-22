from django.conf import settings
from django.db import models


class JobCommandRecord(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    command = models.CharField(max_length=72)
    key = models.UUIDField()
    payload_digest = models.CharField(max_length=64)
    object_id = models.UUIDField()
    object_version = models.PositiveIntegerField()
    rate_group = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("actor", "command", "key"), name="jobs_command_key"),
        )
        indexes = (
            models.Index(fields=("actor", "rate_group", "created_at"), name="jobs_command_rate"),
        )

    def __str__(self):
        return str(self.pk)
