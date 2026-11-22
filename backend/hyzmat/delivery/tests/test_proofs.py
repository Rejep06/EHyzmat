from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.db import connection, connections
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.core.errors import DomainError
from hyzmat.delivery import proofs, services
from hyzmat.delivery.models import DeliveryAgreement, DeliveryOutcome, DeliveryPhase
from hyzmat.delivery.proof_models import (
    AlternativeReason,
    AlternativeStatus,
    DeliveryProof,
    DeliveryProofAlternative,
    DeliveryProofAttempt,
    DeliveryProofChallenge,
    ProofMethod,
    ProofStage,
)
from hyzmat.orders.models import IdempotencyRecord, Order, OrderEvent, OrderStatus

from .fixtures import arrived_delivery


class DeliveryProofTests(TransactionTestCase):
    def setUp(self):
        order, self.sender, self.courier, self.other = arrived_delivery()
        self.order_id = order.pk

    def order(self):
        return Order.objects.get(pk=self.order_id)

    def issue(self, *, actor=None, stage=ProofStage.PICKUP, version=None, key=None):
        return proofs.issue_code(
            self.order_id,
            actor=actor or self.sender,
            expected_version=version if version is not None else self.order().status_version,
            idempotency_key=key or str(uuid4()),
            stage=stage,
        )

    def submit(
        self, issued, *, actor=None, code=None, stage=ProofStage.PICKUP, key=None, version=None
    ):
        return proofs.submit_code(
            self.order_id,
            actor=actor or self.courier,
            expected_version=version if version is not None else self.order().status_version,
            idempotency_key=key or str(uuid4()),
            stage=stage,
            challenge_id=issued.challenge_id,
            code=issued.code if code is None else code,
        )

    def alternative(self):
        proofs.request_alternative(
            self.order_id,
            actor=self.courier,
            expected_version=self.order().status_version,
            idempotency_key=str(uuid4()),
            stage=ProofStage.PICKUP,
            reason=AlternativeReason.NO_NETWORK,
            evidence="Передал отправление лично, приложение получателя было без сети.",
        )
        return DeliveryProofAlternative.objects.latest("requested_at")

    def review(self, alternative, *, actor=None, approve=True, version=None):
        return proofs.review_alternative(
            self.order_id,
            actor=actor or self.sender,
            expected_version=version if version is not None else self.order().status_version,
            idempotency_key=str(uuid4()),
            alternative_id=alternative.pk,
            approve=approve,
            review_note="Отправитель подтвердил передачу."
            if approve
            else "Передача ещё не произошла.",
        )

    def run_race(self, first, second):
        ready = Barrier(2, timeout=5)

        def run(operation):
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    pid = cursor.fetchone()[0]
                ready.wait()
                try:
                    operation()
                except DomainError as error:
                    return pid, error.error_code
                return pid, "ACCEPTED"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(run, [first, second]))
        self.assertEqual(len({pid for pid, _ in outcomes}), 2)
        return [result for _, result in outcomes]

    def test_sender_only_code_once_and_idempotent_courier_consumption(self):
        version = self.order().status_version
        with self.assertRaises(NotFound):
            self.issue(actor=self.courier)
        issued = self.issue(version=version, key="issuer-replay")
        self.assertRegex(issued.code, r"^1[0-9]{7}$")
        replayed = self.issue(version=version, key="issuer-replay")
        self.assertTrue(replayed.replayed)
        self.assertIsNone(replayed.code)
        self.assertEqual(replayed.status_version, issued.status_version)
        self.assertEqual(DeliveryProofChallenge.objects.count(), 1)
        self.assertEqual(
            list(
                proofs.active_challenges_for(self.order(), self.courier).values_list(
                    "pk", flat=True
                )
            ),
            [issued.challenge_id],
        )
        with self.assertRaises(NotFound):
            proofs.active_challenges_for(self.order(), self.other)
        with self.assertRaises(NotFound):
            self.submit(issued, actor=self.sender)
        self.assertEqual(len(DeliveryProofChallenge.objects.get().code_digest), 64)
        receipt = self.submit(issued, key="submit-replay", version=issued.status_version)
        retried = self.submit(issued, key="submit-replay", version=issued.status_version)
        self.assertEqual(retried.status_version, receipt.status_version)
        self.assertTrue(retried.replayed)
        self.assertFalse(proofs.active_challenges_for(self.order(), self.courier).exists())
        proof = DeliveryProof.objects.get()
        self.assertEqual(proof.method, ProofMethod.CODE)
        self.assertEqual(proof.challenge_id, issued.challenge_id)
        self.assertEqual(proof.confirmed_by, self.courier)
        self.assertEqual(self.order().delivery.phase, DeliveryPhase.PICKED_UP)
        self.assertEqual(self.order().status, OrderStatus.IN_PROGRESS)
        self.assertFalse(OrderEvent.objects.filter(private_note__contains=issued.code).exists())
        self.assertTrue(
            all(row.payload == {} or "code" not in row.payload for row in OrderEvent.objects.all())
        )

    def test_wrong_guesses_persist_across_retries_rotation_and_lockout(self):
        issued = self.issue()
        for _ in range(2):
            with self.assertRaises(DomainError) as rejected:
                self.submit(issued, code="00000000", key="replayed-invalid")
            self.assertEqual(rejected.exception.error_code, "DELIVERY_PROOF_INVALID_OR_EXPIRED")
        self.assertEqual(DeliveryProofAttempt.objects.count(), 1)
        with self.assertRaises(DomainError) as reused:
            self.submit(issued, key="replayed-invalid")
        self.assertEqual(reused.exception.error_code, "IDEMPOTENCY_CONFLICT")
        with self.assertRaises(DomainError) as throttled:
            self.issue()
        self.assertEqual(throttled.exception.status_code, 429)
        now = timezone.now()
        with patch("hyzmat.delivery.proofs.timezone.now", return_value=now + timedelta(seconds=31)):
            rotated = self.issue()
            self.assertNotEqual(issued.code, rotated.code)
            for _ in range(proofs.MAX_ATTEMPTS - 1):
                with self.assertRaises(DomainError) as invalidated:
                    self.submit(issued)
                self.assertEqual(
                    invalidated.exception.error_code, "DELIVERY_PROOF_INVALID_OR_EXPIRED"
                )
            self.assertEqual(DeliveryProofAttempt.objects.count(), proofs.MAX_ATTEMPTS)
            with self.assertRaises(DomainError) as locked:
                self.submit(rotated)
            self.assertEqual(locked.exception.status_code, 429)
        self.assertFalse(DeliveryProof.objects.exists())

    def test_expired_code_cannot_confirm_pickup(self):
        issued = self.issue()
        with patch("hyzmat.delivery.proofs.timezone.now", return_value=issued.expires_at):
            with self.assertRaises(DomainError) as failure:
                self.submit(issued)
        self.assertEqual(failure.exception.error_code, "DELIVERY_PROOF_INVALID_OR_EXPIRED")
        self.assertIsNone(DeliveryProofChallenge.objects.get().consumed_at)
        self.assertEqual(self.order().delivery.phase, DeliveryPhase.WAITING_PICKUP)

    def test_handover_needs_its_own_code_and_current_signed_route(self):
        pickup = self.issue()
        receipt = self.submit(pickup)
        services.mark_in_transit(
            order_id=self.order_id,
            actor=self.courier,
            expected_version=receipt.status_version,
            idempotency_key="depart-with-parcel",
        )
        previous = self.issue(stage=ProofStage.HANDOVER)
        self.assertRegex(previous.code, r"^2[0-9]{7}$")
        proposed = services.propose_agreement(
            order_id=self.order_id,
            actor=self.sender,
            expected_version=previous.status_version,
            idempotency_key="propose-new-route",
            terms={"dropoff": {"address": "Уточнённое место вручения"}},
        )
        self.assertIsNone(
            DeliveryProofChallenge.objects.get(pk=previous.challenge_id).invalidated_at
        )
        revision = DeliveryAgreement.objects.get(order_id=self.order_id, version=2)
        services.resolve_agreement(
            agreement_id=revision.pk,
            actor=self.courier,
            expected_version=proposed.status_version,
            idempotency_key="accept-new-route",
            accept=True,
        )
        self.assertIsNotNone(
            DeliveryProofChallenge.objects.get(pk=previous.challenge_id).invalidated_at
        )
        with self.assertRaises(DomainError) as stale:
            self.submit(previous, stage=ProofStage.HANDOVER)
        self.assertEqual(stale.exception.error_code, "DELIVERY_PROOF_INVALID_OR_EXPIRED")
        current = self.issue(stage=ProofStage.HANDOVER)
        with self.assertRaises(DomainError) as wrong_phase:
            self.submit(current, stage=ProofStage.HANDOVER, code=pickup.code)
        self.assertEqual(wrong_phase.exception.error_code, "DELIVERY_PROOF_INVALID_OR_EXPIRED")
        self.submit(current, stage=ProofStage.HANDOVER)
        order = self.order()
        self.assertEqual(order.status, OrderStatus.COMPLETED)
        self.assertEqual(order.delivery.outcome, DeliveryOutcome.DELIVERED)
        proofs_by_stage = {
            proof.stage: proof for proof in proofs.confirmed_proofs_for(order, self.courier)
        }
        self.assertEqual(proofs_by_stage[ProofStage.PICKUP].agreement_version, 1)
        self.assertEqual(proofs_by_stage[ProofStage.HANDOVER].agreement_version, 2)

    def test_alternative_preserves_evidence_and_separate_manual_decision(self):
        issued = self.issue()
        rejected = self.alternative()
        self.assertEqual(self.order().delivery.phase, DeliveryPhase.WAITING_PICKUP)
        self.assertFalse(DeliveryProof.objects.exists())
        with self.assertRaises(NotFound):
            self.review(rejected, actor=self.courier)
        self.review(rejected, approve=False)
        rejected.refresh_from_db()
        self.assertEqual(rejected.status, AlternativeStatus.REJECTED)
        selected = self.alternative()
        self.review(selected)
        selected.refresh_from_db()
        self.assertEqual(selected.status, AlternativeStatus.APPROVED)
        self.assertEqual(selected.reviewed_by, self.sender)
        proof = DeliveryProof.objects.get()
        self.assertEqual(proof.method, ProofMethod.ALTERNATIVE)
        self.assertEqual(proof.alternative_id, selected.pk)
        self.assertIsNone(proof.challenge_id)
        self.assertEqual(self.order().delivery.phase, DeliveryPhase.PICKED_UP)
        self.assertIsNotNone(
            DeliveryProofChallenge.objects.get(pk=issued.challenge_id).invalidated_at
        )
        self.assertFalse(
            OrderEvent.objects.filter(private_note__contains=selected.evidence).exists()
        )

    def test_concurrent_wrong_code_exact_retries_count_one_attempt(self):
        issued = self.issue()
        outcome = self.run_race(
            lambda: self.submit(
                issued, code="00000000", key="same-invalid", version=issued.status_version
            ),
            lambda: self.submit(
                issued, code="00000000", key="same-invalid", version=issued.status_version
            ),
        )
        self.assertEqual(outcome, ["DELIVERY_PROOF_INVALID_OR_EXPIRED"] * 2)
        self.assertEqual(DeliveryProofAttempt.objects.count(), 1)
        self.assertEqual(
            IdempotencyRecord.objects.filter(command="delivery.proofs.submit").count(), 1
        )

    def test_race_code_and_alternative_only_one_proof_enters_custody(self):
        issued = self.issue()
        alternative = self.alternative()
        version = self.order().status_version
        outcome = self.run_race(
            lambda: self.submit(issued, version=version),
            lambda: self.review(alternative, version=version),
        )
        self.assertCountEqual(outcome, ["ACCEPTED", "STALE_VERSION"])
        self.assertEqual(self.order().delivery.phase, DeliveryPhase.PICKED_UP)
        proof = DeliveryProof.objects.get()
        challenge = DeliveryProofChallenge.objects.get(pk=issued.challenge_id)
        alternative.refresh_from_db()
        if proof.method == ProofMethod.CODE:
            self.assertIsNotNone(challenge.consumed_at)
            self.assertEqual(alternative.status, AlternativeStatus.STALE)
        else:
            self.assertIsNotNone(challenge.invalidated_at)
            self.assertEqual(alternative.status, AlternativeStatus.APPROVED)
