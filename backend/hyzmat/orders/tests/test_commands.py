import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, connections, transaction
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from hyzmat.billing.models import (
    CONFIG_ID,
    BillingConfiguration,
    BillingPolicyVersion,
    Plan,
    PlanCode,
    PlanVersion,
    PlanVersionStatus,
    PolicyState,
    SubscriptionPeriod,
)
from hyzmat.catalog.models import (
    AssignmentMode,
    Category,
    CategoryAvailability,
    CategoryGroup,
    CategoryRequirement,
    CategoryWorkflowConfig,
    PricingModel,
    RequirementKind,
    Workflow,
)
from hyzmat.communications.models import Conversation
from hyzmat.core.errors import DomainError
from hyzmat.delivery.policy_models import DeliveryPolicy
from hyzmat.executors.models import (
    AvailabilitySession,
    ExecutorProfile,
    ExecutorService,
    Qualification,
    Vehicle,
    VerificationCase,
    VerificationDocument,
    VerificationKind,
    VerificationState,
)
from hyzmat.geo.models import City, Region, RegionKind
from hyzmat.notifications.models import OutboxEvent
from hyzmat.orders import commands
from hyzmat.orders.models import (
    CapacityReservation,
    CompletionOutcome,
    IdempotencyRecord,
    InvitationStatus,
    Order,
    OrderAssignment,
    OrderEvent,
    OrderStatus,
)
from hyzmat.taxi_tracking.services import record_taxi_point


class OrderCommandTests(TransactionTestCase):
    def setUp(self):
        users = get_user_model().objects
        self.customer = users.create_user("+99366123456")
        self.first = users.create_user("+99367123456")
        self.second = users.create_user("+99368123456")
        self.region = Region.objects.create(
            code="test-region",
            kind=RegionKind.VELAYAT,
            name_ru="Регион",
            name_tk="Welaýat",
            is_launched=True,
            source_reference="Test fixture",
        )
        self.city = City.objects.create(
            region=self.region,
            code="test-city",
            name_ru="Город",
            name_tk="Şäher",
            is_launched=True,
            source_reference="Test fixture",
        )
        self.group = CategoryGroup.objects.create(
            code="home", name_ru="Дом", name_tk="Öý", is_published=True
        )
        self.plumbing = self.category("plumbing")
        self.electrical = self.category("electrical")
        self.first_profile = self.profile(self.first)
        self.second_profile = self.profile(self.second)
        self.approve(self.first_profile, self.plumbing)
        self.approve(self.second_profile, self.plumbing)
        self.approve(self.first_profile, self.electrical)

    def category(self, code, *, workflow=Workflow.HOME_SERVICE):
        category = Category.objects.create(
            group=self.group,
            code=code,
            workflow=workflow,
            name_ru=code,
            name_tk=code,
            is_published=True,
        )
        config = CategoryWorkflowConfig.objects.create(
            category=category,
            assignment_modes=[AssignmentMode.DIRECT, AssignmentMode.FIRST_AVAILABLE],
            default_assignment_mode=AssignmentMode.FIRST_AVAILABLE,
            pricing_models=[PricingModel.FIXED],
        )
        category.current_config = config
        category.save(update_fields=["current_config"])
        CategoryAvailability.objects.create(category=category, region=self.region, is_enabled=True)
        return category

    def profile(self, user):
        profile = ExecutorProfile.objects.create(
            user=user, display_name="Мастер", home_city=self.city
        )
        identity = VerificationCase.objects.create(
            profile=profile,
            region=self.region,
            kind=VerificationKind.IDENTITY,
            state=VerificationState.APPROVED,
        )
        profile.identity_approved_case = identity
        profile.save(update_fields=["identity_approved_case"])
        return profile

    def approve(self, profile, category):
        service = ExecutorService.objects.create(
            profile=profile,
            category=category,
            city=self.city,
            pricing_model=PricingModel.FIXED,
            is_active=True,
        )
        approval = VerificationCase.objects.create(
            profile=profile,
            service=service,
            region=self.region,
            category=category,
            kind=VerificationKind.CATEGORY,
            state=VerificationState.APPROVED,
        )
        service.approved_case = approval
        service.save(update_fields=["approved_case"])
        now = timezone.now()
        AvailabilitySession.objects.create(
            service=service, starts_at=now, expires_at=now + timedelta(minutes=10)
        )
        return service

    def taxi_service(self):
        category = self.category("taxi", workflow=Workflow.TAXI)
        config = category.current_config
        config.assignment_modes = [*config.assignment_modes, AssignmentMode.BIDDING]
        config.pricing_models = [*config.pricing_models, PricingModel.NEGOTIATED]
        config.save(update_fields=["assignment_modes", "pricing_models"])
        requirement = CategoryRequirement.objects.create(
            category=category,
            code="vehicle",
            kind=RequirementKind.VEHICLE,
            name_ru="Автомобиль",
            name_tk="Ulag",
        )
        service = self.approve(self.first_profile, category)
        service.vehicle = Vehicle.objects.create(
            profile=self.first_profile,
            make="Toyota",
            model="Corolla",
            color="Белый",
            passenger_capacity=4,
            luggage_capacity=2,
        )
        service.save(update_fields=["vehicle"])
        proof = VerificationDocument.objects.create(
            case=service.approved_case,
            requirement=requirement,
            content_type="application/pdf",
            size_bytes=1024,
            digest="b" * 64,
        )
        Qualification.objects.create(
            case=service.approved_case, requirement=requirement, proof=proof
        )
        service.sessions.update(expires_at=timezone.now() + timedelta(hours=1))
        self.record_taxi_position(service)
        return service

    def record_taxi_position(self, service, *, now=None):
        now = now or timezone.now()
        record_taxi_point(
            self.first,
            service_id=service.pk,
            consent=True,
            client_point_id=uuid4(),
            latitude=37.9,
            longitude=58.3,
            accuracy_m=5,
            captured_at=now,
            now=now,
        )

    def publish_taxi(self, service, *, scheduled_at=None, mode=None):
        draft = self.draft(
            "taxi-draft",
            category=service.category,
            mode=mode,
            workflow=Workflow.TAXI,
            scheduled_at=scheduled_at,
            detail={
                "pickup": {"address": "Место посадки", "latitude": 37.91, "longitude": 58.31},
                "dropoff": {"address": "Место назначения"},
                "passenger_count": 2,
                "luggage_count": 1,
            },
        )
        commands.publish(
            draft.order_id,
            actor=self.customer,
            expected_version=draft.status_version,
            idempotency_key="taxi-publish",
            executor_profile_id=service.profile_id if mode == AssignmentMode.DIRECT else None,
        )
        return Order.objects.get(pk=draft.order_id)

    def draft(self, key, *, category=None, mode=AssignmentMode.DIRECT, scheduled=None, **extra):
        payload = {
            "category_id": (category or self.plumbing).pk,
            "city_id": self.city.pk,
            "assignment_mode": mode,
            "pricing_model": PricingModel.FIXED,
            "detail": {"description": "Заявка", "address": "Закрытый адрес"},
            "terms": {"amount_minor": 1800},
            **extra,
        }
        if scheduled:
            payload.update(scheduled_at=scheduled[0], scheduled_until=scheduled[1])
        return commands.create(actor=self.customer, idempotency_key=key, **payload)

    def publish(self, key, *, mode=AssignmentMode.DIRECT, category=None, scheduled=None):
        draft = self.draft(key + "-draft", mode=mode, category=category, scheduled=scheduled)
        commands.publish(
            draft.order_id,
            actor=self.customer,
            expected_version=draft.status_version,
            idempotency_key=key + "-publish",
            executor_profile_id=self.first_profile.pk if mode == AssignmentMode.DIRECT else None,
        )
        return Order.objects.get(pk=draft.order_id)

    def accept(self, order, user, key):
        return commands.accept_order(
            order.pk,
            actor=user,
            expected_version=order.status_version,
            idempotency_key=key,
            search_round=order.search_round,
            agreement_version=order.pending_agreement_version,
        )

    def test_matching_metrics_count_committed_actions_without_identifiers(self):
        with self.assertLogs("hyzmat.core.telemetry", level="INFO") as logs:
            order = self.publish("metrics-wave")
        self.assertEqual(
            [json.loads(record.getMessage()) for record in logs.records],
            [
                {
                    "event": "orders.matching.wave",
                    "workflow": "HOME_SERVICE",
                    "assignment_mode": "DIRECT",
                    "outcome": "invited",
                    "invitations": 1,
                }
            ],
        )
        with (
            self.assertNoLogs("hyzmat.core.telemetry", level="INFO"),
            self.assertRaises(RuntimeError),
            transaction.atomic(),
        ):
            self.accept(order, self.first, "metrics-rolled-back")
            raise RuntimeError("rollback after assignment")
        with self.assertLogs("hyzmat.core.telemetry", level="INFO") as logs:
            self.accept(order, self.first, "metrics-committed")
        self.assertEqual(len(logs.records), 1)
        result = json.loads(logs.records[0].getMessage())
        self.assertGreaterEqual(result.pop("duration_ms"), 0)
        self.assertEqual(
            result,
            {
                "event": "orders.matching.result",
                "workflow": "HOME_SERVICE",
                "assignment_mode": "DIRECT",
                "outcome": "assigned",
            },
        )

    def race_accepts(self, pairs):
        ready = Barrier(len(pairs), timeout=5)

        def attempt(pair):
            order, user = pair
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    connection_id = cursor.fetchone()[0]
                ready.wait()
                try:
                    self.accept(order, user, f"accept-{user.pk}-{order.pk}")
                except DomainError as exc:
                    return connection_id, exc.status_code, exc.error_code
                return connection_id, 200, "ACCEPTED"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(pairs)) as executor:
            outcomes = list(executor.map(attempt, pairs))
        self.assertEqual(len({row[0] for row in outcomes}), len(pairs))
        return {(code, result) for _, code, result in outcomes}

    def test_two_executors_racing_on_one_order_yield_exactly_one_assignment(self):
        order = self.publish("race", mode=AssignmentMode.FIRST_AVAILABLE)
        self.assertEqual(order.invitations.count(), 2)
        self.assertEqual(
            self.race_accepts([(order, self.first), (order, self.second)]),
            {(200, "ACCEPTED"), (409, "ORDER_ALREADY_ASSIGNED")},
        )
        self.assertEqual(OrderAssignment.objects.filter(order=order).count(), 1)
        self.assertEqual(CapacityReservation.objects.filter(assignment__order=order).count(), 1)
        self.assertEqual(Conversation.objects.filter(assignment__order=order).count(), 1)
        assigned = OrderEvent.objects.get(order=order, type="order.assigned")
        self.assertTrue(OutboxEvent.objects.filter(pk=assigned.pk, topic="order.assigned").exists())

    def test_one_executor_racing_across_categories_cannot_double_book(self):
        start = timezone.now() + timedelta(hours=2)
        interval = start, start + timedelta(hours=1)
        plumbing = self.publish("plumbing", scheduled=interval)
        electrical = self.publish("electrical", category=self.electrical, scheduled=interval)
        self.assertEqual(
            self.race_accepts([(plumbing, self.first), (electrical, self.first)]),
            {(200, "ACCEPTED"), (409, "EXECUTOR_BUSY")},
        )
        reservation = CapacityReservation.objects.get()
        loser = electrical if reservation.assignment.order_id == plumbing.pk else plumbing
        with self.assertRaises(IntegrityError), transaction.atomic():
            duplicate = OrderAssignment.objects.create(
                order=loser,
                search_round=loser.search_rounds.get(),
                executor=self.first,
                assigned_at=timezone.now(),
            )
            CapacityReservation.objects.create(
                assignment=duplicate, executor=self.first, period=reservation.period
            )

    def test_one_executor_racing_across_taxi_and_home_cannot_double_book(self):
        taxi_service = self.taxi_service()
        taxi = self.publish_taxi(taxi_service)
        home = self.publish("home")
        self.assertEqual(taxi.assignment_mode, AssignmentMode.FIRST_AVAILABLE)
        self.assertEqual(taxi.invitations.get().executor_service_id, taxi_service.pk)
        self.assertIsNone(home.invitations.get().executor_service_id)
        self.assertEqual(
            self.race_accepts([(taxi, self.first), (home, self.first)]),
            {(200, "ACCEPTED"), (409, "EXECUTOR_BUSY")},
        )
        assignment = OrderAssignment.objects.get(executor=self.first)
        self.assertIn(assignment.order_id, [taxi.pk, home.pk])
        self.assertEqual(
            CapacityReservation.objects.get(executor=self.first).assignment, assignment
        )

    def test_one_executor_racing_across_delivery_and_home_cannot_double_book(self):
        category = self.category("courier", workflow=Workflow.DELIVERY)
        self.approve(self.first_profile, category)
        DeliveryPolicy.objects.create(
            category=category,
            version=1,
            allowed_content_codes=["test-parcel"],
            max_weight_grams=5000,
            max_length_cm=50,
            max_width_cm=50,
            max_height_cm=50,
            max_declared_value_minor=100_000,
            legal_reference="Isolated test fixture",
            created_by=self.customer,
            approved_by=self.second,
            approved_at=timezone.now(),
            approval_key=uuid4(),
            approval_reason="Isolated test fixture",
            approval_category_version=category.version,
        )
        draft = self.draft(
            "delivery-race-draft",
            category=category,
            workflow=Workflow.DELIVERY,
            detail={
                "pickup": {"address": "Место получения"},
                "dropoff": {"address": "Место вручения"},
                "sender": {"phone": self.customer.phone},
                "recipient": {"phone": "+99363123456"},
                "recipient_contact_acknowledged": True,
                "parcel": {
                    "content_code": "test-parcel",
                    "description": "Тестовое отправление",
                    "weight_grams": 500,
                    "length_cm": 20,
                    "width_cm": 15,
                    "height_cm": 10,
                },
            },
            terms={"amount_minor": 1800, "payer": "SENDER"},
        )
        commands.publish(
            draft.order_id,
            actor=self.customer,
            expected_version=draft.status_version,
            idempotency_key="delivery-race-publish",
            executor_profile_id=self.first_profile.pk,
        )
        delivery = Order.objects.get(pk=draft.order_id)
        home = self.publish("home")
        self.assertEqual(
            self.race_accepts([(delivery, self.first), (home, self.first)]),
            {(200, "ACCEPTED"), (409, "EXECUTOR_BUSY")},
        )
        assignment = OrderAssignment.objects.get(executor=self.first)
        self.assertIn(assignment.order_id, [delivery.pk, home.pk])
        self.assertEqual(
            CapacityReservation.objects.get(executor=self.first).assignment, assignment
        )

    @override_settings(HYZMAT_TAXI_DISPATCH_LEAD_SECONDS=900, HYZMAT_TAXI_RESERVATION_MINUTES=60)
    def test_planned_taxi_dispatches_at_lead_time_once_across_workers(self):
        service = self.taxi_service()
        scheduled_at = timezone.now() + timedelta(minutes=30)
        order = self.publish_taxi(service, scheduled_at=scheduled_at)
        dispatch_at = scheduled_at - timedelta(minutes=15)
        self.assertEqual(order.dispatch_at, dispatch_at)
        self.assertEqual(order.scheduled_until, scheduled_at + timedelta(hours=1))
        self.assertEqual(order.status, OrderStatus.SEARCHING)
        self.assertFalse(order.search_rounds.exists())
        self.assertFalse(order.invitations.exists())
        self.assertEqual(commands.advance_searches(), 0)
        with patch("hyzmat.orders.commands.timezone.now", return_value=dispatch_at):
            self.record_taxi_position(service, now=dispatch_at)
            ready = Barrier(2, timeout=5)

            def run_worker():
                try:
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT pg_backend_pid()")
                        pid = cursor.fetchone()[0]
                    ready.wait()
                    return pid, commands.advance_searches()
                finally:
                    connections.close_all()

            with ThreadPoolExecutor(max_workers=2) as executor:
                outcomes = [executor.submit(run_worker) for _ in range(2)]
                results = [outcome.result() for outcome in outcomes]
            self.assertEqual(len({pid for pid, _ in results}), 2)
            self.assertEqual(sorted(count for _, count in results), [0, 1])
            self.assertEqual(commands.advance_searches(), 0)
            order.refresh_from_db()
            self.assertIsNone(order.dispatch_at)
            self.assertEqual(order.search_rounds.get().number, 1)
            self.assertEqual(order.invitations.get().executor_service_id, service.pk)
            self.accept(order, self.first, "planned-taxi-accept")
        reservation = CapacityReservation.objects.get(assignment__order=order)
        self.assertEqual(reservation.period.lower, scheduled_at)
        self.assertEqual(order.taxi.vehicle_snapshot["id"], str(service.vehicle_id))

    def test_failed_pending_direct_taxi_can_change_fare_and_switch_to_bidding(self):
        service = self.taxi_service()
        scheduled_at = timezone.now() + timedelta(minutes=30)
        order = self.publish_taxi(service, scheduled_at=scheduled_at, mode=AssignmentMode.DIRECT)
        dispatch_at = order.dispatch_at
        # Its original GPS fix is stale by the dispatch time.
        with patch("hyzmat.orders.commands.timezone.now", return_value=dispatch_at):
            self.assertEqual(commands.advance_searches(), 1)
            order.refresh_from_db()
            self.assertEqual(order.status, OrderStatus.EXPIRED)
            self.assertEqual(order.search_round, 0)
            self.assertIsNone(order.dispatch_at)
            self.record_taxi_position(service, now=dispatch_at)
            commands.reopen_search(
                order.pk,
                actor=self.customer,
                expected_version=order.status_version,
                idempotency_key="change-pending-taxi",
                assignment_mode=AssignmentMode.BIDDING,
                amount_minor=2400,
                schedule={"scheduled_at": None},
            )
            order.refresh_from_db()
            self.assertEqual(order.status, OrderStatus.NEGOTIATING)
            self.assertEqual(order.search_round, 1)
            self.assertIsNone(order.scheduled_at)
            self.assertIsNone(order.scheduled_until)
            self.assertIsNone(order.dispatch_at)
            self.assertEqual(order.invitations.get().executor_service_id, service.pk)
            self.assertEqual(order.taxi_agreements.latest("version").amount_minor, 2400)

    def test_cancelled_pending_taxi_never_dispatches(self):
        service = self.taxi_service()
        order = self.publish_taxi(service, scheduled_at=timezone.now() + timedelta(minutes=30))
        dispatch_at = order.dispatch_at
        commands.cancel(
            order.pk,
            actor=self.customer,
            expected_version=order.status_version,
            idempotency_key="cancel-pending-taxi",
            reason="Поездка больше не требуется",
        )
        with patch("hyzmat.orders.commands.timezone.now", return_value=dispatch_at):
            self.assertEqual(commands.advance_searches(), 0)
        order.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.CANCELLED)
        self.assertIsNone(order.dispatch_at)
        self.assertIsNone(order.dispatch_executor_profile_id)
        self.assertFalse(order.search_rounds.exists())
        self.assertFalse(order.invitations.exists())

    def test_reopen_after_cancellation_invalidates_old_invitation(self):
        first_round = self.publish("cancel")
        accepted = self.accept(first_round, self.first, "accept-first")
        canceled = commands.cancel(
            first_round.pk,
            actor=self.first,
            expected_version=accepted.status_version,
            idempotency_key="cancel-first",
            reason="Срыв визита",
        )
        commands.reopen_search(
            first_round.pk,
            actor=self.customer,
            expected_version=canceled.status_version,
            idempotency_key="reopen",
            assignment_mode=AssignmentMode.DIRECT,
            executor_profile_id=self.second_profile.pk,
        )
        with self.assertRaises(DomainError) as old:
            self.accept(first_round, self.first, "try-expired")
        self.assertEqual(old.exception.error_code, "OFFER_EXPIRED")
        self.assertEqual(old.exception.status_code, 409)
        first_round.refresh_from_db()
        self.assertEqual(first_round.search_round, 2)
        self.assertIsNone(first_round.active_agreement_version)
        self.assertEqual(first_round.pending_agreement_version, 2)
        self.assertIsNotNone(first_round.assignments.get(executor=self.first).released_at)
        self.accept(first_round, self.second, "accept-second")
        self.assertEqual(first_round.assignments.filter(released_at__isnull=True).count(), 1)

    def test_current_work_blocks_second_job_after_estimated_end(self):
        first = self.publish("overdue")
        next_job = self.publish("next-job", category=self.electrical)
        self.accept(first, self.first, "accept-overdue")
        now = timezone.now()
        CapacityReservation.objects.filter(assignment__order=first).update(
            period=(now - timedelta(hours=3), now - timedelta(hours=1))
        )

        with self.assertRaises(DomainError) as conflict:
            self.accept(next_job, self.first, "accept-second")

        self.assertEqual(conflict.exception.error_code, "EXECUTOR_BUSY")
        self.assertFalse(next_job.assignments.exists())

    @override_settings(HYZMAT_ORDER_WAVE_SIZE=1, HYZMAT_ORDER_MAX_WAVES=2)
    def test_worker_advances_bounded_waves_without_duplicate_invites(self):
        order = self.publish("waves", mode=AssignmentMode.FIRST_AVAILABLE)
        self.assertEqual(order.invitations.count(), 1)
        past = timezone.now() - timedelta(seconds=1)
        order.search_rounds.update(next_wave_at=past)
        order.invitations.update(expires_at=past)
        self.assertEqual(commands.advance_searches(), 1)
        self.assertEqual(commands.advance_searches(), 0)
        self.assertEqual(order.invitations.count(), 2)
        self.assertEqual(order.invitations.filter(status=InvitationStatus.PENDING).count(), 1)
        self.assertEqual(order.invitations.filter(status=InvitationStatus.EXPIRED).count(), 1)
        order.search_rounds.update(expires_at=past)
        self.assertEqual(commands.advance_searches(), 1)
        order.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.EXPIRED)

    def test_replayed_create_deduplicates_terms_and_rejects_payload_conflict(self):
        first = self.draft("same")
        second = self.draft("same")
        self.assertEqual(first.order_id, second.order_id)
        self.assertTrue(second.replayed)
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(IdempotencyRecord.objects.count(), 1)
        self.assertEqual(OrderEvent.objects.count(), 1)
        with self.assertRaises(DomainError) as conflict:
            self.draft("same", category=self.electrical)
        self.assertEqual(conflict.exception.error_code, "IDEMPOTENCY_CONFLICT")

    def test_category_custom_fields_are_schema_validated_and_snapshotted(self):
        config = self.plumbing.current_config
        config.order_form_schema = {
            "type": "object",
            "required": ["fixtures"],
            "properties": {"fixtures": {"type": "integer", "minimum": 1}},
            "additionalProperties": False,
        }
        config.save(update_fields=["order_form_schema"])
        with self.assertRaises(DomainError):
            self.draft("invalid-custom", custom_fields={"fixtures": "2"})
        self.assertFalse(Order.objects.exists())
        receipt = self.draft("valid-custom", custom_fields={"fixtures": 2})
        order = Order.objects.get(pk=receipt.order_id)
        self.assertEqual(order.custom_fields, {"fixtures": 2})
        self.assertEqual(order.category_config_id, config.pk)
        self.assertEqual(order.agreements.get().snapshot["custom_fields"], {"fixtures": 2})

    def test_technical_close_does_not_forge_client_confirmation(self):
        order = self.publish("close")
        version = self.accept(order, self.first, "accept-close").status_version
        for key, command in (("arrive", commands.arrive), ("start", commands.start)):
            version = command(
                order.pk, actor=self.first, expected_version=version, idempotency_key=key
            ).status_version
        commands.complete(
            order.pk,
            actor=self.first,
            expected_version=version,
            idempotency_key="complete",
            report="Работа завершена",
        )
        Order.objects.filter(pk=order.pk).update(
            completion_due_at=timezone.now() - timedelta(seconds=1)
        )
        self.assertEqual(commands.auto_close_due(), 1)
        self.assertEqual(commands.auto_close_due(), 0)
        order.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.COMPLETED)
        self.assertEqual(order.completion_outcome, CompletionOutcome.AUTO_CLOSED_NO_RESPONSE)
        self.assertEqual(order.home_service.completion_note, "")
        self.assertIsNone(order.events.get(order_version=order.status_version).actor_id)

    def test_paywall_blocks_new_assignment_without_interrupting_existing_work(self):
        existing = self.publish("entitlement-existing")
        pending = self.publish("entitlement-pending", category=self.electrical)
        version = self.accept(existing, self.first, "entitlement-initial-accept").status_version

        # Model a deployed paid policy for this business invariant. The Stage 8
        # activation API itself requires a live approved checkout provider.
        now = timezone.now()
        plan, _ = Plan.objects.get_or_create(code=PlanCode.EXECUTOR_STANDARD)
        version_terms = PlanVersion.objects.create(
            plan=plan,
            status=PlanVersionStatus.APPROVED,
            effective_at=now - timedelta(days=2),
            approved_by=self.customer,
            approved_at=now - timedelta(days=2),
            price_minor=1,
            duration_days=1,
        )
        SubscriptionPeriod.objects.create(
            user=self.first,
            plan_version=version_terms,
            payment_reference=uuid4(),
            starts_at=now - timedelta(days=2),
            ends_at=now - timedelta(days=1),
        )
        policy = BillingPolicyVersion.objects.create(
            state=PolicyState.ACTIVE,
            executor_paid_access_enforced=True,
            activated_at=now,
        )
        BillingConfiguration.objects.update_or_create(
            pk=CONFIG_ID, defaults={"active_policy": policy}
        )
        with self.assertRaises(DomainError) as denied:
            self.accept(pending, self.first, "entitlement-denied")
        self.assertEqual(denied.exception.error_code, "ENTITLEMENT_REQUIRED")
        pending.refresh_from_db()
        self.assertFalse(pending.assignments.exists())

        for key, command in (
            ("entitlement-arrive", commands.arrive),
            ("entitlement-start", commands.start),
        ):
            version = command(
                existing.pk, actor=self.first, expected_version=version, idempotency_key=key
            ).status_version
        commands.complete(
            existing.pk,
            actor=self.first,
            expected_version=version,
            idempotency_key="entitlement-finish",
            report="Работа завершена",
        )
        existing.refresh_from_db()
        self.assertEqual(existing.status, OrderStatus.AWAITING_CONFIRMATION)

    def test_starting_scheduled_visit_early_cannot_take_previous_reserved_slot(self):
        now = timezone.now()
        earlier = self.publish(
            "earlier", scheduled=(now + timedelta(minutes=4), now + timedelta(minutes=10))
        )
        next_visit = self.publish(
            "next", scheduled=(now + timedelta(minutes=10), now + timedelta(minutes=20))
        )
        self.accept(earlier, self.first, "accept-earlier")
        version = self.accept(next_visit, self.first, "accept-next").status_version
        with self.assertRaises(DomainError) as overlap:
            commands.en_route(
                next_visit.pk,
                actor=self.first,
                expected_version=version,
                idempotency_key="early",
            )
        self.assertEqual(overlap.exception.error_code, "EXECUTOR_BUSY")
        next_visit.refresh_from_db()
        self.assertEqual(next_visit.status, OrderStatus.ASSIGNED)
        self.assertEqual(
            next_visit.assignments.get().reservation.period.lower, next_visit.scheduled_at
        )

    def test_accepted_scheduled_visit_cannot_first_start_after_its_interval(self):
        start = timezone.now() + timedelta(minutes=2)
        end = start + timedelta(minutes=3)
        order = self.publish("closed-window", scheduled=(start, end))
        with patch(
            "hyzmat.orders.commands.timezone.now", return_value=start + timedelta(seconds=1)
        ):
            result = self.accept(order, self.first, "accept-inside-window")

        with (
            patch("hyzmat.orders.commands.timezone.now", return_value=end),
            self.assertRaises(DomainError) as expired,
        ):
            commands.arrive(
                order.pk,
                actor=self.first,
                expected_version=result.status_version,
                idempotency_key="arrive-outside-window",
            )
        self.assertEqual(expired.exception.error_code, "INVALID_TRANSITION")
        self.assertEqual(Order.objects.get(pk=order.pk).status, OrderStatus.ASSIGNED)
