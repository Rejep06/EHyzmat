import time
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from redis.exceptions import ConnectionError as RedisConnectionError
from rest_framework.test import APIClient

from hyzmat.access_control.authentication import ADMIN_SESSION
from hyzmat.access_control.models import Action, Permission, Role, RoleGrant, Scope
from hyzmat.accounts.models import User
from hyzmat.audit.models import AuditEvent, AuditExport
from hyzmat.audit.services import capture_scope, record_event, record_sensitive_access
from hyzmat.catalog.models import AssignmentMode, Category, CategoryGroup, PricingModel, Workflow
from hyzmat.geo.models import City, Region, RegionKind
from hyzmat.notifications.heartbeat import (
    HEARTBEAT_KEY,
    HEARTBEAT_TIME_KEY,
    record_worker_heartbeat,
)
from hyzmat.notifications.models import EventTopic, OutboxEvent
from hyzmat.orders.models import Order, OrderStatus

BASE = "/api/v1/admin"
AUDIT = f"{BASE}/audit"
OPERATIONS = f"{BASE}/operations"
EXPORTS = f"{AUDIT}/exports"


class AdminOperationsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = User.objects.create_user("+99365090001")
        cls.operator = User.objects.create_user("+99365090002")
        cls.client_user = User.objects.create_user("+99365090003")
        cls.region_a, cls.region_b = [
            Region.objects.create(
                kind=RegionKind.VELAYAT, code=f"ops-r-{i}", name_ru="Test", name_tk="Test"
            )
            for i in range(2)
        ]
        cls.city_a, cls.city_b = [
            City.objects.create(region=region, code=f"ops-c-{i}", name_ru="Test", name_tk="Test")
            for i, region in enumerate((cls.region_a, cls.region_b))
        ]
        group = CategoryGroup.objects.create(code="ops", name_ru="Test", name_tk="Test")
        cls.cat_x, cls.cat_y = [
            Category.objects.create(
                group=group,
                workflow=Workflow.HOME_SERVICE,
                code=f"ops-{i}",
                name_ru="Test",
                name_tk="Test",
            )
            for i in range(2)
        ]
        actions = (
            Action.ADMIN_AUDIT_READ,
            Action.ADMIN_AUDIT_EXPORT,
            Action.ADMIN_OPERATIONS_READ,
            Action.ORDERS_ADMIN_READ,
        )
        cls.grant1 = cls.grant(cls.staff, cls.region_a.pk, cls.cat_x.pk, actions)
        cls.grant2 = cls.grant(cls.staff, cls.region_b.pk, cls.cat_y.pk, actions)
        cls.grant(cls.operator, None, None, actions)
        cls.order_ax, cls.order_ay, cls.order_by = [
            Order.objects.create(
                client=cls.client_user,
                category=category,
                city=city,
                workflow=Workflow.HOME_SERVICE,
                assignment_mode=AssignmentMode.FIRST_AVAILABLE,
                pricing_model=PricingModel.FIXED,
                status=OrderStatus.SEARCHING,
            )
            for city, category in (
                (cls.city_a, cls.cat_x),
                (cls.city_a, cls.cat_y),
                (cls.city_b, cls.cat_y),
            )
        ]
        cls.visible_ax, cls.outside_ay, cls.visible_by = [
            record_event("orders.example", "Order", order.pk, actor=cls.operator)
            for order in (cls.order_ax, cls.order_ay, cls.order_by)
        ]
        for order in (cls.order_ax, cls.order_ay, cls.order_by):
            OutboxEvent.objects.create(
                topic=EventTopic.ORDER_PUBLISHED,
                entity_id=order.pk,
                order_id=order.pk,
                entity_version=order.status_version,
            )

    @staticmethod
    def grant(user, region, category, actions):
        scope, _ = Scope.objects.get_or_create(region_id=region, category_id=category)
        grant = RoleGrant.objects.create(
            user=user, role=Role.SUPPORT, scope=scope, reason="fixture"
        )
        grant.permissions.add(*(Permission.objects.get_or_create(code=code)[0] for code in actions))
        return grant

    @staticmethod
    def api(user, *, mfa=True):
        client = APIClient()
        client.force_authenticate(user)
        session = client.session
        session[ADMIN_SESSION] = {"reauthenticated_at": time.time() if mfa else 0}
        session.save()
        return client

    def test_audit_and_queue_use_the_same_exact_pairs_before_pagination_and_aggregation(self):
        self.assertEqual(
            capture_scope("Order", self.order_ax.pk), (self.region_a.pk, self.cat_x.pk)
        )
        client = self.api(self.staff)
        first = client.get(AUDIT, {"limit": 1})
        self.assertEqual(first.status_code, 200, first.data)
        token = first.data["next_cursor"]
        second = client.get(AUDIT, {"limit": 1, "cursor": token})
        items = first.data["items"] + second.data["items"]
        self.assertEqual(
            {item["id"] for item in items},
            {
                str(self.visible_ax.pk),
                str(self.visible_by.pk),
            },
        )
        self.assertNotIn("actor", items[0])
        self.assertEqual(client.get(AUDIT, {"resource_id": self.order_ay.pk}).data["items"], [])
        self.assertEqual(client.get(AUDIT, {"limit": 2, "cursor": token}).status_code, 400)
        counts = client.get(f"{OPERATIONS}/queues").json()["queues"]
        self.assertEqual(
            {row["kind"]: row["count"] for row in counts},
            {
                "orders": 2,
                "appointments": None,
                "executor_verification": None,
                "category_proposals": None,
                "complaints": None,
                "jobs_reports": None,
                "jobs_employers": None,
                "jobs_vacancies": None,
            },
        )
        scoped = client.get(OPERATIONS).json()
        self.assertEqual(scoped["outbox"]["pending"], 2)
        self.assertIsNone(scoped["worker"])
        self.assertEqual(scoped["integrations"], [])
        self.grant2.revoked_at = timezone.now()
        self.grant2.save(update_fields=("revoked_at",))
        self.assertEqual(client.get(AUDIT, {"limit": 1, "cursor": token}).status_code, 400)
        self.assertEqual(
            [item["id"] for item in client.get(AUDIT).data["items"]], [str(self.visible_ax.pk)]
        )

    def export_payload(self):
        now = timezone.now()
        return {
            "from_at": (now - timedelta(hours=1)).isoformat(),
            "before_at": now.isoformat(),
            "purpose": "INCIDENT_REVIEW",
            "reason": "Проверка закрытого дела · ýörite",
        }

    def test_export_redacts_secrets_and_requires_current_owner_scope_expiry_and_mfa(self):
        client = self.api(self.staff)
        payload = self.export_payload()
        headers = {"Idempotency-Key": str(uuid4())}
        export = client.post(EXPORTS, payload, format="json", headers=headers)
        self.assertEqual(export.status_code, 201, export.data)
        replay = client.post(EXPORTS, payload, format="json", headers=headers)
        self.assertEqual(replay.status_code, 200, replay.data)
        self.assertEqual(replay.data, export.data)
        self.assertEqual(AuditExport.objects.count(), 1)
        conflict = client.post(
            EXPORTS, {**payload, "reason": "Другая цель"}, format="json", headers=headers
        )
        self.assertEqual(conflict.data["error"]["code"], "IDEMPOTENCY_CONFLICT")
        receipt = {"export_id": export.data["id"]}
        self.assertEqual(export.data["row_count"], 2)
        self.assertEqual(
            self.api(self.operator).post(f"{EXPORTS}/download", receipt, format="json").status_code,
            404,
        )
        download = client.post(f"{EXPORTS}/download", receipt, format="json")
        self.assertEqual(download.status_code, 200, download.content)
        self.assertEqual(download["Cache-Control"], "private, no-store")
        for present in (self.visible_ax.pk, self.visible_by.pk):
            self.assertIn(str(present), download.content.decode())
        for absent in (str(self.outside_ay.pk), "закрытого", self.client_user.phone):
            self.assertNotIn(absent, download.content.decode())
        self.assertEqual(
            self.api(self.staff, mfa=False)
            .post(f"{EXPORTS}/download", receipt, format="json")
            .data["error"]["code"],
            "ADMIN_REAUTH_REQUIRED",
        )
        self.assertEqual(client.patch(AUDIT, {}).status_code, 405)
        self.grant2.revoked_at = timezone.now()
        self.grant2.save(update_fields=("revoked_at",))
        self.assertEqual(
            client.post(f"{EXPORTS}/download", receipt, format="json").status_code, 404
        )
        second = client.post(
            EXPORTS, self.export_payload(), format="json", headers={"Idempotency-Key": str(uuid4())}
        )
        AuditExport.objects.filter(pk=second.data["id"]).update(expires_at=timezone.now())
        self.assertEqual(
            client.post(
                f"{EXPORTS}/download", {"export_id": second.data["id"]}, format="json"
            ).status_code,
            404,
        )

    def test_export_rejects_overflow_and_excludes_individually_protected_access_records(self):
        client = self.api(self.staff)
        request = type("AuditRequest", (), {"user": self.staff})()
        protected = record_sensitive_access(
            request,
            "order.contacts.read",
            "Order",
            self.order_ax.pk,
            reason="Protocol",
            case_id=uuid4(),
        )
        self.assertNotIn(str(protected.event_id), client.get(AUDIT).content.decode())
        with patch("hyzmat.audit.admin_views.EXPORT_MAX_ROWS", 1):
            response = client.post(
                EXPORTS,
                self.export_payload(),
                format="json",
                headers={"Idempotency-Key": str(uuid4())},
            )
        self.assertEqual(response.data["error"]["code"], "EXPORT_TOO_LARGE")
        self.assertFalse(AuditExport.objects.exists())
        self.assertEqual(AuditEvent.objects.filter(action="orders.example").count(), 3)

    @override_settings(
        HYZMAT_SMS_BACKEND="file",
        HYZMAT_CALL_TURN_URLS=("turn:internal.invalid",),
        HYZMAT_CALL_TURN_SECRET="private",
    )
    def test_observability_uses_real_redis_and_marks_unknown_stale_or_unavailable(self):
        client = self.api(self.operator)
        self.addCleanup(cache.delete_many, [HEARTBEAT_KEY, HEARTBEAT_TIME_KEY])
        cache.delete_many([HEARTBEAT_KEY, HEARTBEAT_TIME_KEY])
        self.assertEqual(client.get(OPERATIONS).json()["worker"]["status"], "unknown")
        record_worker_heartbeat()
        response = client.get(OPERATIONS)
        self.assertEqual(response.data["worker"]["status"], "ready")
        reported = {item["key"]: item for item in response.data["integrations"]}
        self.assertEqual(reported["sms"]["status"], "test_only")
        self.assertEqual(reported["turn"]["status"], "unknown")
        self.assertIsNone(reported["turn"]["checked_at"])
        self.assertNotIn("internal.invalid", response.content.decode())
        cache.set(HEARTBEAT_TIME_KEY, timezone.now() - timedelta(minutes=1))
        self.assertEqual(client.get(OPERATIONS).data["worker"]["status"], "degraded")
        with patch(
            "hyzmat.core.admin_operations.observed_worker_heartbeat",
            side_effect=RedisConnectionError("sensitive"),
        ):
            offline = client.get(OPERATIONS)
            self.assertNotIn("sensitive", offline.content.decode())
            self.assertEqual(offline.data["worker"]["status"], "degraded")
        self.assertEqual(self.api(self.client_user).get(OPERATIONS).status_code, 403)
