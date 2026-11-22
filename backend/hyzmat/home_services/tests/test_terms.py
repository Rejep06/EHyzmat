from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from hyzmat.catalog.models import AssignmentMode, Category, CategoryGroup, PricingModel, Workflow
from hyzmat.core.errors import DomainError
from hyzmat.geo.models import City, Region, RegionKind
from hyzmat.orders.models import Order, OrderAssignment, OrderStatus, SearchRound

from .. import services
from ..models import (
    AgreementAcceptance,
    AgreementKind,
    AgreementSide,
    HomeServicePhase,
)


class HomeAgreementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        accounts = get_user_model().objects
        cls.client_actor = accounts.create_user("+99366123456")
        cls.executor = accounts.create_user("+99367123456")
        cls.group = CategoryGroup.objects.create(code="home-fixtures", name_ru="Дом", name_tk="Öý")
        cls.plumbing = cls.category("plumbing")
        cls.cleaning = cls.category("cleaning")
        region = Region.objects.create(
            code="test-region", kind=RegionKind.VELAYAT, name_ru="Регион", name_tk="Welaýat"
        )
        cls.city = City.objects.create(
            region=region, code="test-city", name_ru="Город", name_tk="Şäher"
        )

    @classmethod
    def category(cls, code):
        return Category.objects.create(
            group=cls.group,
            code=code,
            workflow=Workflow.HOME_SERVICE,
            name_ru=code,
            name_tk=code,
        )

    def draft(self, pricing_model=PricingModel.FIXED, *, category=None):
        return Order.objects.create(
            client=self.client_actor,
            category=category or self.plumbing,
            city=self.city,
            workflow=Workflow.HOME_SERVICE,
            assignment_mode=AssignmentMode.DIRECT,
            pricing_model=pricing_model,
        )

    def initialize(self, order, terms, **detail):
        services.initialize(
            order,
            {"description": "Заявка на бытовую услугу", "address": "Личный адрес", **detail},
            terms,
        )

    def assign(self, order):
        now = timezone.now()
        round_ = SearchRound.objects.create(
            order=order,
            number=1,
            assignment_mode=order.assignment_mode,
            agreement_version=order.pending_agreement_version,
            started_at=now,
            expires_at=now + timedelta(minutes=10),
        )
        OrderAssignment.objects.create(
            order=order, search_round=round_, executor=self.executor, assigned_at=now
        )
        services.accept_assignment_terms(order, self.executor, order.pending_agreement_version)
        order.status = OrderStatus.ARRIVED
        order.save(update_fields=["status"])

    def diagnostic_order(self):
        order = self.draft(PricingModel.DIAGNOSTIC_THEN_QUOTE)
        self.initialize(order, {"diagnostic_fee_minor": 250})
        self.assign(order)
        services.start_work(order, self.executor)
        order.status = OrderStatus.IN_PROGRESS
        order.save(update_fields=["status"])
        return order

    def propose_repair(self, order):
        return services.propose_agreement(
            order_id=order.pk,
            actor=self.executor,
            expected_version=order.status_version,
            idempotency_key="repair-proposal",
            terms={
                "scope": "Замена детали",
                "amount_minor": 900,
                "diagnostic_report": "Деталь требуется заменить",
                "line_items": [
                    {"kind": "WORK", "description": "Работа", "amount_minor": 600},
                    {"kind": "MATERIAL", "description": "Деталь", "amount_minor": 300},
                ],
            },
        )

    def test_diagnostic_visit_cannot_expand_into_repair_without_client_acceptance(self):
        order = self.diagnostic_order()
        visit = order.agreements.get(version=1)
        self.assertEqual(visit.kind, AgreementKind.DIAGNOSTIC_VISIT)
        self.assertIsNone(visit.snapshot["work_amount_minor"])
        self.assertEqual(set(visit.acceptances.values_list("side", flat=True)), set(AgreementSide))
        self.propose_repair(order)
        order.refresh_from_db()
        repair = order.agreements.get(version=2)
        self.assertEqual(order.active_agreement_version, 1)
        self.assertEqual(repair.snapshot["diagnostic_fee_minor"], 250)
        self.assertEqual(repair.snapshot["work_amount_minor"], 900)
        self.assertEqual(repair.acceptances.get().side, AgreementSide.EXECUTOR)
        with self.assertRaises(DomainError) as error:
            services.start_work(order, self.executor)
        self.assertEqual(error.exception.error_code, "AGREEMENT_NOT_ACCEPTED")
        with self.assertRaises(DomainError):
            services.resolve_agreement(
                agreement_id=repair.pk,
                actor=self.executor,
                expected_version=order.status_version,
                idempotency_key="executor-self-accept",
                accept=True,
            )

        services.resolve_agreement(
            agreement_id=repair.pk,
            actor=self.client_actor,
            expected_version=order.status_version,
            idempotency_key="approve-repair",
            accept=True,
        )
        order.refresh_from_db()
        self.assertEqual(order.active_agreement_version, 2)
        self.assertEqual(order.home_service.phase, HomeServicePhase.WORK_APPROVED)
        services.start_work(order, self.executor)
        self.assertEqual(order.home_service.phase, HomeServicePhase.WORK_IN_PROGRESS)
        services.complete_work(order, self.executor, "")
        self.assertEqual(order.home_service.phase, HomeServicePhase.REPORTED)
        self.assertFalse(order.home_service.diagnostics_only_completed)
        visit.refresh_from_db()
        self.assertEqual(visit.amount_minor, 250)
        self.assertEqual(visit.scope, "Заявка на бытовую услугу")

    def test_declined_repair_preserves_diagnostic_obligation(self):
        order = self.diagnostic_order()
        self.propose_repair(order)
        order.refresh_from_db()
        proposal = order.agreements.get(version=2)
        services.resolve_agreement(
            agreement_id=proposal.pk,
            actor=self.client_actor,
            expected_version=order.status_version,
            idempotency_key="decline-repair",
            accept=False,
        )
        order.refresh_from_db()
        self.assertEqual(order.active_agreement_version, 1)
        self.assertIsNone(order.pending_agreement_version)
        self.assertEqual(order.home_service.phase, HomeServicePhase.DIAGNOSTICS_COMPLETE)
        self.assertEqual(order.agreements.get(version=1).amount_minor, 250)
        proposal.refresh_from_db()
        self.assertIsNotNone(proposal.rejected_at)
        self.assertEqual(proposal.rejected_by, self.client_actor)
        self.assertEqual(proposal.acceptances.count(), 1)
        services.complete_work(order, self.executor, "")
        self.assertTrue(order.home_service.diagnostics_only_completed)
        services.confirm_completion(order, self.client_actor, True, "Нужно уточнение")
        self.assertEqual(order.home_service.phase, HomeServicePhase.PROBLEM_REPORTED)

    def test_cleaning_scope_uses_supplied_details_and_never_derives_price(self):
        order = self.draft(category=self.cleaning)
        self.initialize(
            order,
            {"amount_minor": 700},
            cleaning_type="Поддерживающая уборка",
            approximate_area_sq_m=80,
            rooms_count=3,
            provide_supplies=False,
            additional_tasks=["Помыть окна"],
        )
        agreement = order.agreements.get(version=1)
        self.assertEqual(agreement.amount_minor, 700)
        self.assertEqual(agreement.snapshot["approximate_area_sq_m"], 80)
        self.assertEqual(agreement.snapshot["additional_tasks"], ["Помыть окна"])
        self.assertFalse(agreement.snapshot["provide_supplies"])
        self.assertEqual(agreement.acceptances.get().side, AgreementSide.CLIENT)
        with self.assertRaises(DomainError):
            self.initialize(self.draft(category=self.cleaning), {"amount_minor": 700})
        with self.assertRaises(DomainError), transaction.atomic():
            self.initialize(self.draft(), {"amount_minor": 700.0})

    def test_agreement_snapshot_and_signed_items_are_immutable_at_database_boundary(self):
        order = self.draft()
        self.initialize(
            order,
            {
                "amount_minor": 700,
                "line_items": [{"kind": "WORK", "description": "Работа", "amount_minor": 700}],
            },
        )
        self.assign(order)
        agreement = order.agreements.get(version=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            order.agreements.filter(pk=agreement.pk).update(amount_minor=999)
        with self.assertRaises(IntegrityError), transaction.atomic():
            agreement.line_items.update(amount_minor=999)
        with self.assertRaises(IntegrityError), transaction.atomic():
            agreement.line_items.create(
                position=2, kind="WORK", description="Доплата", amount_minor=1
            )
        with self.assertRaises(IntegrityError), transaction.atomic():
            AgreementAcceptance.objects.filter(agreement=agreement).update(actor=self.executor)
        agreement.refresh_from_db()
        self.assertEqual(agreement.amount_minor, 700)
        self.assertEqual(agreement.line_items.get().amount_minor, 700)

    def test_explicit_reopen_requires_a_new_executor_acceptance(self):
        order = self.draft()
        order.custom_fields = {"fixture_code": "part-1"}
        order.save(update_fields=["custom_fields"])
        self.initialize(order, {"amount_minor": 700})
        self.assign(order)
        first = order.agreements.get(version=1)
        order.assignments.update(released_at=timezone.now())

        services.reopen_terms(order)

        self.assertIsNone(order.active_agreement_version)
        self.assertEqual(order.pending_agreement_version, 2)
        second = order.agreements.get(version=2)
        self.assertEqual(first.acceptances.count(), 2)
        self.assertEqual(second.acceptances.get().side, AgreementSide.CLIENT)
        self.assertEqual(second.snapshot_hash, first.snapshot_hash)
        self.assertEqual(second.snapshot["custom_fields"], {"fixture_code": "part-1"})
        with self.assertRaises(DomainError) as error:
            services.accept_assignment_terms(order, self.executor, 1)
        self.assertEqual(error.exception.error_code, "AGREEMENT_NOT_ACCEPTED")
