from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import Q

MAX_EVIDENCE_BYTES = 5 * 1024 * 1024
MAX_EVIDENCE_PIXELS = 16_000_000


class EvidenceStatus(models.TextChoices):
    INITIATED = "INITIATED", "Initiated"
    UPLOADED = "UPLOADED", "Uploaded"
    FINALIZED = "FINALIZED", "Finalized"
    PURGED = "PURGED", "Purged"


class EvidenceSource(models.TextChoices):
    IMAGE_UPLOAD = "IMAGE_UPLOAD", "Uploaded image"
    ORDER_MESSAGE = "ORDER_MESSAGE", "Order message"
    JOB_MESSAGE = "JOB_MESSAGE", "Job application message"


class EvidenceMediaType(models.TextChoices):
    JPEG = "image/jpeg", "JPEG"
    PNG = "image/png", "PNG"


class EvidenceScan(models.TextChoices):
    CLEAN = "CLEAN", "ClamAV scan clean"
    SYNTHETIC = "SYNTHETIC", "Development/test format validation only"
    INTERNAL = "INTERNAL", "Server-captured text"


class CaseEvidence(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    complaint = models.ForeignKey("cases.Complaint", on_delete=models.PROTECT)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    client_upload_id = models.UUIDField(null=True)
    source = models.CharField(max_length=16, choices=EvidenceSource)
    source_message_id = models.UUIDField(null=True)
    source_sender_id = models.UUIDField(null=True)
    source_sent_at = models.DateTimeField(null=True)
    status = models.CharField(max_length=12, choices=EvidenceStatus)
    scan_result = models.CharField(max_length=10, choices=EvidenceScan, blank=True)
    content_type = models.CharField(max_length=32)
    size_bytes = models.PositiveIntegerField()
    digest = models.CharField(max_length=64, blank=True)
    content = models.BinaryField(null=True)
    version = models.PositiveIntegerField(default=1)
    upload_expires_at = models.DateTimeField(null=True)
    finalized_at = models.DateTimeField(null=True)
    hold_until = models.DateTimeField(null=True)
    purged_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("complaint", "owner", "client_upload_id"),
                name="case_evidence_client_upload",
            ),
            models.UniqueConstraint(
                fields=("complaint", "owner", "source", "source_message_id"),
                name="case_evidence_source_message",
            ),
            models.CheckConstraint(
                condition=Q(size_bytes__range=(1, MAX_EVIDENCE_BYTES), version__gte=1),
                name="case_evidence_size_version",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        source=EvidenceSource.IMAGE_UPLOAD,
                        content_type__in=EvidenceMediaType.values,
                        client_upload_id__isnull=False,
                        source_message_id__isnull=True,
                        source_sender_id__isnull=True,
                        source_sent_at__isnull=True,
                        upload_expires_at__isnull=False,
                    )
                    | (
                        Q(
                            source__in=(EvidenceSource.ORDER_MESSAGE, EvidenceSource.JOB_MESSAGE),
                            client_upload_id__isnull=True,
                            upload_expires_at__isnull=True,
                            content_type="text/plain",
                        )
                        & (
                            Q(
                                status=EvidenceStatus.FINALIZED,
                                source_message_id__isnull=False,
                                source_sender_id__isnull=False,
                                source_sent_at__isnull=False,
                            )
                            | Q(
                                status=EvidenceStatus.PURGED,
                                source_message_id__isnull=True,
                                source_sender_id__isnull=True,
                                source_sent_at__isnull=True,
                            )
                        )
                    )
                ),
                name="case_evidence_source_shape",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status=EvidenceStatus.INITIATED,
                        content__isnull=True,
                        digest="",
                        scan_result="",
                        finalized_at__isnull=True,
                        purged_at__isnull=True,
                        hold_until__isnull=True,
                    )
                    | (
                        Q(status=EvidenceStatus.UPLOADED, finalized_at__isnull=True)
                        & Q(content__isnull=False, purged_at__isnull=True, hold_until__isnull=True)
                        & ~Q(digest="")
                        & Q(scan_result__in=(EvidenceScan.CLEAN, EvidenceScan.SYNTHETIC))
                    )
                    | (
                        Q(status=EvidenceStatus.FINALIZED, finalized_at__isnull=False)
                        & Q(content__isnull=False, purged_at__isnull=True)
                        & ~Q(digest="")
                        & Q(scan_result__in=EvidenceScan.values)
                    )
                    | Q(
                        status=EvidenceStatus.PURGED,
                        content__isnull=True,
                        digest="",
                        scan_result="",
                        purged_at__isnull=False,
                        hold_until__isnull=True,
                    )
                ),
                name="case_evidence_status_shape",
            ),
        )
        indexes = (
            models.Index(fields=("complaint", "status"), name="case_evidence_case_status_idx"),
            models.Index(
                fields=("upload_expires_at",),
                condition=Q(status__in=(EvidenceStatus.INITIATED, EvidenceStatus.UPLOADED)),
                name="case_evidence_pending_exp_idx",
            ),
        )

    def __str__(self):
        return str(self.pk)
