from uuid import uuid4

from django.db import IntegrityError, transaction
from django.test import TestCase

from hyzmat.catalog.models import AssignmentMode
from hyzmat.core.errors import DomainError
from hyzmat.delivery import proofs, services
from hyzmat.delivery.models import (
    DeliveryAgreementKind,
    DeliveryContactChannel,
    DeliveryContactResult,
    DeliveryIncidentKind,
    DeliveryOutcome,
    DeliveryPayer,
    DeliveryPhase,
)
from hyzmat.delivery.proof_models import DeliveryProof, DeliveryProofChallenge, ProofStage
from hyzmat.orders import commands
from hyzmat.orders.models import Order, OrderStatus

from .fixtures import arrived_delivery


class DeliveryLifecycleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.arrived, cls.sender, cls.courier, cls.other = arrived_delivery()

    def order(self):
        return Order.objects.get(pk=self.arrived.pk)

    def command(self, action, *, actor=None, **data):
        return action(
            order_id=self.arrived.pk,
            actor=actor or self.courier,
            expected_version=self.order().status_version,
            idempotency_key=str(uuid4()),
            **data,
        )

    def issue(self, stage):
        return self.command(proofs.issue_code, actor=self.sender, stage=stage)

    def submit(self, stage, issued):
        return self.command(
            proofs.submit_code, stage=stage, challenge_id=issued.challenge_id, code=issued.code
        )

    def start_transit(self):
        self.submit(ProofStage.PICKUP, self.issue(ProofStage.PICKUP))
        self.command(services.mark_in_transit)

    def contact(self, result):
        self.command(
            services.record_contact_attempt, channel=DeliveryContactChannel.PHONE, result=result
        )

    def unavailable(self):
        self.command(services.mark_recipient_unavailable, reason="Получатель не ответил.")

    def make_unavailable(self):
        self.start_transit()
        self.contact(DeliveryContactResult.NO_ANSWER)
        self.unavailable()

    def resolve(self, agreement, *, actor, accept):
        return services.resolve_agreement(
            agreement_id=agreement.pk,
            actor=actor,
            accept=accept,
            expected_version=self.order().status_version,
            idempotency_key=str(uuid4()),
        )

    def test_unavailability_requires_current_failed_contact_and_keeps_custody(self):
        with self.assertRaises(DomainError):
            self.command(commands.start)
        self.start_transit()
        with self.assertRaises(DomainError):
            self.unavailable()
        self.contact(DeliveryContactResult.NO_ANSWER)
        self.contact(DeliveryContactResult.CONTACTED)
        with self.assertRaises(DomainError):
            self.unavailable()
        self.contact(DeliveryContactResult.UNREACHABLE)
        self.unavailable()
        order = self.order()
        detail = order.delivery
        self.assertEqual(order.status, OrderStatus.IN_PROGRESS)
        self.assertEqual(detail.phase, DeliveryPhase.RECIPIENT_UNAVAILABLE)
        self.assertEqual(
            detail.waiting_since,
            order.delivery_contact_attempts.latest("occurred_at").occurred_at,
        )
        self.assertLessEqual(detail.waiting_since, detail.recipient_unavailable_at)
        with self.assertRaises(DomainError):
            self.command(commands.cancel, actor=self.sender, reason="Отмена отправителем")
        with self.assertRaises(DomainError):
            self.command(commands.complete)
        with self.assertRaises(DomainError):
            self.command(
                commands.reopen_search,
                actor=self.sender,
                assignment_mode=AssignmentMode.FIRST_AVAILABLE,
            )
        self.command(
            services.report_incident,
            kind=DeliveryIncidentKind.DAMAGED,
            description="Упаковка повреждена.",
        )
        order = self.order()
        assignment = order.assignments.get()
        self.assertTrue(assignment.is_executing)
        self.assertIsNone(assignment.reservation.released_at)
        self.assertEqual(order.delivery_incidents.get().phase, DeliveryPhase.RECIPIENT_UNAVAILABLE)

    def test_signed_return_uses_separate_proof_and_releases_capacity(self):
        self.make_unavailable()
        handover = self.issue(ProofStage.HANDOVER)
        active_version = self.order().active_agreement_version
        self.command(
            services.propose_return, reason="Получатель недоступен", return_amount_minor=400
        )
        pending_order = self.order()
        pending = pending_order.delivery_agreements.get(
            version=pending_order.pending_agreement_version
        )
        self.assertEqual(pending_order.active_agreement_version, active_version)
        self.assertEqual(pending_order.delivery.phase, DeliveryPhase.RECIPIENT_UNAVAILABLE)
        self.assertEqual(pending.kind, DeliveryAgreementKind.RETURN)
        self.assertEqual(pending.return_amount_minor, 400)
        self.assertEqual(pending.snapshot["return_payer"], DeliveryPayer.SENDER)
        self.assertEqual(pending.snapshot["return_target"], pending_order.delivery.pickup)
        with self.assertRaises(DomainError):
            self.resolve(pending, actor=self.courier, accept=True)
        with self.assertRaises(DomainError):
            self.issue(ProofStage.RETURN)
        self.resolve(pending, actor=self.sender, accept=True)
        returning = self.order()
        self.assertEqual(returning.delivery.phase, DeliveryPhase.RETURNING)
        self.assertEqual(returning.active_agreement_version, pending.version)
        self.assertIsNotNone(
            DeliveryProofChallenge.objects.get(pk=handover.challenge_id).invalidated_at
        )
        self.submit(ProofStage.RETURN, self.issue(ProofStage.RETURN))
        completed = self.order()
        self.assertEqual(completed.status, OrderStatus.COMPLETED)
        self.assertEqual(completed.delivery.outcome, DeliveryOutcome.RETURNED)
        self.assertFalse(completed.events.filter(type="delivery.delivered").exists())
        self.assertEqual(completed.events.get(type="delivery.returned").payload, {})
        self.assertTrue(DeliveryProof.objects.filter(stage=ProofStage.RETURN).exists())
        self.assertIsNotNone(completed.assignments.get().reservation.released_at)
        self.command(
            services.report_incident,
            actor=self.sender,
            kind=DeliveryIncidentKind.DAMAGED,
            description="Повреждение обнаружено после возврата.",
        )
        self.assertEqual(self.order().delivery_incidents.get().phase, DeliveryPhase.RETURNED)

    def test_changed_recipient_resets_unavailability_and_seals_prior_terms(self):
        self.make_unavailable()
        handover = self.issue(ProofStage.HANDOVER)
        order = self.order()
        old_agreement = order.delivery_agreements.get(version=order.active_agreement_version)
        old_recipient = old_agreement.snapshot["recipient"]
        new_phone = "+99362123456"
        self.command(
            services.propose_agreement,
            actor=self.sender,
            terms={
                "dropoff": {"address": "Новая точка вручения"},
                "recipient": {"phone": new_phone},
                "recipient_contact_acknowledged": True,
            },
        )
        pending_order = self.order()
        self.assertEqual(pending_order.delivery.recipient, old_recipient)
        pending = pending_order.delivery_agreements.get(
            version=pending_order.pending_agreement_version
        )
        self.resolve(pending, actor=self.courier, accept=True)
        revised = self.order()
        self.assertEqual(revised.delivery.recipient["phone"], new_phone)
        self.assertEqual(revised.delivery.phase, DeliveryPhase.IN_TRANSIT)
        self.assertIsNone(revised.delivery.waiting_since)
        self.assertIsNone(revised.delivery.recipient_unavailable_at)
        self.assertIsNotNone(
            DeliveryProofChallenge.objects.get(pk=handover.challenge_id).invalidated_at
        )
        old_agreement.refresh_from_db()
        self.assertEqual(old_agreement.snapshot["recipient"], old_recipient)
        self.assertEqual(revised.delivery_contact_attempts.count(), 1)
        with self.assertRaises(DomainError):
            self.unavailable()
        with self.assertRaises(IntegrityError), transaction.atomic():
            revised.delivery_agreements.filter(pk=old_agreement.pk).update(amount_minor=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            old_agreement.acceptances.filter(actor=self.courier).delete()
        with self.assertRaises(IntegrityError), transaction.atomic():
            revised.delivery_contact_attempts.update(note="Изменение записи попытки")

    def test_rejected_return_keeps_existing_handover_and_custody_after_unpublishing(self):
        self.make_unavailable()
        code = self.issue(ProofStage.HANDOVER)
        active = self.order().active_agreement_version
        self.command(services.propose_return, reason="Возврат предложен курьером")
        proposed = self.order()
        pending = proposed.delivery_agreements.get(version=proposed.pending_agreement_version)
        self.resolve(pending, actor=self.sender, accept=False)
        self.assertEqual(self.order().active_agreement_version, active)
        pending.refresh_from_db()
        self.assertEqual(pending.rejected_by, self.sender)
        self.assertIsNotNone(pending.rejected_at)
        proposed.category.is_published = False
        proposed.category.save(update_fields=["is_published"])
        self.submit(ProofStage.HANDOVER, code)
        completed = self.order()
        self.assertEqual(completed.delivery.outcome, DeliveryOutcome.DELIVERED)
        self.assertFalse(completed.events.filter(type="delivery.returned").exists())
        self.assertTrue(completed.events.filter(type="delivery.delivered").exists())
