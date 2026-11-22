from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

from django.db import IntegrityError, close_old_connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from hyzmat.accounts.models import User
from hyzmat.accounts.sessions import start_session
from hyzmat.payments import cards
from hyzmat.payments.models import (
    PaymentIntent,
    PaymentTransaction,
    SavedCardBrand,
    SavedCardDescriptor,
)

CARD_URL = "/api/v1/me/saved-cards"


def client_for(user):
    with transaction.atomic():
        tokens = start_session(user, uuid4(), timezone.now())
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens.access_token}")
    return client


def post_descriptor(client, *, brand="VISA", last4="0042", key=None):
    return client.post(
        CARD_URL,
        {"brand": brand, "last4": last4},
        format="json",
        headers={"Idempotency-Key": str(key or uuid4())},
    )


class SavedCardTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("+99367123123")
        self.other_user = User.objects.create_user("+99367123124")
        self.client = client_for(self.user)
        self.outsider = client_for(self.other_user)

    def test_create_replay_isolation_and_logical_erasure_of_card_data(self):
        self.assertEqual(APIClient().get(CARD_URL).status_code, 401)
        key = uuid4()
        created = post_descriptor(self.client, key=key)
        self.assertEqual(created.status_code, 201, created.json())
        card = created.json()
        self.assertEqual(
            set(card), {"id", "brand", "last4", "status", "ready_to_pay", "created_at"}
        )
        self.assertEqual(card["last4"], "0042")
        self.assertEqual(card["status"], "METADATA_ONLY")
        self.assertIs(card["ready_to_pay"], False)
        self.assertEqual(created["Cache-Control"], "private, no-store")
        replay = post_descriptor(self.client, key=key)
        self.assertEqual((replay.status_code, replay.json()), (200, card))
        conflicting = post_descriptor(self.client, key=key, last4="9999")
        self.assertEqual(
            (conflicting.status_code, conflicting.json()["error"]["code"]),
            (409, "IDEMPOTENCY_CONFLICT"),
        )
        url = f"{CARD_URL}/{card['id']}"
        self.assertEqual(self.client.get(url).json(), card)
        self.assertEqual(self.client.get(CARD_URL).json()["results"], [card])
        self.assertEqual(self.outsider.get(CARD_URL).json()["results"], [])
        self.assertEqual(self.outsider.get(url).status_code, 404)
        self.assertEqual(self.outsider.delete(url).status_code, 404)

        for _ in range(2):
            self.assertEqual(self.client.delete(url).status_code, 204)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.outsider.delete(url).status_code, 404)
        self.assertEqual(self.client.get(CARD_URL).json()["results"], [])
        self.assertEqual(post_descriptor(self.client, key=key).status_code, 409)
        tombstone = SavedCardDescriptor.objects.get(pk=card["id"])
        self.assertEqual((tombstone.brand, tombstone.last4), ("", None))
        self.assertIsNotNone(tombstone.deleted_at)
        self.assertFalse(PaymentIntent.objects.exists())
        self.assertFalse(PaymentTransaction.objects.exists())

    def test_rejects_unknown_or_sensitive_fields_and_disallows_ambiguous_json(self):
        payload = {"brand": "VISA", "last4": "0042"}
        for field, value in {
            "pan": "0" * 16,
            "cvv": "111",
            "expiry_month": 1,
            "expiry_year": 2001,
            "cardholder": "LOCAL-ONLY",
            "payment_token": "IGNORED-TEST-MARKER",
            "alias": "LOCAL-ONLY",
            "ready_to_pay": True,
            "user_id": str(self.other_user.pk),
        }.items():
            with self.subTest(field=field):
                response = self.client.post(
                    CARD_URL,
                    {**payload, field: value},
                    format="json",
                    headers={"Idempotency-Key": str(uuid4())},
                )
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"]["fields"], {})

        for invalid in (42, "123", "12345", "１２３４", "0042\n", " 042", None):
            self.assertEqual(post_descriptor(self.client, last4=invalid).status_code, 400)

        for body, status in (
            (b'{"brand":"VISA","last4":"12345","last4":"0042"}', 400),
            (b'{"brand":"VISA","last4":"0042"}' + b" " * 512, 413),
        ):
            response = self.client.post(
                CARD_URL,
                body,
                content_type="application/json",
                headers={"Idempotency-Key": str(uuid4())},
            )
            self.assertEqual(response.status_code, status, response.json())
        self.assertEqual(post_descriptor(self.client, brand=" ").status_code, 400)
        self.assertEqual(self.client.post(CARD_URL, payload, format="json").status_code, 400)
        self.assertFalse(SavedCardDescriptor.objects.exists())

    @override_settings(ENVIRONMENT="production", HYZMAT_PAYMENT_BACKEND="disabled")
    def test_allowed_to_save_only_metadata_and_database_rejects_invalid_shape(self):
        response = post_descriptor(self.client)
        self.assertEqual(response.status_code, 201, response.json())
        row = SavedCardDescriptor.objects.get(pk=response.json()["id"])
        self.assertIs(response.json()["ready_to_pay"], False)
        with self.assertRaises(IntegrityError), transaction.atomic():
            SavedCardDescriptor.objects.filter(pk=row.pk).update(last4=10000)
        with self.assertRaises(IntegrityError), transaction.atomic():
            SavedCardDescriptor.objects.filter(pk=row.pk).update(last4=None)

    def test_quotas_and_tombstone_cleanup(self):
        for _ in range(cards.MAX_DAILY_ADDS):
            self.assertEqual(cards.purge_deleted_cards(), 0)
            response = post_descriptor(self.client)
            self.assertEqual(response.status_code, 201, response.json())
            self.assertEqual(
                self.client.delete(f"{CARD_URL}/{response.json()['id']}").status_code, 204
            )
        denied = post_descriptor(self.client)
        self.assertEqual(
            (denied.status_code, denied.json()["error"]["code"]), (429, "RATE_LIMITED")
        )
        old = timezone.now() - cards.DELETION_RECEIPT_TTL - timedelta(minutes=1)
        SavedCardDescriptor.objects.update(created_at=old, deleted_at=old)
        self.assertEqual(cards.purge_deleted_cards(limit=1), 1)
        self.assertEqual(cards.purge_deleted_cards(), cards.MAX_DAILY_ADDS - 1)


class SavedCardConcurrencyTests(TransactionTestCase):
    def test_concurrent_adds_cannot_exceed_account_quota(self):
        user = User.objects.create_user("+99367123125")
        clients = [client_for(user), client_for(user)]
        for _ in range(cards.MAX_ACTIVE_DESCRIPTORS - 1):
            SavedCardDescriptor.objects.create(
                user=user, brand=SavedCardBrand.VISA, last4=42, key=uuid4()
            )

        barrier = Barrier(2)

        def submit(client):
            close_old_connections()
            try:
                barrier.wait(5)
                return post_descriptor(client, brand="OTHER").status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(submit, clients)), [201, 409])
        self.assertEqual(cards.own_descriptors(user).count(), cards.MAX_ACTIVE_DESCRIPTORS)
