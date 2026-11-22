import json
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from rest_framework.exceptions import NotFound

from hyzmat.access_control.authorization import is_restricted
from hyzmat.catalog.models import Workflow
from hyzmat.core.errors import DomainError
from hyzmat.orders.commands import (
    _active_assignment,
    _assignee,
    bump_order,
    execute_command,
    expect_version,
    invalid_transition,
    lock_order,
)
from hyzmat.orders.events import record_event
from hyzmat.orders.models import OrderStatus

from . import services
from .proof_models import (
    AlternativeReason,
    AlternativeStatus,
    DeliveryProof,
    DeliveryProofAlternative,
    DeliveryProofAttempt,
    DeliveryProofChallenge,
    ProofMethod,
    ProofStage,
)

CODE_TTL = timedelta(minutes=5)
ISSUE_COOLDOWN = timedelta(seconds=30)
ATTEMPT_WINDOW = timedelta(minutes=10)
MAX_ATTEMPTS = 5
CODE_PREFIX = {ProofStage.PICKUP: "1", ProofStage.HANDOVER: "2", ProofStage.RETURN: "3"}
CODE_PATTERN = re.compile(r"[0-9]{8}")


@dataclass(frozen=True)
class IssuedCode:
    order_id: UUID
    status_version: int
    replayed: bool
    challenge_id: UUID | None = None
    expires_at: datetime | None = None
    code: str | None = None


def _fingerprint(purpose, *values):
    return salted_hmac(
        f"hyzmat.delivery.proof.{purpose}",
        json.dumps([str(value) for value in values], separators=(",", ":")),
        algorithm="sha256",
    ).hexdigest()


def _require_stage(stage):
    if stage not in ProofStage.values:
        raise DomainError("BAD_REQUEST", "Укажите этап подтверждения доставки.")


def _required_text(value, maximum):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= maximum:
        raise DomainError("BAD_REQUEST", "Укажите текст допустимой длины.")
    return value.strip()


def _restricted(actor, action, order):
    if not actor.is_active or is_restricted(
        actor, action, region_id=order.city.region_id, category_id=order.category_id
    ):
        raise DomainError("FORBIDDEN_SCOPE", "Действие ограничено.", status_code=403)


def _require_sender(order, actor, action):
    if order.workflow != Workflow.DELIVERY or order.client_id != actor.pk:
        raise NotFound()
    _restricted(actor, action, order)


def _require_courier(order, actor, action):
    if order.workflow != Workflow.DELIVERY:
        raise NotFound()
    _assignee(order, actor)
    _restricted(actor, action, order)


def _read_assignment(order, actor):
    if order.workflow != Workflow.DELIVERY:
        raise NotFound()
    assignment = _active_assignment(order)
    if order.client_id != actor.pk:
        if order.status == OrderStatus.COMPLETED:
            assignment = order.assignments.filter(search_round__number=order.search_round).first()
        if assignment is None or assignment.executor_id != actor.pk:
            raise NotFound()
    _restricted(actor, "delivery.proofs.read", order)
    return assignment


def active_challenges_for(order, actor):
    assignment = _read_assignment(order, actor)
    return DeliveryProofChallenge.objects.filter(
        assignment=assignment,
        assignment__released_at__isnull=True,
        agreement__version=order.active_agreement_version,
        consumed_at__isnull=True,
        invalidated_at__isnull=True,
        expires_at__gt=timezone.now(),
    ).order_by("stage")


def alternatives_for(order, actor):
    assignment = _read_assignment(order, actor)
    queryset = DeliveryProofAlternative.objects.filter(assignment__order=order)
    if order.client_id != actor.pk:
        queryset = queryset.filter(assignment=assignment)
    return queryset.select_related("agreement").order_by("-requested_at", "-id")


def confirmed_proofs_for(order, actor):
    assignment = _read_assignment(order, actor)
    queryset = DeliveryProof.objects.filter(assignment__order=order)
    if order.client_id != actor.pk:
        queryset = queryset.filter(assignment=assignment)
    return queryset.select_related("agreement").order_by("confirmed_at", "id")


def invalidate_proofs(order, *, now):
    DeliveryProofChallenge.objects.filter(
        assignment__order=order, invalidated_at__isnull=True, consumed_at__isnull=True
    ).update(invalidated_at=now)
    DeliveryProofAlternative.objects.filter(
        assignment__order=order, status=AlternativeStatus.PENDING
    ).update(status=AlternativeStatus.STALE, reviewed_at=now)


def _updated(order, actor):
    bump_order(order)
    record_event(order, "order.updated", actor=actor)
    return order


def _rate_limited():
    return DomainError(
        "RATE_LIMITED", "Слишком много запросов подтверждения.", status_code=429, retryable=True
    )


def issue_code(order_id, *, actor, expected_version, idempotency_key, stage):
    _require_stage(stage)
    issued = {}

    def operation():
        order = lock_order(order_id)
        _require_sender(order, actor, "delivery.proofs.issue")
        expect_version(order, expected_version)
        agreement, assignment = services.require_proof_context(order, stage=stage)
        now = timezone.now()
        challenges = DeliveryProofChallenge.objects.filter(assignment=assignment, stage=stage)
        previous = challenges.order_by("-issued_at").first()
        if (
            previous is not None
            and previous.agreement_id == agreement.pk
            and previous.issued_at > now - ISSUE_COOLDOWN
        ):
            raise _rate_limited()
        challenges.filter(invalidated_at__isnull=True, consumed_at__isnull=True).update(
            invalidated_at=now
        )
        challenge_id = uuid4()
        code = f"{CODE_PREFIX[stage]}{secrets.randbelow(10_000_000):07d}"
        while previous is not None and constant_time_compare(
            previous.code_digest, _fingerprint("challenge", previous.pk, code)
        ):
            code = f"{CODE_PREFIX[stage]}{secrets.randbelow(10_000_000):07d}"
        expires_at = now + CODE_TTL
        DeliveryProofChallenge.objects.create(
            id=challenge_id,
            assignment=assignment,
            agreement=agreement,
            stage=stage,
            issued_at=now,
            expires_at=expires_at,
            code_digest=_fingerprint("challenge", challenge_id, code),
        )
        issued.update(challenge_id=challenge_id, expires_at=expires_at, code=code)
        return _updated(order, actor)

    result = execute_command(
        actor=actor,
        command="delivery.proofs.issue",
        idempotency_key=idempotency_key,
        payload={"order_id": order_id, "expected_version": expected_version, "stage": stage},
        operation=operation,
    )
    return IssuedCode(result.order_id, result.status_version, result.replayed, **issued)


def _apply(order, actor, *, stage, agreement, assignment, now, challenge=None, alternative=None):
    DeliveryProof.objects.create(
        assignment=assignment,
        agreement=agreement,
        stage=stage,
        method=ProofMethod.CODE if challenge else ProofMethod.ALTERNATIVE,
        challenge=challenge,
        alternative=alternative,
        confirmed_by=actor,
        confirmed_at=now,
    )
    invalidate_proofs(order, now=now)
    services.apply_proof(order, actor, stage=stage, now=now)
    return order


def submit_code(order_id, *, actor, expected_version, idempotency_key, stage, challenge_id, code):
    _require_stage(stage)
    if not isinstance(code, str) or CODE_PATTERN.fullmatch(code) is None:
        raise DomainError("BAD_REQUEST", "Введите восьмизначный код подтверждения.")
    key_digest = _fingerprint("attempt-key", actor.pk, idempotency_key)
    code_digest = _fingerprint("challenge", challenge_id, code)

    def operation():
        order = lock_order(order_id)
        _require_courier(order, actor, "delivery.proofs.submit")
        expect_version(order, expected_version)
        agreement, assignment = services.require_proof_context(order, stage=stage)
        now = timezone.now()
        attempts = DeliveryProofAttempt.objects.filter(assignment=assignment, stage=stage)
        if attempts.filter(submitted_at__gt=now - ATTEMPT_WINDOW).count() >= MAX_ATTEMPTS:
            raise _rate_limited()
        challenge = DeliveryProofChallenge.objects.filter(
            pk=challenge_id,
            assignment=assignment,
            agreement=agreement,
            stage=stage,
            consumed_at__isnull=True,
            invalidated_at__isnull=True,
            expires_at__gt=now,
        ).first()
        if challenge is None or not constant_time_compare(challenge.code_digest, code_digest):
            attempts.create(
                assignment=assignment, stage=stage, key_digest=key_digest, submitted_at=now
            )
            return order
        challenge.consumed_at = now
        challenge.save(update_fields=["consumed_at"])
        return _apply(
            order,
            actor,
            stage=stage,
            agreement=agreement,
            assignment=assignment,
            now=now,
            challenge=challenge,
        )

    result = execute_command(
        actor=actor,
        command="delivery.proofs.submit",
        idempotency_key=idempotency_key,
        payload={
            "order_id": order_id,
            "expected_version": expected_version,
            "stage": stage,
            "challenge_id": challenge_id,
            "code_digest": code_digest,
        },
        operation=operation,
    )
    # Invalid guesses and their exact replays must be observable only after commit.
    if DeliveryProofAttempt.objects.filter(
        assignment__order_id=result.order_id,
        assignment__executor=actor,
        stage=stage,
        key_digest=key_digest,
    ).exists():
        raise DomainError("DELIVERY_PROOF_INVALID_OR_EXPIRED", "Код неверен или просрочен.")
    return result


def request_alternative(
    order_id, *, actor, expected_version, idempotency_key, stage, reason, evidence
):
    _require_stage(stage)
    if reason not in AlternativeReason.values:
        raise DomainError("BAD_REQUEST", "Укажите причину альтернативного подтверждения.")
    evidence = _required_text(evidence, 2000)

    def operation():
        order = lock_order(order_id)
        _require_courier(order, actor, "delivery.proofs.request-alternative")
        expect_version(order, expected_version)
        agreement, assignment = services.require_proof_context(order, stage=stage)
        pending = DeliveryProofAlternative.objects.filter(
            assignment=assignment, stage=stage, status=AlternativeStatus.PENDING
        )
        if pending.exists():
            raise invalid_transition()
        DeliveryProofAlternative.objects.create(
            assignment=assignment,
            agreement=agreement,
            stage=stage,
            reason=reason,
            evidence=evidence,
            requested_at=timezone.now(),
        )
        return _updated(order, actor)

    return execute_command(
        actor=actor,
        command="delivery.proofs.request-alternative",
        idempotency_key=idempotency_key,
        payload={
            "order_id": order_id,
            "expected_version": expected_version,
            "stage": stage,
            "reason": reason,
            "evidence_digest": _fingerprint("evidence", evidence),
        },
        operation=operation,
    )


def review_alternative(
    order_id, *, actor, expected_version, idempotency_key, alternative_id, approve, review_note
):
    if type(approve) is not bool:
        raise DomainError("BAD_REQUEST", "Укажите решение по подтверждению.")
    review_note = _required_text(review_note, 1000)

    def operation():
        order = lock_order(order_id)
        _require_sender(order, actor, "delivery.proofs.review-alternative")
        alternative = DeliveryProofAlternative.objects.filter(
            pk=alternative_id, assignment__order=order
        ).first()
        if alternative is None:
            raise NotFound()
        expect_version(order, expected_version)
        if alternative.status != AlternativeStatus.PENDING:
            raise invalid_transition()
        agreement, assignment = services.require_proof_context(order, stage=alternative.stage)
        if alternative.assignment_id != assignment.pk or alternative.agreement_id != agreement.pk:
            raise invalid_transition()
        now = timezone.now()
        alternative.status = AlternativeStatus.APPROVED if approve else AlternativeStatus.REJECTED
        alternative.reviewed_at = now
        alternative.reviewed_by = actor
        alternative.review_note = review_note
        alternative.save(update_fields=["status", "reviewed_at", "reviewed_by", "review_note"])
        if not approve:
            return _updated(order, actor)
        return _apply(
            order,
            actor,
            stage=alternative.stage,
            agreement=agreement,
            assignment=assignment,
            now=now,
            alternative=alternative,
        )

    return execute_command(
        actor=actor,
        command="delivery.proofs.review-alternative",
        idempotency_key=idempotency_key,
        payload={
            "order_id": order_id,
            "expected_version": expected_version,
            "alternative_id": alternative_id,
            "approve": approve,
            "review_note_digest": _fingerprint("review-note", review_note),
        },
        operation=operation,
    )
