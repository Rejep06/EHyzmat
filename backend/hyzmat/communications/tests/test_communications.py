from datetime import timedelta
from io import BytesIO, StringIO
from pathlib import Path
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image, PngImagePlugin
from rest_framework.test import APIClient

from hyzmat.access_control.models import Restriction, RestrictionKind, Scope
from hyzmat.catalog.models import AssignmentMode, Category, CategoryGroup, PricingModel, Workflow
from hyzmat.geo.models import City, Region, RegionKind
from hyzmat.notifications.events import event_envelope, publish_pending
from hyzmat.notifications.models import EventDelivery, OutboxEvent
from hyzmat.orders.models import Order, OrderAssignment, OrderStatus, SearchRound

from ..attachments import attach_order_photos, list_order_photos
from ..models import Attachment, ConversationParticipant, Message
from ..services import create_order_conversation

BASE = "/api/v1"


def photo_file(color="blue", content_type="image/png"):
    content = BytesIO()
    info = PngImagePlugin.PngInfo()
    info.add_text("private-metadata", "discard-this-field")
    Image.new("RGB", (5, 5), color=color).save(content, format="PNG", pnginfo=info)
    return SimpleUploadedFile("private name.png", content.getvalue(), content_type=content_type)


def api(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


@override_settings(ENVIRONMENT="test", HYZMAT_COMMUNICATIONS_LOCAL_STORAGE=True)
class OrderCommunicationsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.customer = users.create_user("+99366123456")
        cls.executor = users.create_user("+99367123456")
        cls.other = users.create_user("+99368123456")
        region = Region.objects.create(
            code="chat-test-region", name_ru="Регион", name_tk="Sebit", kind=RegionKind.VELAYAT
        )
        cls.city = City.objects.create(
            region=region, code="chat-test-city", name_ru="Город", name_tk="Şäher"
        )
        group = CategoryGroup.objects.create(
            code="chat-test-group", name_ru="Бытовые услуги", name_tk="Hyzmatlar"
        )
        cls.category = Category.objects.create(
            group=group,
            code="chat-test-plumbing",
            name_ru="Сантехника",
            name_tk="Santehnika",
            workflow=Workflow.HOME_SERVICE,
        )
        cls.order = Order.objects.create(
            client=cls.customer,
            category=cls.category,
            city=cls.city,
            workflow=Workflow.HOME_SERVICE,
            assignment_mode=AssignmentMode.DIRECT,
            pricing_model=PricingModel.FIXED,
            status=OrderStatus.ASSIGNED,
        )
        cls.assignment = cls.create_assignment(1, cls.executor)
        cls.conversation = create_order_conversation(cls.assignment)

    @classmethod
    def create_assignment(cls, number, executor):
        now = timezone.now()
        search = SearchRound.objects.create(
            order=cls.order,
            number=number,
            assignment_mode=AssignmentMode.DIRECT,
            agreement_version=number,
            started_at=now,
            expires_at=now + timedelta(minutes=5),
            closed_at=now,
        )
        return OrderAssignment.objects.create(
            order=cls.order, search_round=search, executor=executor, assigned_at=now
        )

    def setUp(self):
        self.customer_api = api(self.customer)
        self.executor_api = api(self.executor)
        self.other_api = api(self.other)
        self.chat_url = f"{BASE}/conversations/{self.conversation.pk}"
        self.messages_url = f"{self.chat_url}/messages"
        self.receipts_url = f"{self.chat_url}/receipts"

    def send(self, client=None, **changes):
        payload = {"client_message_id": str(uuid4()), "text": "Private text"}
        return (client or self.customer_api).post(
            self.messages_url, {**payload, **changes}, format="json"
        )

    def upload(self, client=None, *, client_upload_id=None, image=None):
        return (client or self.customer_api).post(
            f"{BASE}/uploads",
            {"client_upload_id": client_upload_id or str(uuid4()), "file": image or photo_file()},
            format="multipart",
        )

    def test_assigned_parties_and_reassignment_isolate_conversations(self):
        self.assertEqual(self.other_api.get(f"{BASE}/conversations").json()["results"], [])
        self.assertEqual(self.other_api.get(self.chat_url).status_code, 404)
        self.assertEqual(self.send(self.other_api).status_code, 404)
        sent = self.send()
        self.assertEqual(sent.status_code, 201, sent.content)
        self.assertEqual(self.executor_api.get(self.messages_url).json()["results"][0], sent.json())

        OrderAssignment.objects.filter(pk=self.assignment.pk).update(released_at=timezone.now())
        replacement = create_order_conversation(self.create_assignment(2, self.other))
        replacement_url = f"{BASE}/conversations/{replacement.pk}/messages"
        replacement_message = self.other_api.post(
            replacement_url,
            {"client_message_id": str(uuid4()), "text": "New conversation"},
            format="json",
        )
        self.assertEqual(replacement_message.status_code, 201, replacement_message.content)
        self.assertEqual(self.executor_api.get(replacement_url).status_code, 404)
        self.assertEqual(self.other_api.get(self.messages_url).status_code, 404)
        old = self.executor_api.get(self.chat_url).json()
        self.assertFalse(old["can_send"])
        self.assertEqual(self.executor_api.get(self.messages_url).json()["results"][0], sent.json())
        closed_send = self.send(self.executor_api)
        self.assertEqual(closed_send.status_code, 409)
        self.assertEqual(closed_send.json()["error"]["code"], "INVALID_TRANSITION")

    def test_replay_keeps_single_message_and_safe_outbox_event(self):
        message_id = str(uuid4())
        first = self.send(client_message_id=message_id, text="Private secret")
        self.assertEqual(first.status_code, 201, first.content)
        replay = self.send(client_message_id=message_id, text="Private secret")
        self.assertEqual(replay.status_code, 200, replay.content)
        self.assertEqual(replay.json(), first.json())
        conflict = self.send(client_message_id=message_id, text="Different")
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()["error"]["code"], "IDEMPOTENCY_CONFLICT")
        self.assertEqual(Message.objects.count(), 1)
        event = OutboxEvent.objects.get(topic="message.created")
        envelope = event_envelope(event)
        self.assertEqual(envelope["entity_id"], first.json()["id"])
        self.assertEqual(envelope["payload"], {"conversation_id": str(self.conversation.pk)})
        self.assertNotIn("Private secret", str(envelope))
        self.assertEqual(publish_pending(), 1)
        self.assertEqual(publish_pending(), 0)
        self.assertEqual(
            set(EventDelivery.objects.values_list("recipient_id", flat=True)),
            {self.customer.pk, self.executor.pk},
        )
        self.assertEqual(
            self.executor_api.get(f"{BASE}/notifications").json()["results"], [envelope]
        )
        self.assertEqual(self.other_api.get(f"{BASE}/notifications").json()["results"], [])

    def test_pagination_scope_and_cumulative_receipts(self):
        first = self.send()
        second = self.send()
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(second.status_code, 201, second.content)
        before = self.executor_api.get(self.messages_url, {"limit": 1}).json()
        self.assertEqual(before["results"][0]["sequence"], 1)
        self.assertFalse(before["results"][0]["read"])
        self.assertFalse(before["results"][0]["delivered"])
        cursor = before["next_cursor"]
        self.assertEqual(
            self.customer_api.get(self.messages_url, {"cursor": cursor}).status_code, 400
        )
        page_two = self.executor_api.get(self.messages_url, {"cursor": cursor}).json()
        self.assertEqual(page_two["results"][0]["id"], second.json()["id"])
        unknown = self.executor_api.put(
            self.receipts_url, {"read_message_id": str(uuid4())}, format="json"
        )
        self.assertEqual(unknown.status_code, 404)
        accepted = self.executor_api.put(
            self.receipts_url, {"read_message_id": second.json()["id"]}, format="json"
        )
        self.assertEqual(accepted.status_code, 200, accepted.content)
        self.assertEqual(accepted.json(), {"read_sequence": 2, "delivered_sequence": 2})
        repeat = self.executor_api.put(
            self.receipts_url, {"delivered_message_id": first.json()["id"]}, format="json"
        )
        self.assertEqual(repeat.json(), accepted.json())
        after = self.customer_api.get(self.messages_url).json()
        self.assertTrue(all(row["delivered"] and row["read"] for row in after["results"]))

    def test_chat_restriction_checks_full_order_scope(self):
        scope = Scope.objects.create(region_id=self.city.region_id, category_id=self.category.pk)
        Restriction.objects.create(
            user=self.executor,
            issued_by=self.customer,
            kind=RestrictionKind.ACTION,
            scope=scope,
            action="chat.use",
            reason="safety",
        )
        self.assertEqual(self.executor_api.get(self.chat_url).status_code, 404)
        self.assertEqual(self.executor_api.get(f"{BASE}/conversations").json()["results"], [])
        self.assertEqual(self.send(self.executor_api).status_code, 404)
        self.assertTrue(
            ConversationParticipant.objects.filter(
                conversation=self.conversation, user=self.executor
            ).exists()
        )

    def test_upload_validation_ownership_and_order_attachment(self):
        upload_id = str(uuid4())
        invalid = self.upload(image=photo_file(content_type="application/pdf"))
        self.assertEqual(invalid.status_code, 400)
        upload = self.upload(client_upload_id=upload_id)
        self.assertEqual(upload.status_code, 201, upload.content)
        repeat = self.upload(client_upload_id=upload_id)
        self.assertEqual(repeat.status_code, 200, repeat.content)
        self.assertEqual(repeat.json(), upload.json())
        collision = self.upload(client_upload_id=upload_id, image=photo_file("green"))
        self.assertEqual(collision.status_code, 409)

        photo = Attachment.objects.get(pk=upload.json()["id"])
        url = f"{BASE}/uploads/{photo.pk}/content"
        self.assertEqual(self.executor_api.get(url).status_code, 404)
        self.assertEqual(self.other_api.get(url).status_code, 404)
        attach_order_photos(self.order, self.customer, [photo.pk])
        self.assertEqual(list(list_order_photos(self.order, self.customer)), [photo])
        downloaded = self.executor_api.get(url, HTTP_ACCEPT="image/png")
        self.assertEqual(downloaded.status_code, 200)
        self.assertEqual(downloaded["Cache-Control"], "no-store")
        self.assertEqual(downloaded["Content-Type"], "image/png")
        self.assertNotIn("private name", downloaded["Content-Disposition"])
        self.assertNotIn(b"discard-this-field", downloaded.content)
        self.assertEqual(self.other_api.get(url).status_code, 404)

    def test_chat_photo_requires_owned_unused_upload_and_disabled_storage_fails_closed(self):
        photo = self.upload()
        photo_id = photo.json()["id"]
        denied = self.send(self.executor_api, attachment_id=photo_id)
        self.assertEqual(denied.status_code, 404, denied.content)
        self.assertFalse(Message.objects.exists())
        sent = self.send(text="", attachment_id=photo_id)
        self.assertEqual(sent.status_code, 201, sent.content)
        self.assertEqual(sent.json()["sequence"], 1)
        self.assertEqual(sent.json()["kind"], "IMAGE")
        self.assertEqual(sent.json()["attachment"]["id"], photo_id)
        duplicate = self.send(
            text="", attachment_id=photo_id, client_message_id=sent.json()["client_message_id"]
        )
        self.assertEqual(duplicate.status_code, 200)
        self.assertEqual(self.send(attachment_id=photo_id).status_code, 404)
        url = f"{BASE}/uploads/{photo_id}/content"
        self.assertEqual(self.executor_api.get(url).status_code, 200)
        self.assertEqual(self.other_api.get(url).status_code, 404)
        with self.settings(ENVIRONMENT="production"):
            self.assertEqual(self.upload().status_code, 503)
            self.assertEqual(self.executor_api.get(url).status_code, 503)

    def test_configured_scanner_failure_does_not_publish_a_photo(self):
        with self.settings(HYZMAT_PRIVATE_FILES_CLAMD_SOCKET=Path("/missing-private-files.sock")):
            response = self.upload()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "PROVIDER_UNAVAILABLE")
        self.assertFalse(Attachment.objects.exists())

    def test_expired_unused_uploads_are_removed_without_touching_bound_photos(self):
        unused = self.upload()
        bound = self.upload()
        attach_order_photos(
            self.order, self.customer, [Attachment.objects.get(pk=bound.json()["id"]).pk]
        )
        Attachment.objects.update(expires_at=timezone.now() - timedelta(hours=1))
        self.assertEqual(
            self.customer_api.get(f"{BASE}/uploads/{unused.json()['id']}/content").status_code,
            404,
        )
        out = StringIO()
        call_command("purge_expired_uploads", stdout=out)
        self.assertIn("Deleted 1", out.getvalue())
        self.assertEqual(Attachment.objects.count(), 1)
        self.assertTrue(Attachment.objects.filter(pk=bound.json()["id"]).exists())
