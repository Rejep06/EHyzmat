import time
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from hyzmat.access_control.authentication import ADMIN_SESSION
from hyzmat.access_control.models import Permission, Role, RoleGrant, Scope
from hyzmat.billing.models import Plan, PlanCode, PlanVersion
from hyzmat.catalog.models import AssignmentMode, Category, CategoryGroup, PricingModel, Workflow
from hyzmat.geo.models import City, Region, RegionKind
from hyzmat.home_services.models import AgreementKind, OrderAgreement
from hyzmat.orders.models import Order, OrderAssignment, OrderStatus, SearchRound
from hyzmat.payments.models import (
    PaymentEventKind,
    PaymentEventOutcome,
    PaymentIntent,
    PaymentIntentStatus,
    PaymentRefund,
    PaymentTransaction,
    PaymentWebhookEvent,
)

from ..models import (
    CategoryAllocationWeight,
    RevenueAllocationRuleVersion,
    RevenueCalculation,
    RewardAccrual,
    SettlementLine,
)
from ..services import (
    ACCRUALS_MANAGE,
    ACCRUALS_READ,
    REPORTS_READ,
    RULES_MANAGE,
    SETTLEMENTS_MANAGE,
)

ADMIN = "/api/v1/admin/finance"
REWARDS = f"{ADMIN}/rewards"


def sign_in(user):
    client = APIClient()
    client.force_authenticate(user)
    session = client.session
    session[ADMIN_SESSION] = {"reauthenticated_at": int(time.time())}
    session.save()
    return client


def grant(user, role, codes, *, region=None, category=None):
    scope, _ = Scope.objects.get_or_create(region_id=region, category_id=category)
    row = RoleGrant.objects.create(
        user=user,
        role=role,
        scope=scope,
        starts_at=timezone.now() - timedelta(days=10),
        reason="Synthetic grant",
    )
    row.permissions.add(*(Permission.objects.get_or_create(code=code)[0] for code in codes))
    return row


class RewardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.owner = users.create(phone="+99365000281")
        cls.customer = users.create(phone="+99365000282")
        cls.executor = users.create(phone="+99365000283")
        cls.manager = users.create(phone="+99365000284")
        cls.viewer = users.create(phone="+99365000285")
        cls.other_manager = users.create(phone="+99365000286")
        cls.group = CategoryGroup.objects.create(
            code="finance-tests", name_ru="Finances", name_tk="Finances"
        )
        cls.category = cls._category("finance-test-one")
        cls.other_category = cls._category("finance-test-two")
        cls.city = cls._city("finance-city-one")
        cls.other_city = cls._city("finance-city-two")
        grant(
            cls.owner,
            Role.SUPER_ADMIN,
            [RULES_MANAGE, ACCRUALS_MANAGE, ACCRUALS_READ, REPORTS_READ, SETTLEMENTS_MANAGE],
        )
        grant(cls.manager, Role.CATEGORY_MANAGER, [ACCRUALS_READ], category=cls.category.pk)
        grant(
            cls.other_manager,
            Role.CATEGORY_MANAGER,
            [ACCRUALS_READ],
            category=cls.other_category.pk,
        )
        grant(
            cls.viewer,
            Role.FINANCE_VIEWER,
            [REPORTS_READ],
            region=cls.city.region_id,
            category=cls.category.pk,
        )
        grant(
            cls.viewer,
            Role.FINANCE_VIEWER,
            [REPORTS_READ],
            region=cls.other_city.region_id,
            category=cls.other_category.pk,
        )
        plan, _ = Plan.objects.get_or_create(code=PlanCode.EXECUTOR_STANDARD)
        cls.plan_version = PlanVersion.objects.create(
            plan=plan, price_minor=10_000, duration_days=30
        )

    @classmethod
    def _category(cls, code):
        return Category.objects.create(
            group=cls.group,
            code=code,
            name_ru=code,
            name_tk=code,
            workflow=Workflow.HOME_SERVICE,
        )

    @classmethod
    def _city(cls, code):
        region = Region.objects.create(
            code=code,
            name_ru=code,
            name_tk=code,
            kind=RegionKind.VELAYAT,
        )
        return City.objects.create(region=region, code=code, name_ru=code, name_tk=code)

    def setUp(self):
        self.admin = sign_in(self.owner)
        self.base = timezone.now()
        self.period = {
            "start_at": (self.base - timedelta(days=1)).isoformat(),
            "end_at": (self.base + timedelta(days=1)).isoformat(),
        }

    def _post(self, path, data, *, key=None, etag=None, client=None):
        headers = {"Idempotency-Key": str(key or uuid4())}
        if etag:
            headers["If-Match"] = etag
        return (client or self.admin).post(path, data, format="json", headers=headers)

    def _rule(self, *, offset_minutes=120, share=6_000):
        effective = self.base - timedelta(minutes=offset_minutes)
        with patch(
            "hyzmat.partner_rewards.services.timezone.now",
            return_value=effective - timedelta(days=1),
        ):
            created = self._post(
                f"{REWARDS}/rules",
                {
                    "effective_at": effective.isoformat(),
                    "terms_reference": "Synthetic approval reference",
                    "reason": "Synthetic contract rule",
                    "weights": [
                        {
                            "category_id": str(self.category.pk),
                            "revenue_weight_bps": share,
                            "reward_rate_bps": 1_250,
                        },
                        {
                            "category_id": str(self.other_category.pk),
                            "revenue_weight_bps": 2_000,
                            "reward_rate_bps": 0,
                        },
                    ],
                },
            )
            self.assertEqual(created.status_code, 201, created.json())
            rule_id = created.json()["id"]
            approved = self._post(
                f"{REWARDS}/rules/{rule_id}/approve",
                {
                    "reason": "Approve synthetic rule",
                },
                etag=created["ETag"],
            )
        self.assertEqual(approved.status_code, 200, approved.json())
        self.assertEqual(approved.json()["basis"], "CONFIRMED_NET_SUBSCRIPTIONS")
        self.assertEqual(approved["ETag"], '"2"')
        return rule_id

    def _payment(self):
        confirmed_at = self.base - timedelta(hours=1)
        intent = PaymentIntent.objects.create(
            user=self.executor,
            plan_version=self.plan_version,
            key=uuid4(),
            provider="test",
            payee="synthetic-payee",
            amount_minor=10_000,
            is_test=True,
            created_at=confirmed_at - timedelta(seconds=1),
            expires_at=confirmed_at + timedelta(minutes=10),
            status=PaymentIntentStatus.CONFIRMED,
        )
        event = PaymentWebhookEvent.objects.create(
            intent=intent,
            provider="test",
            external_event_id=str(uuid4()),
            external_transaction_id=str(uuid4()),
            kind=PaymentEventKind.CAPTURED,
            amount_minor=10_000,
            currency="TMT",
            payee=intent.payee,
            fee_minor=500,
            insurance_transit_minor=1_000,
            fingerprint="0" * 64,
            occurred_at=confirmed_at,
            outcome=PaymentEventOutcome.APPLIED,
        )
        return PaymentTransaction.objects.create(
            intent=intent,
            event=event,
            provider="test",
            external_transaction_id=event.external_transaction_id,
            amount_minor=10_000,
            fee_minor=500,
            insurance_transit_minor=1_000,
            currency="TMT",
            confirmed_at=confirmed_at,
            is_test=True,
        )

    def _refund(self, payment):
        confirmed_at = self.base - timedelta(minutes=5)
        event = PaymentWebhookEvent.objects.create(
            intent=payment.intent,
            provider="test",
            external_event_id=str(uuid4()),
            external_transaction_id=payment.external_transaction_id,
            external_refund_id=str(uuid4()),
            kind=PaymentEventKind.REFUNDED,
            amount_minor=4_000,
            currency="TMT",
            payee=payment.intent.payee,
            fingerprint="1" * 64,
            occurred_at=confirmed_at,
            outcome=PaymentEventOutcome.APPLIED,
        )
        return PaymentRefund.objects.create(
            payment=payment,
            event=event,
            provider="test",
            external_refund_id=event.external_refund_id,
            amount_minor=4_000,
            currency="TMT",
            confirmed_at=confirmed_at,
            is_test=True,
        )

    def test_unknown_rule_field_returns_controlled_bad_request(self):
        response = self._post(f"{REWARDS}/rules", {"unknown_field": "synthetic"})
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.json()["error"]["code"], "BAD_REQUEST")
        self.assertFalse(RevenueAllocationRuleVersion.objects.exists())

    def test_approved_rule_refund_and_external_settlement_are_immutable(self):
        payment = self._payment()
        query = {"payment_id": str(payment.pk)}
        url = f"{REWARDS}/calculations"
        self.assertEqual(self.admin.get(f"{url}/preview", query).status_code, 409)
        rule_id = self._rule()
        with self.assertRaises(IntegrityError), transaction.atomic():
            CategoryAllocationWeight.objects.filter(rule_id=rule_id).update(revenue_weight_bps=1)
        preview = self.admin.get(f"{url}/preview", query)
        self.assertEqual(preview.status_code, 200, preview.json())
        self.assertEqual(preview.json()["net_after_minor"], 8_500)
        self.assertEqual(sum(item["reward_minor"] for item in preview.json()["lines"]), 637)

        key = uuid4()
        payload = {
            **query,
            "rule_id": rule_id,
            "reason": "Post reviewed calculation",
            "preview_hash": preview.json()["preview_hash"],
        }
        self.assertEqual(self._post(url, {**payload, "preview_hash": "0" * 64}).status_code, 412)
        first = self._post(url, payload, key=key)
        self.assertEqual(first.status_code, 201, first.json())
        self.assertEqual(self._post(url, payload, key=key).json(), first.json())
        self.assertEqual(self._post(url, payload).status_code, 409)
        with self.assertRaises(IntegrityError), transaction.atomic():
            RewardAccrual.objects.update(amount_minor=12)

        self._rule(offset_minutes=20, share=5_000)
        refund = self._refund(payment)
        adjustment = self.admin.get(f"{url}/preview", {**query, "refund_id": str(refund.pk)})
        self.assertEqual(adjustment.status_code, 200, adjustment.json())
        correction = self._post(
            url,
            {
                **payload,
                "refund_id": str(refund.pk),
                "preview_hash": adjustment.json()["preview_hash"],
            },
        )
        self.assertEqual(correction.status_code, 201, correction.json())
        self.assertEqual(correction.json()["rule_id"], rule_id)
        self.assertEqual(correction.json()["net_after_minor"], 4_500)
        self.assertEqual(RevenueCalculation.objects.count(), 2)
        self.assertEqual(
            set(RewardAccrual.objects.values_list("amount_minor", flat=True)), {637, -300}
        )

        synthetic = {"synthetic_only": "true"}
        manager_rows = sign_in(self.manager).get(f"{REWARDS}/accruals", synthetic).json()["results"]
        self.assertEqual(len(manager_rows), 2)
        self.assertEqual(
            sign_in(self.other_manager).get(f"{REWARDS}/accruals", synthetic).json()["results"], []
        )
        settlement = {
            "accrual_ids": [row["id"] for row in manager_rows],
            "external_reference": "synthetic-settlement-01",
            "document_reference": "synthetic-document-01",
            "confirmed_at": self.base.isoformat(),
            "amount_minor": 337,
            "reason": "Record synthetic external evidence",
        }
        receipt = self._post(f"{REWARDS}/settlements", settlement)
        self.assertEqual(receipt.status_code, 201, receipt.json())
        self.assertEqual(SettlementLine.objects.count(), 2)
        self.assertEqual(self._post(f"{REWARDS}/settlements", settlement).status_code, 409)
        real = self.admin.get(f"{ADMIN}/reports", self.period)
        self.assertEqual(real.status_code, 200, real.json())
        self.assertEqual(real.json()["platform"]["receipts_minor"], 0)
        report = self.admin.get(f"{ADMIN}/reports", self.period | synthetic)
        self.assertEqual(report.status_code, 200, report.json())
        self.assertIsNone(report.json()["service_activity"])
        self.assertEqual(
            report.json()["platform"],
            {
                "receipts_minor": 10_000,
                "refunds_minor": 4_000,
                "fees_minor": 500,
                "insurance_transit_minor": 1_000,
                "net_platform_revenue_minor": 4_500,
                "allocated_minor": 3_600,
                "unallocated_minor": 900,
                "manager_accruals_minor": 337,
                "external_settlements_minor": 337,
            },
        )

    def _order(self, *, category, city, amount):
        order = Order.objects.create(
            client=self.customer,
            category=category,
            city=city,
            status=OrderStatus.COMPLETED,
            workflow=Workflow.HOME_SERVICE,
            assignment_mode=AssignmentMode.DIRECT,
            pricing_model=PricingModel.NEGOTIATED,
            search_round=1,
            active_agreement_version=1,
        )
        search = SearchRound.objects.create(
            order=order,
            number=1,
            agreement_version=1,
            assignment_mode=AssignmentMode.DIRECT,
            started_at=self.base - timedelta(minutes=10),
            expires_at=self.base + timedelta(minutes=10),
        )
        OrderAssignment.objects.create(
            order=order,
            search_round=search,
            executor=self.executor,
            assigned_at=self.base - timedelta(minutes=5),
            released_at=self.base,
        )
        OrderAgreement.objects.create(
            order=order,
            version=1,
            amount_minor=amount,
            proposed_by=self.executor,
            kind=AgreementKind.WORK,
            scope="synthetic work",
            snapshot={},
            snapshot_hash="0" * 64,
        )
        return order

    def test_scoped_order_metrics_never_enter_platform_cash_and_require_mfa(self):
        order = self._order(category=self.category, city=self.city, amount=500)
        self._order(category=self.other_category, city=self.other_city, amount=700)
        self._order(category=self.category, city=self.other_city, amount=900)
        path = f"/api/v1/orders/{order.pk}/reported-service-payment"
        customer = sign_in(self.customer)
        executor = sign_in(self.executor)
        self.assertEqual(
            self._post(path, {"amount_minor": 530}, client=customer, etag='"1"').status_code, 404
        )
        key = uuid4()
        recorded = self._post(path, {"amount_minor": 530}, client=executor, key=key, etag='"1"')
        self.assertEqual(recorded.status_code, 201, recorded.json())
        self.assertFalse(recorded.json()["bank_verified"])
        replay = self._post(path, {"amount_minor": 530}, client=executor, key=key, etag='"1"')
        self.assertEqual(replay.json(), recorded.json())
        self.assertEqual(
            self._post(
                path, {"amount_minor": 999}, client=executor, key=key, etag='"1"'
            ).status_code,
            409,
        )
        scoped = self.period | {
            "region_id": str(self.city.region_id),
            "category_id": str(self.category.pk),
        }
        viewer = sign_in(self.viewer)
        response = viewer.get(f"{ADMIN}/reports", scoped)
        self.assertEqual(response.status_code, 200, response.json())
        self.assertIsNone(response.json()["platform"])
        self.assertEqual(
            response.json()["service_activity"],
            {
                "completed_orders": 1,
                "completed_orders_with_agreed_amount": 1,
                "completed_order_agreed_amount_minor": 500,
                "executor_reported_payments": 1,
                "executor_reported_amount_minor": 530,
            },
        )
        self.assertEqual(
            viewer.get(
                f"{ADMIN}/reports", scoped | {"region_id": str(self.other_city.region_id)}
            ).status_code,
            403,
        )
        self.assertEqual(viewer.get(f"{ADMIN}/reports", self.period).status_code, 403)
        platform = self.admin.get(f"{ADMIN}/reports", self.period).json()["platform"]
        self.assertEqual(platform["receipts_minor"], 0)
        session = self.admin.session
        session[ADMIN_SESSION] = {"reauthenticated_at": 0}
        session.save()
        self.assertEqual(
            self.admin.get(f"{ADMIN}/reports", self.period).json()["error"]["code"],
            "ADMIN_REAUTH_REQUIRED",
        )
