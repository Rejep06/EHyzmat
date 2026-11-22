from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import NotFound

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
from hyzmat.core.errors import DomainError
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
from hyzmat.orders import commands
from hyzmat.orders.models import Order, OrderStatus
from hyzmat.taxi import offers, services
from hyzmat.taxi.models import Offer, OfferStatus, TaxiAgreementSide, TaxiOutcome
from hyzmat.taxi_tracking.services import record_taxi_point


class TaxiTermsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.passenger = users.create_user("+99366123456")
        cls.driver = users.create_user("+99367123456")
        cls.other_driver = users.create_user("+99368123456")
        region = Region.objects.create(
            code="taxi-region",
            kind=RegionKind.VELAYAT,
            name_ru="Регион",
            name_tk="Sebit",
            is_launched=True,
            source_reference="Test fixture",
        )
        cls.city = City.objects.create(
            region=region,
            code="taxi-city",
            name_ru="Город",
            name_tk="Şäher",
            is_launched=True,
            source_reference="Test fixture",
        )
        group = CategoryGroup.objects.create(
            code="taxi-group", name_ru="Такси", name_tk="Taksi", is_published=True
        )
        cls.category = Category.objects.create(
            group=group,
            code="test-taxi",
            workflow=Workflow.TAXI,
            name_ru="Такси",
            name_tk="Taksi",
            is_published=True,
        )
        cls.category.current_config = CategoryWorkflowConfig.objects.create(
            category=cls.category,
            assignment_modes=[AssignmentMode.FIRST_AVAILABLE, AssignmentMode.BIDDING],
            default_assignment_mode=AssignmentMode.FIRST_AVAILABLE,
            pricing_models=[PricingModel.FIXED, PricingModel.NEGOTIATED],
        )
        cls.category.save(update_fields=["current_config"])
        CategoryAvailability.objects.create(category=cls.category, region=region, is_enabled=True)
        cls.vehicle_requirement = CategoryRequirement.objects.create(
            category=cls.category,
            code="vehicle",
            kind=RequirementKind.VEHICLE,
            name_ru="Автомобиль",
            name_tk="Ulag",
        )
        cls.service = cls.approve_driver(cls.driver)
        cls.other_service = cls.approve_driver(cls.other_driver)

    @classmethod
    def approve_driver(cls, driver):
        profile = ExecutorProfile.objects.create(
            user=driver, display_name="Водитель", home_city=cls.city
        )
        profile.identity_approved_case = VerificationCase.objects.create(
            profile=profile,
            region=cls.city.region,
            kind=VerificationKind.IDENTITY,
            state=VerificationState.APPROVED,
        )
        profile.save(update_fields=["identity_approved_case"])
        vehicle = Vehicle.objects.create(
            profile=profile,
            make="Example",
            model="Example",
            color="white",
            passenger_capacity=4,
            luggage_capacity=2,
        )
        service = ExecutorService.objects.create(
            profile=profile,
            category=cls.category,
            city=cls.city,
            vehicle=vehicle,
            pricing_model=PricingModel.FIXED,
            is_active=True,
        )
        service.approved_case = VerificationCase.objects.create(
            profile=profile,
            service=service,
            region=cls.city.region,
            category=cls.category,
            kind=VerificationKind.CATEGORY,
            state=VerificationState.APPROVED,
        )
        service.save(update_fields=["approved_case"])
        proof = VerificationDocument.objects.create(
            case=service.approved_case,
            requirement=cls.vehicle_requirement,
            content_type="image/png",
            size_bytes=1,
            digest="a" * 64,
        )
        Qualification.objects.create(
            case=service.approved_case, requirement=cls.vehicle_requirement, proof=proof
        )
        return service

    def put_available(self, driver, service):
        now = timezone.now()
        AvailabilitySession.objects.create(
            service=service, starts_at=now, expires_at=now + timedelta(minutes=10)
        )
        record_taxi_point(
            driver,
            client_point_id=uuid4(),
            service_id=service.pk,
            latitude=37.95,
            longitude=58.38,
            accuracy_m=12,
            captured_at=now,
            consent=True,
        )

    def draft(self, *, mode=AssignmentMode.FIRST_AVAILABLE, **overrides):
        payload = {
            "category_id": self.category.pk,
            "city_id": self.city.pk,
            "assignment_mode": mode,
            "pricing_model": (
                PricingModel.NEGOTIATED if mode == AssignmentMode.BIDDING else PricingModel.FIXED
            ),
            "workflow": Workflow.TAXI,
            "detail": {
                "pickup": {"address": "Частный адрес", "latitude": 37.95, "longitude": 58.38},
                "dropoff": {"landmark": "Книжный магазин"},
                "passenger_count": 2,
                "luggage_count": 1,
            },
            "terms": {"amount_minor": 1800},
            **overrides,
        }
        result = commands.create(actor=self.passenger, idempotency_key=str(uuid4()), **payload)
        return Order.objects.get(pk=result.order_id)

    def searching(self, *, mode=AssignmentMode.FIRST_AVAILABLE):
        self.put_available(self.driver, self.service)
        self.put_available(self.other_driver, self.other_service)
        order = self.draft(mode=mode)
        commands.publish(
            order.pk,
            actor=self.passenger,
            expected_version=order.status_version,
            idempotency_key="publish",
        )
        order.refresh_from_db()
        self.assertEqual(order.invitations.count(), 2)
        return order

    def assigned(self):
        order = self.searching()
        commands.accept_order(
            order.pk,
            actor=self.driver,
            expected_version=order.status_version,
            idempotency_key="accept",
            search_round=order.search_round,
            agreement_version=order.pending_agreement_version,
        )
        order.refresh_from_db()
        return order

    def transition(self, order, command, **kwargs):
        receipt = command(
            order.pk,
            actor=self.driver,
            expected_version=order.status_version,
            idempotency_key=str(uuid4()),
            **kwargs,
        )
        order.refresh_from_db()
        return receipt

    def propose(self, order, actor, **terms):
        services.propose_agreement(
            order_id=order.pk,
            actor=actor,
            expected_version=order.status_version,
            idempotency_key=str(uuid4()),
            terms=terms,
        )
        order.refresh_from_db()
        return order.taxi_agreements.get(version=order.pending_agreement_version)

    def resolve(self, order, proposal, actor, *, accept):
        services.resolve_agreement(
            agreement_id=proposal.pk,
            actor=actor,
            expected_version=order.status_version,
            idempotency_key=str(uuid4()),
            accept=accept,
        )
        order.refresh_from_db()

    def make_offer(self, order, driver, *, amount, key):
        return offers.make_offer(
            order_id=order.pk,
            actor=driver,
            expected_version=order.status_version,
            idempotency_key=key,
            search_round=order.search_round,
            agreement_version=order.pending_agreement_version,
            amount_minor=amount,
            eta_seconds=180,
        )

    def select_offer(self, order, offer, *, agreement_version, actor=None):
        return offers.select_offer(
            order_id=order.pk,
            actor=actor or self.passenger,
            expected_version=order.status_version,
            idempotency_key=str(uuid4()),
            offer_id=offer.pk,
            search_round=order.search_round,
            agreement_version=agreement_version,
        )

    def assert_domain_code(self, code, action, *args, **kwargs):
        with self.assertRaises(DomainError) as ctx:
            action(*args, **kwargs)
        self.assertEqual(ctx.exception.error_code, code)

    def test_exact_quick_order_terms_and_counterparty_confirmed_revisions(self):
        order = self.assigned()
        first = order.taxi_agreements.get(version=1)
        self.assertEqual(order.active_agreement_version, 1)
        self.assertEqual(first.amount_minor, 1800)
        self.assertEqual(order.taxi.vehicle_snapshot["id"], str(self.service.vehicle_id))
        self.assertEqual(
            set(first.acceptances.values_list("side", "actor_id")),
            {
                (TaxiAgreementSide.CLIENT, self.passenger.pk),
                (TaxiAgreementSide.EXECUTOR, self.driver.pk),
            },
        )

        with self.assertRaises(NotFound):
            self.propose(order, self.other_driver, amount_minor=2200)
        proposed = self.propose(order, self.driver, amount_minor=2200, dropoff={"address": "Музей"})
        self.assertEqual(order.active_agreement_version, 1)
        self.assertEqual(order.taxi.dropoff["landmark"], "Книжный магазин")
        self.assert_domain_code(
            "INVALID_TRANSITION", self.resolve, order, proposed, self.driver, accept=True
        )
        self.resolve(order, proposed, self.passenger, accept=False)
        self.assertEqual(order.active_agreement_version, 1)
        self.assertIsNone(order.pending_agreement_version)
        proposed.refresh_from_db()
        self.assertEqual(proposed.rejected_by_id, self.passenger.pk)

        proposed = self.propose(order, self.driver, amount_minor=2100, dropoff={"address": "Музей"})
        self.resolve(order, proposed, self.passenger, accept=True)
        self.assertEqual(order.active_agreement_version, proposed.version)
        self.assertEqual(order.taxi.dropoff["address"], "Музей")
        first.refresh_from_db()
        self.assertEqual(first.snapshot["dropoff"]["landmark"], "Книжный магазин")
        self.assertEqual(first.amount_minor, 1800)

        for mutate in (
            lambda: order.taxi_agreements.filter(pk=first.pk).update(amount_minor=2500),
            lambda: first.acceptances.update(accepted_at=timezone.now()),
            lambda: order.taxi_agreements.filter(pk=first.pk).update(
                rejected_at=timezone.now(), rejected_by=self.driver
            ),
        ):
            with self.assertRaises(IntegrityError), transaction.atomic():
                mutate()

    def test_early_end_preserves_unconfirmed_amount_and_releases_capacity(self):
        order = self.assigned()
        self.assert_domain_code("INVALID_TRANSITION", self.transition, order, commands.start)
        for command in (commands.en_route, commands.arrive, commands.start):
            self.transition(order, command)

        self.assert_domain_code(
            "INVALID_TRANSITION", self.propose, order, self.driver, pickup={"address": "Аэропорт"}
        )
        proposed = self.propose(order, self.driver, amount_minor=1200)
        self.assert_domain_code("AGREEMENT_NOT_ACCEPTED", self.transition, order, commands.complete)
        self.transition(
            order,
            commands.complete,
            early_end_reason="Пассажир остановил поездку",
            reported_amount_minor=1200,
        )
        self.assertEqual(order.status, OrderStatus.COMPLETED)
        self.assertEqual(order.taxi.trip_outcome, TaxiOutcome.EARLY_END)
        self.assertEqual(order.taxi.early_end_reason, "Пассажир остановил поездку")
        self.assertLessEqual(order.taxi.en_route_at, order.taxi.arrived_at)
        self.assertLessEqual(order.taxi.arrived_at, order.taxi.started_at)
        self.assertLessEqual(order.taxi.started_at, order.taxi.ended_at)
        self.assertEqual(order.taxi.reported_amount_minor, 1200)
        self.assertIsNone(order.taxi.settled_amount_minor)
        self.assertEqual(order.active_agreement_version, 1)
        self.assertIsNone(order.pending_agreement_version)
        self.assertEqual(proposed.acceptances.count(), 1)
        self.assertIsNotNone(order.assignments.get().reservation.released_at)

    def test_early_end_records_only_the_exact_confirmed_amount(self):
        order = self.assigned()
        for command in (commands.en_route, commands.arrive, commands.start):
            self.transition(order, command)
        proposed = self.propose(order, self.driver, amount_minor=1000)
        self.resolve(order, proposed, self.passenger, accept=True)
        self.transition(
            order, commands.complete, early_end_reason="Пробка", reported_amount_minor=1000
        )
        self.assertEqual(order.taxi.settled_amount_minor, 1000)
        self.assertEqual(
            order.taxi_agreements.get(version=order.active_agreement_version), proposed
        )

    def test_normal_completion_uses_agreed_fare_without_customer_auto_confirmation(self):
        order = self.assigned()
        proposed = self.propose(order, self.passenger, amount_minor=1900)
        self.transition(order, commands.en_route)
        self.transition(order, commands.arrive)
        self.assert_domain_code("AGREEMENT_NOT_ACCEPTED", self.transition, order, commands.start)
        self.resolve(order, proposed, self.driver, accept=True)
        self.transition(order, commands.start)
        self.transition(order, commands.complete, report="Поездка закончена")
        self.assertEqual(order.status, OrderStatus.COMPLETED)
        self.assertEqual(order.taxi.trip_outcome, TaxiOutcome.TRIP_COMPLETED)
        self.assertEqual(order.taxi.settled_amount_minor, 1900)
        self.assertIsNone(order.taxi.reported_amount_minor)
        self.assertIsNone(order.completion_outcome)
        self.assertIsNone(order.completion_due_at)
        self.assertFalse(order.assignments.filter(released_at__isnull=True).exists())

    @override_settings(HYZMAT_TAXI_OFFER_SECONDS=10)
    def test_expired_offer_is_not_selectable_while_invitation_is_live(self):
        order = self.searching(mode=AssignmentMode.BIDDING)
        self.make_offer(order, self.driver, amount=2100, key="offer")
        order.refresh_from_db()
        offer = offers.offers_for(order, self.passenger).get()
        self.assertLess(offer.expires_at, offer.invitation.expires_at)
        with patch("hyzmat.taxi.offers.timezone.now", return_value=offer.expires_at):
            self.assert_domain_code(
                "OFFER_EXPIRED",
                self.select_offer,
                order,
                offer,
                agreement_version=offer.agreement_version,
            )
        self.assertFalse(order.assignments.exists())
        self.assertIsNone(order.active_agreement_version)

    @override_settings(HYZMAT_TAXI_OFFER_SECONDS=10)
    def test_offer_expiry_during_executor_lock_rolls_back_entire_assignment(self):
        from hyzmat.orders.matching import lock_executor

        order = self.searching(mode=AssignmentMode.BIDDING)
        self.make_offer(order, self.driver, amount=2100, key="offer")
        order.refresh_from_db()
        offer = offers.offers_for(order, self.passenger).get()

        with patch("hyzmat.taxi.offers.timezone.now", return_value=timezone.now()) as clock:

            def delayed_executor_lock(executor_id):
                executor = lock_executor(executor_id)
                clock.return_value = offer.expires_at
                return executor

            with patch("hyzmat.orders.matching.lock_executor", side_effect=delayed_executor_lock):
                self.assert_domain_code(
                    "OFFER_EXPIRED",
                    self.select_offer,
                    order,
                    offer,
                    agreement_version=offer.agreement_version,
                )

        order.refresh_from_db()
        offer.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.NEGOTIATING)
        self.assertEqual(offer.status, OfferStatus.OPEN)
        self.assertEqual(offer.agreement.acceptances.count(), 1)
        self.assertFalse(order.assignments.exists())
        self.assertEqual(order.taxi.vehicle_snapshot, {})
        self.assertIsNone(order.search_rounds.get().closed_at)

    def test_multiple_offers_are_private_and_only_explicit_exact_selection_assigns(self):
        order = self.searching(mode=AssignmentMode.BIDDING)
        self.make_offer(order, self.driver, amount=2100, key="first")
        replay = self.make_offer(order, self.driver, amount=2100, key="first")
        self.assertTrue(replay.replayed)
        order.refresh_from_db()
        self.assert_domain_code(
            "INVALID_TRANSITION", self.make_offer, order, self.driver, amount=2200, key="duplicate"
        )
        self.make_offer(order, self.other_driver, amount=1400, key="second")
        order.refresh_from_db()

        self.assertEqual(order.status, OrderStatus.NEGOTIATING)
        self.assertFalse(order.assignments.exists())
        self.assertIsNone(order.active_agreement_version)
        base_version = order.pending_agreement_version
        self.assertEqual(order.taxi_agreements.get(version=base_version).amount_minor, 1800)
        first = offers.offers_for(order, self.driver).get()
        second = offers.offers_for(order, self.other_driver).get()
        self.assertEqual(offers.offers_for(order, self.passenger).count(), 2)
        with self.assertRaises(NotFound):
            self.select_offer(
                order, second, agreement_version=second.agreement_version, actor=self.driver
            )
        self.assert_domain_code(
            "STALE_VERSION", self.select_offer, order, second, agreement_version=base_version
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            Offer.objects.filter(pk=second.pk).update(eta_seconds=10)

        self.select_offer(order, second, agreement_version=second.agreement_version)
        order.refresh_from_db()
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.ASSIGNED)
        self.assertEqual(order.assignments.get().executor_id, self.other_driver.pk)
        self.assertEqual(order.active_agreement_version, second.agreement_version)
        self.assertEqual(
            order.taxi_agreements.get(version=second.agreement_version).amount_minor, 1400
        )
        self.assertEqual(second.agreement.acceptances.count(), 2)
        self.assertEqual(first.agreement.acceptances.count(), 1)
        self.assertEqual(second.status, OfferStatus.SELECTED)
        self.assertEqual(first.status, OfferStatus.CLOSED)

    def test_initial_terms_validate_integer_money_and_points(self):
        for amount in (True, 10.25, -1, None):
            with self.subTest(amount=amount):
                self.assert_domain_code("BAD_REQUEST", self.draft, terms={"amount_minor": amount})

        for point in ({"latitude": 37.95}, {"latitude": float("nan"), "longitude": 58.38}):
            with self.subTest(point=point):
                self.assert_domain_code(
                    "BAD_REQUEST",
                    self.draft,
                    detail={"pickup": point, "dropoff": {"address": "Аэропорт"}},
                )

        order = self.draft(
            detail={"pickup": {"landmark": "У школы"}, "dropoff": {"address": "Аэропорт"}},
            terms={"amount_minor": 0},
        )
        self.assertIsNone(order.taxi.pickup_latitude)
        self.assertEqual(order.taxi_agreements.get().amount_minor, 0)
