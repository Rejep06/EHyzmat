import json
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from asgiref.sync import async_to_sync
from asgiref.testing import ApplicationCommunicator
from channels.db import database_sync_to_async
from django.contrib.auth import get_user_model
from django.db import transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from jsonschema import Draft202012Validator, FormatChecker
from rest_framework.test import APIClient

from hyzmat.accounts.sessions import logout, start_session
from hyzmat.asgi import application
from hyzmat.catalog.models import AssignmentMode, Category, CategoryGroup, PricingModel, Workflow
from hyzmat.geo.models import City, Region, RegionKind
from hyzmat.notifications.events import enqueue_event, event_envelope, publish_pending
from hyzmat.notifications.models import EventDelivery, EventTopic, OutboxEvent
from hyzmat.orders.models import Order


def order_fixture(user):
    region = Region.objects.create(
        code="events-region", name_ru="Регион", name_tk="Welaýat", kind=RegionKind.VELAYAT
    )
    city = City.objects.create(code="events-city", name_ru="Город", name_tk="Şäher", region=region)
    group = CategoryGroup.objects.create(code="events-group", name_ru="Группа", name_tk="Topar")
    category = Category.objects.create(
        code="events-category",
        name_ru="Услуга",
        name_tk="Hyzmat",
        workflow=Workflow.HOME_SERVICE,
        group=group,
    )
    return Order.objects.create(
        client=user,
        category=category,
        city=city,
        workflow=Workflow.HOME_SERVICE,
        assignment_mode=AssignmentMode.DIRECT,
        pricing_model=PricingModel.FIXED,
    )


def emit_update(order, recipients):
    return enqueue_event(
        EventTopic.ORDER_UPDATED,
        entity_id=order.pk,
        entity_version=order.status_version,
        recipients=recipients,
    )


class EventDeliveryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create(phone="+99366123567")
        cls.stranger = get_user_model().objects.create(phone="+99367123567")
        cls.order = order_fixture(cls.owner)

    def test_business_rollback_discards_the_outbox_row(self):
        with self.assertRaises(RuntimeError), transaction.atomic():
            emit_update(self.order, [self.owner.pk])
            raise RuntimeError("business rollback")

        self.assertEqual(OutboxEvent.objects.count(), 0)
        self.assertEqual(publish_pending(), 0)

    def test_entitlement_event_only_reaches_its_account(self):
        for recipients in ([self.stranger.pk], [self.owner.pk, self.stranger.pk]):
            with self.assertRaises(ValueError):
                enqueue_event(
                    EventTopic.ENTITLEMENTS_CHANGED,
                    entity_id=self.owner.pk,
                    entity_version=1,
                    recipients=recipients,
                )
        event = enqueue_event(
            EventTopic.ENTITLEMENTS_CHANGED,
            entity_id=self.owner.pk,
            entity_version=1,
            recipients=[self.owner.pk],
        )
        publish_pending()
        EventDelivery.objects.create(event=event, recipient=self.stranger)
        client = APIClient()
        client.force_authenticate(self.owner)
        self.assertEqual(
            client.get("/api/v1/notifications").json()["results"], [event_envelope(event)]
        )
        self.assertEqual(event_envelope(event)["payload"], {})
        client.force_authenticate(self.stranger)
        self.assertEqual(client.get("/api/v1/notifications").json()["results"], [])

    def test_worker_retries_after_partial_failure_without_duplicate_delivery(self):
        event = emit_update(self.order, [self.owner.pk, self.owner.pk])
        bulk_create = EventDelivery.objects.bulk_create

        def crash_after_insert(*args, **kwargs):
            bulk_create(*args, **kwargs)
            raise RuntimeError("worker stopped")

        with (
            patch.object(EventDelivery.objects, "bulk_create", side_effect=crash_after_insert),
            self.assertRaises(RuntimeError),
        ):
            publish_pending()
        self.assertEqual(EventDelivery.objects.count(), 0)
        event.refresh_from_db()
        self.assertIsNone(event.published_at)
        self.assertEqual(publish_pending(), 1)
        self.assertEqual(publish_pending(), 0)
        self.assertEqual(EventDelivery.objects.get().event_id, event.pk)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status_version, 1)

    def test_outbox_metrics_record_delay_without_recipient_or_event_data(self):
        event = emit_update(self.order, [self.owner.pk, self.stranger.pk])
        OutboxEvent.objects.filter(pk=event.pk).update(
            occurred_at=timezone.now() - timedelta(seconds=10)
        )
        with (
            self.assertLogs("hyzmat.core.telemetry", level="INFO") as logs,
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.assertEqual(publish_pending(), 1)
        self.assertEqual(len(logs.records), 1)
        result = json.loads(logs.records[0].getMessage())
        self.assertGreaterEqual(result.pop("oldest_delay_ms"), 10_000)
        self.assertEqual(
            result,
            {
                "event": "notifications.outbox.published",
                "events": 1,
                "delivery_targets": 2,
            },
        )

    def test_inbox_rechecks_membership_and_returns_only_contract_fields(self):
        first = emit_update(self.order, [self.owner.pk, self.stranger.pk])
        second = emit_update(self.order, [self.owner.pk])
        self.assertEqual(publish_pending(), 2)
        client = APIClient()
        client.force_authenticate(self.owner)
        response = client.get("/api/v1/notifications", {"limit": 1})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["results"], [event_envelope(first)])
        cursor = response.json()["next_cursor"]
        self.assertEqual(cursor, str(first.pk))
        later = client.get("/api/v1/notifications", {"after": cursor})
        self.assertEqual(later.json()["results"], [event_envelope(second)])

        contract_path = Path(__file__).resolve().parents[4] / "contracts" / "events.json"
        contract = json.loads(contract_path.read_text(encoding="utf-8"))
        Draft202012Validator(contract, format_checker=FormatChecker()).validate(
            response.json()["results"][0]
        )
        client.force_authenticate(self.stranger)
        self.assertEqual(client.get("/api/v1/notifications").json()["results"], [])
        self.assertEqual(
            client.get("/api/v1/notifications", {"after": str(second.pk)}).status_code, 400
        )
        with self.assertRaises(ValueError):
            enqueue_event(
                EventTopic.ORDER_UPDATED,
                entity_id=self.order.pk,
                entity_version=1,
                recipients=[self.owner.pk],
                payload={"private_address": "private"},
            )


class EventWebSocketTests(TransactionTestCase):
    def test_authenticated_socket_replays_event_and_closes_when_session_is_revoked(self):
        user = get_user_model().objects.create(phone="+99365123567")
        order = order_fixture(user)
        with transaction.atomic():
            tokens = start_session(user, uuid4(), timezone.now())
            event = emit_update(order, [user.pk])
        publish_pending()

        async def scenario():
            socket = ApplicationCommunicator(
                application,
                {
                    "type": "websocket",
                    "path": "/ws/v1/events",
                    "scheme": "ws",
                    "query_string": b"",
                    "headers": [
                        (b"host", b"testserver"),
                        (b"authorization", f"Bearer {tokens.access_token}".encode()),
                    ],
                },
            )
            try:
                await socket.send_input({"type": "websocket.connect"})
                self.assertEqual(
                    (await socket.receive_output(timeout=2))["type"], "websocket.accept"
                )
                message = await socket.receive_output(timeout=2)
                self.assertEqual(json.loads(message["text"]), event_envelope(event))

                @database_sync_to_async
                def revoke():
                    logout(user.devices.get().auth_sessions.get())

                await revoke()
                closed = await socket.receive_output(timeout=2)
                self.assertEqual((closed["type"], closed["code"]), ("websocket.close", 4401))
            finally:
                await socket.send_input({"type": "websocket.disconnect", "code": 1000})
                await socket.wait(timeout=2)

        with patch("hyzmat.notifications.consumers.POLL_SECONDS", 0.01):
            async_to_sync(scenario)()

    def test_socket_rejects_untrusted_origin_and_query_credentials(self):
        async def connect(query, headers):
            socket = ApplicationCommunicator(
                application,
                {
                    "type": "websocket",
                    "path": "/ws/v1/events",
                    "scheme": "ws",
                    "query_string": query,
                    "headers": [(b"host", b"testserver"), *headers],
                },
            )
            await socket.send_input({"type": "websocket.connect"})
            result = await socket.receive_output(timeout=2)
            await socket.send_input({"type": "websocket.disconnect", "code": 1000})
            await socket.wait(timeout=2)
            return result["code"]

        self.assertEqual(async_to_sync(connect)(b"", [(b"origin", b"http://other.example")]), 4403)
        self.assertEqual(async_to_sync(connect)(b"token=not-allowed", []), 4400)
        self.assertEqual(async_to_sync(connect)(b"", []), 4401)
