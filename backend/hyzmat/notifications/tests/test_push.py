import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from hyzmat.access_control.models import Restriction, RestrictionKind
from hyzmat.accounts.sessions import logout, start_session
from hyzmat.notifications.events import enqueue_event, publish_pending
from hyzmat.notifications.models import EventTopic, PushDelivery, PushState
from hyzmat.notifications.push import dispatch_push, set_preference


class PushDeliveryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.owner = users.create(phone="+99366124987")
        cls.stranger = users.create(phone="+99367124987")
        cls.restriction = Restriction.objects.create(
            user=cls.owner,
            kind=RestrictionKind.ACTION,
            action="orders.create",
            reason="private restriction reason",
            issued_by=cls.stranger,
        )

    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(
            self.settings(
                ENVIRONMENT="test", HYZMAT_PUSH_BACKEND="file", HYZMAT_PUSH_DIRECTORY=self.directory
            )
        )
        tokens = start_session(self.owner, uuid4(), timezone.now())
        self.device = self.owner.devices.get()
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens.access_token}")

    def enqueue(self, *recipients):
        enqueue_event(
            EventTopic.RESTRICTION_UPDATED,
            entity_id=self.restriction.pk,
            entity_version=1,
            recipients=recipients,
        )

    def test_opt_in_rechecks_owner_and_payload_and_preserves_inbox(self):
        url = "/api/v1/me/devices/current/push-preference"
        self.assertEqual(
            self.client.get(url).json(),
            {
                "enabled": False,
                "sms_fallback_enabled": False,
                "test_transport_available": True,
                "test_sms_fallback_available": False,
            },
        )
        self.enqueue(self.owner.pk)
        self.assertEqual(publish_pending(), 1)
        self.assertFalse(PushDelivery.objects.exists())
        self.assertEqual(self.client.put(url, {"enabled": True}, format="json").status_code, 200)

        start_session(self.stranger, uuid4(), timezone.now())
        set_preference(self.stranger.devices.get().pk, True)
        self.enqueue(self.owner.pk, self.stranger.pk)
        self.assertEqual(publish_pending(), 1)
        self.assertEqual(publish_pending(), 0)
        self.assertEqual(dispatch_push(), 2)
        self.assertEqual(dispatch_push(), 0)
        sent = PushDelivery.objects.get(state=PushState.SENT)
        self.assertEqual(sent.device_id, self.device.pk)
        self.assertEqual(PushDelivery.objects.filter(state=PushState.SKIPPED).count(), 1)
        files = list(self.directory.iterdir())
        self.assertEqual(len(files), 1)
        payload = json.loads(files[0].read_text())
        self.assertEqual(
            payload,
            {
                "transport": "TEST_FILE",
                "device_id": str(self.device.pk),
                "notification": {"body": "Новое уведомление. Откройте приложение."},
            },
        )
        self.assertEqual(files[0].stat().st_mode & 0o077, 0)
        self.assertEqual(len(self.client.get("/api/v1/notifications").json()["results"]), 2)

    def test_queued_push_is_suppressed_on_opt_out_or_logout(self):
        set_preference(self.device.pk, True)
        self.enqueue(self.owner.pk)
        publish_pending()
        set_preference(self.device.pk, False)
        dispatch_push()
        set_preference(self.device.pk, True)
        self.enqueue(self.owner.pk)
        publish_pending()
        logout(self.device.auth_sessions.get())
        dispatch_push()
        self.assertEqual(
            PushDelivery.objects.filter(state=PushState.SKIPPED, attempts=0).count(), 2
        )
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_failure_retries_are_bounded_and_never_include_provider_error(self):
        set_preference(self.device.pk, True)
        self.enqueue(self.owner.pk)
        publish_pending()
        with (
            patch(
                "hyzmat.notifications.push.LocalFilePush.send",
                side_effect=OSError("secret external error"),
            ) as send,
            self.assertLogs("hyzmat.notifications.push", level="WARNING") as logs,
        ):
            for _ in range(3):
                self.assertEqual(dispatch_push(), 1)
                PushDelivery.objects.update(next_attempt_at=timezone.now())
            self.assertEqual(dispatch_push(), 0)
        self.assertEqual(send.call_count, 3)
        self.assertNotIn("secret", str(logs.output))
        self.assertTrue(PushDelivery.objects.filter(state=PushState.FAILED, attempts=3).exists())
