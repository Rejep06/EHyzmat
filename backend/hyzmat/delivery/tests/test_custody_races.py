from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.db import connection, connections
from django.test import TransactionTestCase
from rest_framework.exceptions import NotFound

from hyzmat.core.errors import DomainError
from hyzmat.delivery import proofs
from hyzmat.delivery.models import DeliveryPhase
from hyzmat.delivery.proof_models import DeliveryProof, ProofStage
from hyzmat.orders import commands
from hyzmat.orders.models import OrderStatus

from .fixtures import approved_courier, arrived_delivery, place_arrived_delivery


class DeliveryCustodyTests(TransactionTestCase):
    def setUp(self):
        self.order, self.sender, self.courier, self.other = arrived_delivery()
        self.issued = proofs.issue_code(
            self.order.pk,
            actor=self.sender,
            expected_version=self.order.status_version,
            idempotency_key="issue-pickup-code",
            stage=ProofStage.PICKUP,
        )

    def submit(self, order_id, courier, version):
        return proofs.submit_code(
            order_id,
            actor=courier,
            expected_version=version,
            idempotency_key="submit-pickup-code",
            stage=ProofStage.PICKUP,
            challenge_id=self.issued.challenge_id,
            code=self.issued.code,
        )

    def test_live_code_for_one_parcel_cannot_confirm_another_parcel(self):
        category, city = self.order.category, self.order.city
        profile = approved_courier(self.other, category, city)
        second = place_arrived_delivery(
            self.sender, profile, category, city, key_prefix="other-parcel"
        )

        with self.assertRaises(DomainError) as rejected:
            self.submit(second.pk, self.other, second.status_version)
        self.assertEqual(rejected.exception.error_code, "DELIVERY_PROOF_INVALID_OR_EXPIRED")
        self.assertFalse(DeliveryProof.objects.exists())
        second.refresh_from_db()
        self.assertEqual(second.status, OrderStatus.ARRIVED)
        self.assertEqual(second.delivery.phase, DeliveryPhase.WAITING_PICKUP)

        self.submit(self.order.pk, self.courier, self.issued.status_version)
        self.order.refresh_from_db()
        self.assertEqual(self.order.delivery.phase, DeliveryPhase.PICKED_UP)

    def test_pickup_and_cancellation_cannot_both_take_effect(self):
        ready = Barrier(2, timeout=5)

        def cancel():
            return commands.cancel(
                self.order.pk,
                actor=self.sender,
                expected_version=self.issued.status_version,
                idempotency_key="cancel-before-pickup",
                reason="Отправление больше не нужно везти",
            )

        def pickup():
            return self.submit(self.order.pk, self.courier, self.issued.status_version)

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
                except NotFound:
                    return pid, "NOT_FOUND"
                return pid, "APPLIED"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(run, (pickup, cancel)))
        pids, results = zip(*outcomes, strict=True)
        self.assertEqual(len(set(pids)), 2)

        self.order.refresh_from_db()
        assignment = self.order.assignments.get()
        if self.order.status == OrderStatus.CANCELLED:
            self.assertCountEqual(results, ["APPLIED", "NOT_FOUND"])
            self.assertFalse(DeliveryProof.objects.exists())
            self.assertIsNotNone(assignment.released_at)
            self.assertIsNotNone(assignment.reservation.released_at)
        else:
            self.assertCountEqual(results, ["APPLIED", "STALE_VERSION"])
            self.assertEqual(self.order.status, OrderStatus.IN_PROGRESS)
            self.assertEqual(self.order.delivery.phase, DeliveryPhase.PICKED_UP)
            self.assertEqual(DeliveryProof.objects.filter(stage=ProofStage.PICKUP).count(), 1)
            self.assertTrue(assignment.is_executing)
            self.assertIsNone(assignment.released_at)
            self.assertIsNone(assignment.reservation.released_at)
