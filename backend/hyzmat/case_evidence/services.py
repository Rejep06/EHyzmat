from datetime import timedelta
from hashlib import sha256
from io import BytesIO
from time import time

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.http import Http404
from django.utils import timezone
from redis.exceptions import RedisError
from rest_framework.exceptions import NotFound

from hyzmat.access_control.models import Action, Appeal, Restriction, RestrictionKind
from hyzmat.access_control.sanction_policy import MAX_APPEAL_DAYS
from hyzmat.audit.services import record_event, record_sensitive_access
from hyzmat.cases.models import CaseStatus, CaseTarget, Complaint, DisputeCase
from hyzmat.cases.services import get_assigned_complaint, get_participant_complaint
from hyzmat.communications.models import Message
from hyzmat.communications.services import accessible_conversations
from hyzmat.core.errors import DomainError
from hyzmat.geo.http import check_version
from hyzmat.integrations.private_files import scan_if_configured, scanner_required
from hyzmat.jobs.chat import accessible_job_conversations
from hyzmat.jobs.chat_models import JobMessage

from .models import CaseEvidence, EvidenceScan, EvidenceSource, EvidenceStatus
from .scanning import require_image_storage, unavailable, validated_image

PENDING_UPLOAD_TTL = timedelta(hours=24)
MAX_HOLD = timedelta(days=365)
MAX_OWNER_EVIDENCE = 20
MAX_OWNER_PENDING = 5
TERMINAL_STATES = (CaseStatus.RESOLVED, CaseStatus.REJECTED)
PENDING_STATES = (EvidenceStatus.INITIATED, EvidenceStatus.UPLOADED)


def throttle_evidence(actor):
    key = f"case-evidence:{actor.pk}:{int(time()) // 60}"
    try:
        count = 1 if cache.add(key, 1, timeout=120) else cache.incr(key)
    except (OSError, RedisError, ValueError) as exc:
        raise unavailable() from exc
    if count > 24:
        raise DomainError(
            "RATE_LIMITED",
            "Превышен лимит операций с доказательствами.",
            status_code=429,
            retryable=True,
        )


def _require_open(dispute):
    if dispute.status in TERMINAL_STATES:
        raise DomainError("INVALID_TRANSITION", "Разбирательство закрыто.", status_code=409)


def _require_pending(evidence):
    if evidence.status == EvidenceStatus.PURGED or evidence.upload_expires_at <= timezone.now():
        raise DomainError("UPLOAD_EXPIRED", "Срок загрузки истёк.", status_code=409)


def _require_retained(evidence):
    if not admin_evidence(evidence.complaint_id).filter(pk=evidence.pk).exists():
        raise NotFound()


def _evidence_conflict():
    return DomainError(
        "IDEMPOTENCY_CONFLICT",
        "Идентификатор уже использован для другого содержимого.",
        status_code=409,
    )


def _lock_complaint(complaint_id, *, skip_locked=False):
    complaint = (
        Complaint.objects.select_for_update(no_key=True, skip_locked=skip_locked)
        .filter(pk=complaint_id)
        .first()
    )
    if complaint is None:
        return None
    return (
        DisputeCase.objects.select_for_update(no_key=True, skip_locked=skip_locked)
        .filter(complaint_id=complaint_id)
        .first()
    )


def _lock_participant(actor, complaint_id):
    complaint = get_participant_complaint(actor, complaint_id, lock=True)
    return complaint, complaint.dispute


def _rows(complaint_id):
    return CaseEvidence.objects.defer("content").filter(complaint_id=complaint_id)


def participant_evidence(actor, complaint_id):
    get_participant_complaint(actor, complaint_id)
    now = timezone.now()
    return (
        _rows(complaint_id)
        .filter(
            Q(status=EvidenceStatus.FINALIZED)
            | Q(status__in=PENDING_STATES, upload_expires_at__gt=now),
            owner=actor,
        )
        .exclude(_expired_finalized(retention_cutoff(now), now))
    )


def admin_evidence(complaint_id):
    now = timezone.now()
    return (
        _rows(complaint_id)
        .filter(status=EvidenceStatus.FINALIZED)
        .exclude(_expired_finalized(retention_cutoff(now), now))
    )


def _owned_evidence(actor, complaint_id, evidence_id, *, lock=False):
    queryset = _rows(complaint_id)
    if lock:
        queryset = queryset.select_for_update(of=("self",))
    evidence = queryset.filter(owner=actor, pk=evidence_id).first()
    if evidence is None:
        raise NotFound()
    return evidence


def _check_quota(complaint_id, actor, *, pending=False):
    rows = _rows(complaint_id).filter(owner=actor)
    eligible = rows.filter(
        Q(status=EvidenceStatus.FINALIZED)
        | Q(status__in=PENDING_STATES, upload_expires_at__gt=timezone.now())
    )
    if eligible.count() >= MAX_OWNER_EVIDENCE or (
        pending and eligible.filter(status__in=PENDING_STATES).count() >= MAX_OWNER_PENDING
    ):
        raise DomainError(
            "EVIDENCE_LIMIT_REACHED", "Достигнут лимит доказательств.", status_code=409
        )


@transaction.atomic
def initiate_evidence(actor, complaint_id, *, client_upload_id, content_type, size_bytes):
    _, dispute = _lock_participant(actor, complaint_id)
    require_image_storage()
    existing = _rows(complaint_id).filter(owner=actor, client_upload_id=client_upload_id).first()
    if existing is not None:
        if existing.content_type != content_type or existing.size_bytes != size_bytes:
            raise _evidence_conflict()
        if existing.status == EvidenceStatus.FINALIZED:
            _require_retained(existing)
        else:
            _require_pending(existing)
        return existing, False

    _require_open(dispute)
    _check_quota(complaint_id, actor, pending=True)
    evidence = CaseEvidence.objects.create(
        complaint_id=complaint_id,
        owner=actor,
        client_upload_id=client_upload_id,
        content_type=content_type,
        size_bytes=size_bytes,
        source=EvidenceSource.IMAGE_UPLOAD,
        status=EvidenceStatus.INITIATED,
        upload_expires_at=timezone.now() + PENDING_UPLOAD_TTL,
    )
    return evidence, True


def upload_target(actor, complaint_id, evidence_id):
    complaint = get_participant_complaint(actor, complaint_id)
    evidence = _owned_evidence(actor, complaint_id, evidence_id)
    if evidence.source != EvidenceSource.IMAGE_UPLOAD:
        raise NotFound()
    if evidence.status == EvidenceStatus.FINALIZED:
        _require_retained(evidence)
    else:
        _require_open(complaint.dispute)
        _require_pending(evidence)
    require_image_storage()
    return evidence


def upload_evidence(actor, complaint_id, target, upload):
    content, digest, scan = validated_image(target, upload)
    with transaction.atomic():
        _, dispute = _lock_participant(actor, complaint_id)
        evidence = _owned_evidence(actor, complaint_id, target.pk, lock=True)
        if evidence.status == EvidenceStatus.FINALIZED:
            _require_retained(evidence)
            if evidence.digest != digest:
                raise _evidence_conflict()
            return evidence
        _require_open(dispute)
        _require_pending(evidence)
        if evidence.status == EvidenceStatus.UPLOADED:
            if evidence.digest != digest:
                raise _evidence_conflict()
            if evidence.scan_result == EvidenceScan.SYNTHETIC and scan == EvidenceScan.CLEAN:
                if evidence.content != content:
                    raise unavailable()
                evidence.scan_result = scan
                evidence.version += 1
                evidence.save(update_fields=("scan_result", "version"))
            return evidence

        evidence.content = content
        evidence.digest = digest
        evidence.scan_result = scan
        evidence.status = EvidenceStatus.UPLOADED
        evidence.version += 1
        evidence.save(update_fields=("content", "digest", "scan_result", "status", "version"))
        return evidence


@transaction.atomic
def finalize_evidence(actor, complaint_id, evidence_id):
    _, dispute = _lock_participant(actor, complaint_id)
    evidence = _owned_evidence(actor, complaint_id, evidence_id, lock=True)
    if evidence.source != EvidenceSource.IMAGE_UPLOAD:
        raise NotFound()
    require_image_storage()
    if evidence.status == EvidenceStatus.FINALIZED:
        _require_retained(evidence)
        return evidence
    _require_open(dispute)
    _require_pending(evidence)
    if evidence.status != EvidenceStatus.UPLOADED:
        raise DomainError(
            "INVALID_TRANSITION", "Сначала загрузите файл доказательства.", status_code=409
        )
    if evidence.scan_result != EvidenceScan.CLEAN and scanner_required(evidence=True):
        raise DomainError(
            "INVALID_TRANSITION",
            "Загрузите файл повторно для проверки безопасности.",
            status_code=409,
        )
    evidence.status = EvidenceStatus.FINALIZED
    evidence.finalized_at = timezone.now()
    evidence.version += 1
    evidence.save(update_fields=("status", "finalized_at", "version"))
    record_event("case.evidence.finalized", "case_evidence", evidence.pk, actor=actor)
    return evidence


def _source_message(actor, complaint, message_id):
    if complaint.target_type == CaseTarget.ORDER:
        peer = (
            complaint.reported_user_id
            if actor.pk == complaint.reporter_id
            else complaint.reporter_id
        )
        conversations = accessible_conversations(actor).filter(
            assignment__order_id=complaint.order_id, participants__user_id=peer
        )
        return (
            Message.objects.filter(
                pk=message_id, conversation_id__in=conversations.values("pk")
            ).first(),
            EvidenceSource.ORDER_MESSAGE,
        )
    if complaint.target_type == CaseTarget.JOB_APPLICATION:
        conversations = accessible_job_conversations(actor).filter(
            application_id=complaint.application_id
        )
        return (
            JobMessage.objects.filter(
                pk=message_id, conversation_id__in=conversations.values("pk")
            ).first(),
            EvidenceSource.JOB_MESSAGE,
        )
    raise NotFound()


@transaction.atomic
def capture_message(actor, complaint_id, message_id):
    complaint, dispute = _lock_participant(actor, complaint_id)
    existing = (
        admin_evidence(complaint_id).filter(owner=actor, source_message_id=message_id).first()
    )
    if existing is not None:
        return existing, False
    _require_open(dispute)
    message, source = _source_message(actor, complaint, message_id)
    if message is None or not message.text:
        raise NotFound()
    _check_quota(complaint_id, actor)
    content = message.text.encode("utf-8")
    evidence = CaseEvidence.objects.create(
        complaint_id=complaint_id,
        owner=actor,
        source=source,
        source_message_id=message.pk,
        source_sender_id=message.sender_id,
        source_sent_at=message.created_at,
        status=EvidenceStatus.FINALIZED,
        scan_result=EvidenceScan.INTERNAL,
        content_type="text/plain",
        size_bytes=len(content),
        digest=sha256(content).hexdigest(),
        content=content,
        finalized_at=timezone.now(),
    )
    record_event("case.evidence.message_captured", "case_evidence", evidence.pk, actor=actor)
    return evidence, True


def authorize_admin_evidence_download(actor, complaint_id, evidence_id):
    action = Action.COMPLAINTS_EVIDENCE_READ
    try:
        get_assigned_complaint(actor, complaint_id, action=action, lock=True)
        return
    except Http404:
        pass

    from hyzmat.access_control.sanctions import reviewable_appeals
    from hyzmat.cases.services import staff_complaints

    scoped_case = staff_complaints(actor, action=action).filter(pk=complaint_id)
    linked_appeal = reviewable_appeals(actor).filter(
        restriction__case_id=complaint_id,
        restriction__evidence_id=evidence_id,
        reviewer=actor,
        status=Appeal.Status.UNDER_REVIEW,
    )
    if not scoped_case.exists():
        raise NotFound()
    appeal = linked_appeal.select_for_update(of=("self",), no_key=True).only("pk").first()
    if appeal is None:
        raise NotFound()


def finalized_evidence(complaint_id, evidence_id, *, actor=None, lock=False):
    queryset = admin_evidence(complaint_id)
    if actor is not None:
        queryset = queryset.filter(owner=actor)
    if lock:
        queryset = queryset.select_for_update(of=("self",))
    evidence = queryset.filter(pk=evidence_id).first()
    if evidence is None:
        raise NotFound()
    return evidence


def open_content(evidence):
    if evidence.source == EvidenceSource.IMAGE_UPLOAD:
        require_image_storage()
    content = (
        CaseEvidence.objects.filter(pk=evidence.pk, status=EvidenceStatus.FINALIZED)
        .values_list("content", flat=True)
        .first()
    )
    if content is None:
        raise NotFound()
    if len(content) != evidence.size_bytes or sha256(content).hexdigest() != evidence.digest:
        raise unavailable()
    if evidence.source == EvidenceSource.IMAGE_UPLOAD:
        try:
            scan_if_configured(content, evidence=True)
        except DomainError as exc:
            if exc.error_code == "EVIDENCE_FILE_REJECTED":
                raise unavailable() from exc
            raise
    return BytesIO(content)


def retention_cutoff(now):
    return now - timedelta(days=getattr(settings, "HYZMAT_CASE_EVIDENCE_RETENTION_DAYS", 90))


def _expired_finalized(cutoff, now):
    return Q(
        status=EvidenceStatus.FINALIZED,
        complaint__dispute__status__in=TERMINAL_STATES,
        complaint__dispute__updated_at__lte=cutoff,
    ) & (
        (Q(hold_until__isnull=True) | Q(hold_until__lte=now))
        & ~Exists(
            Restriction.objects.filter(
                evidence_id=OuterRef("pk"), kind=RestrictionKind.SANCTION
            ).filter(
                Q(starts_at__gt=now - timedelta(days=MAX_APPEAL_DAYS))
                | Q(appeal__status__in=(Appeal.Status.SUBMITTED, Appeal.Status.UNDER_REVIEW))
            )
        )
    )


def purge_case_evidence(limit=200):
    now = timezone.now()
    cutoff = retention_cutoff(now)
    expired = Q(status__in=PENDING_STATES, upload_expires_at__lte=now) | _expired_finalized(
        cutoff, now
    )
    targets = list(
        CaseEvidence.objects.filter(expired)
        .order_by("created_at")
        .values_list("pk", "complaint_id")[:limit]
    )
    purged = 0
    for evidence_id, complaint_id in targets:
        with transaction.atomic():
            if _lock_complaint(complaint_id, skip_locked=True) is None:
                continue
            evidence = (
                _rows(complaint_id)
                .select_for_update(of=("self",), skip_locked=True)
                .filter(expired, pk=evidence_id)
                .first()
            )
            if evidence is None:
                continue
            evidence.status = EvidenceStatus.PURGED
            evidence.purged_at = now
            evidence.content = None
            evidence.digest = ""
            evidence.scan_result = ""
            evidence.source_message_id = None
            evidence.source_sender_id = None
            evidence.source_sent_at = None
            evidence.hold_until = None
            evidence.version += 1
            evidence.save(
                update_fields=(
                    "status",
                    "purged_at",
                    "content",
                    "digest",
                    "scan_result",
                    "source_message_id",
                    "source_sender_id",
                    "source_sent_at",
                    "hold_until",
                    "version",
                )
            )
            record_event("case.evidence.purged", "case_evidence", evidence.pk)
            purged += 1
    return purged


@transaction.atomic
def change_hold(request, complaint_id, evidence_id, *, until, reason):
    get_assigned_complaint(
        request.user, complaint_id, action=Action.COMPLAINTS_EVIDENCE_HOLD, lock=True
    )
    evidence = finalized_evidence(complaint_id, evidence_id, lock=True)
    check_version(request, evidence.version)
    if until is not None:
        now = timezone.now()
        if not now < until <= now + MAX_HOLD:
            raise DomainError(
                "BAD_REQUEST", "Укажите дату окончания удержания в ближайшие 365 дней."
            )
    if evidence.hold_until != until:
        evidence.hold_until = until
        evidence.version += 1
        evidence.save(update_fields=("hold_until", "version"))
        record_sensitive_access(
            request,
            "case.evidence.hold_set" if until is not None else "case.evidence.hold_released",
            "case_evidence",
            evidence.pk,
            reason=reason,
            case_id=complaint_id,
        )
    return evidence
