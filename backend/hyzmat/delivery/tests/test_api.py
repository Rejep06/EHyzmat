from datetime import timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from drf_spectacular.generators import SchemaGenerator
from jsonschema import Draft202012Validator, FormatChecker
from rest_framework.test import APIClient

from hyzmat.catalog.models import (
    AssignmentMode,
    Category,
    CategoryAvailability,
    CategoryGroup,
    CategoryWorkflowConfig,
    PricingModel,
    Workflow,
)
from hyzmat.delivery.policy_models import DeliveryPolicy
from hyzmat.executors.models import (
    AvailabilitySession,
    ExecutorProfile,
    ExecutorService,
    VerificationCase,
    VerificationKind,
    VerificationState,
)
from hyzmat.geo.models import City, Region, RegionKind

ORDERS = "/api/v1/orders"
DELIVERIES = "/api/v1/delivery-orders"


class DeliveryApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.sender = users.create_user("+99361123456")
        cls.courier = users.create_user("+99362123456")
        cls.outsider = users.create_user("+99363123456")
        region = Region.objects.create(
            code="delivery-api-region",
            kind=RegionKind.VELAYAT,
            name_ru="Регион",
            name_tk="Welaýat",
            is_launched=True,
            source_reference="isolated test fixture",
        )
        cls.city = City.objects.create(
            region=region,
            code="delivery-api-city",
            name_ru="Город",
            name_tk="Şäher",
            is_launched=True,
            source_reference="isolated test fixture",
        )
        group = CategoryGroup.objects.create(
            code="delivery-api-group", name_ru="Курьеры", name_tk="Eltip bermek", is_published=True
        )
        cls.category = Category.objects.create(
            group=group,
            code="delivery-api",
            name_ru="Доставка",
            name_tk="Eltip bermek",
            workflow=Workflow.DELIVERY,
            is_published=True,
        )
        cls.category.current_config = CategoryWorkflowConfig.objects.create(
            category=cls.category,
            assignment_modes=[AssignmentMode.DIRECT, AssignmentMode.FIRST_AVAILABLE],
            default_assignment_mode=AssignmentMode.DIRECT,
            pricing_models=[PricingModel.FIXED, PricingModel.NEGOTIATED],
        )
        cls.category.save(update_fields=["current_config"])
        CategoryAvailability.objects.create(category=cls.category, region=region, is_enabled=True)
        DeliveryPolicy.objects.create(
            category=cls.category,
            version=1,
            allowed_content_codes=["test-parcel"],
            max_weight_grams=5000,
            max_length_cm=50,
            max_width_cm=50,
            max_height_cm=50,
            max_declared_value_minor=100_000,
            legal_reference="Isolated test fixture",
            created_by=cls.outsider,
            approved_by=cls.sender,
            approved_at=timezone.now(),
            approval_key=uuid4(),
            approval_reason="Isolated test fixture",
            approval_category_version=cls.category.version,
        )
        cls.profile = ExecutorProfile.objects.create(
            user=cls.courier, display_name="Курьер", home_city=cls.city
        )
        cls.profile.identity_approved_case = VerificationCase.objects.create(
            profile=cls.profile,
            region=region,
            kind=VerificationKind.IDENTITY,
            state=VerificationState.APPROVED,
        )
        cls.profile.save(update_fields=["identity_approved_case"])
        service = ExecutorService.objects.create(
            profile=cls.profile,
            category=cls.category,
            city=cls.city,
            pricing_model=PricingModel.FIXED,
            is_active=True,
        )
        service.approved_case = VerificationCase.objects.create(
            profile=cls.profile,
            service=service,
            region=region,
            category=cls.category,
            kind=VerificationKind.CATEGORY,
            state=VerificationState.APPROVED,
        )
        service.save(update_fields=["approved_case"])
        now = timezone.now()
        AvailabilitySession.objects.create(
            service=service, starts_at=now, expires_at=now + timedelta(hours=1)
        )
        cls.contract = SchemaGenerator().get_schema(request=None, public=True)

    def setUp(self):
        self.customer = self._client(self.sender)
        self.worker = self._client(self.courier)
        self.other = self._client(self.outsider)
        self.etag = None

    @staticmethod
    def _client(user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def assert_schema(self, path, method, response):
        schema = self.contract["paths"][path][method]["responses"][str(response.status_code)][
            "content"
        ]["application/json"]["schema"]
        Draft202012Validator(
            {**schema, "components": self.contract["components"]}, format_checker=FormatChecker()
        ).validate(response.json())

    def post(self, client, path, data=None, *, status=200, key=None, etag=None):
        headers = {"HTTP_IDEMPOTENCY_KEY": str(key or uuid4())}
        version = etag or self.etag
        if version:
            headers["HTTP_IF_MATCH"] = version
        response = client.post(path, data or {}, format="json", **headers)
        self.assertEqual(response.status_code, status, response.content)
        if status in (200, 201) and not response.json()["replayed"]:
            self.etag = response["ETag"]
        return response

    def get(self, client, path, *, status=200):
        response = client.get(path)
        self.assertEqual(response.status_code, status, response.content)
        return response

    def draft(self):
        return {
            "workflow": "DELIVERY",
            "category_id": str(self.category.pk),
            "city_id": str(self.city.pk),
            "assignment_mode": "DIRECT",
            "detail": {
                "pickup": {
                    "address": "Точный адрес отправителя",
                    "latitude": 37.9523,
                    "longitude": 58.4022,
                },
                "dropoff": {
                    "address": "Точный адрес получателя",
                    "latitude": 37.9851,
                    "longitude": 58.3121,
                },
                "sender": {"name": "Отправитель", "phone": self.sender.phone},
                "recipient": {"name": "Получатель без аккаунта", "phone": "+99364123456"},
                "recipient_contact_acknowledged": True,
                "parcel": {
                    "content_code": "test-parcel",
                    "description": "Коробка с личной запиской",
                    "weight_grams": 500,
                    "length_cm": 20,
                    "width_cm": 15,
                    "height_cm": 10,
                    "fragile": True,
                    "declared_value_minor": 5000,
                },
                "comment": "Частный комментарий",
            },
            "terms": {"amount_minor": 1800, "payer": "RECIPIENT"},
        }

    def publish(self):
        draft = self.post(self.customer, ORDERS, self.draft(), status=201)
        self.order_id = draft.json()["order_id"]
        self.order_path = f"{ORDERS}/{self.order_id}"
        self.delivery_path = f"{DELIVERIES}/{self.order_id}"
        self.post(
            self.customer,
            f"{self.order_path}/publish",
            {"executor_profile_id": str(self.profile.pk)},
        )

    def arrive(self):
        order = self.get(self.worker, self.order_path).json()
        invitation = order["invitation"]
        self.post(
            self.worker,
            f"{self.order_path}/accept",
            {field: invitation[field] for field in ("search_round", "agreement_version")},
        )
        self.post(self.worker, f"{self.order_path}/en-route")
        self.post(self.worker, f"{self.order_path}/arrive")

    def issue(self, stage, **kwargs):
        return self.post(
            self.customer,
            f"{self.delivery_path}/proof-codes",
            {"stage": stage},
            status=201,
            **kwargs,
        )

    def verify_code(self, stage, issued):
        response = self.post(
            self.worker,
            f"{self.delivery_path}/{stage.lower()}-proof",
            {key: issued.json()[key] for key in ("challenge_id", "code")},
        )
        self.assert_schema(f"{DELIVERIES}/{{order_id}}/{stage.lower()}-proof", "post", response)

    def pick_up_and_start_transit(self):
        self.verify_code("PICKUP", self.issue("PICKUP"))
        self.post(self.worker, f"{self.delivery_path}/in-transit")

    def test_delivery_code_privacy_and_released_courier_projection(self):
        draft = self.draft()
        draft["detail"]["recipient_contact_acknowledged"] = False
        self.post(self.customer, ORDERS, draft, status=400)
        self.publish()
        invitation = self.get(self.worker, self.order_path)
        self.assert_schema(f"{ORDERS}/{{order_id}}", "get", invitation)
        detail = invitation.json()["detail"]
        self.assertIsNone(detail["pickup"])
        self.assertIsNone(detail["recipient"])
        self.assertEqual(detail["pickup_area"], {"latitude": 37.95, "longitude": 58.4})
        self.assertEqual(detail["parcel"]["weight_grams"], 500)
        self.assertIsNone(detail["parcel"]["description"])
        self.assertIsNone(detail["parcel"]["declared_value_minor"])
        self.get(self.worker, f"{self.delivery_path}/proof-codes", status=404)
        self.get(self.other, self.order_path, status=404)
        self.arrive()
        assigned = self.get(self.worker, self.order_path).json()
        self.assertEqual(assigned["detail"]["recipient"]["phone"], "+99364123456")
        self.assertIn("pickup-proof", assigned["available_actions"])
        self.post(self.worker, f"{self.delivery_path}/proof-codes", {"stage": "PICKUP"}, status=404)
        key, issue_etag = uuid4(), self.etag
        pickup = self.issue("PICKUP", key=key)
        self.assert_schema(f"{DELIVERIES}/{{order_id}}/proof-codes", "post", pickup)
        self.assertEqual(pickup["Cache-Control"], "no-store")
        replay = self.post(
            self.customer,
            f"{self.delivery_path}/proof-codes",
            {"stage": "PICKUP"},
            key=key,
            etag=issue_etag,
        )
        self.assertTrue(replay.json()["replayed"])
        self.assertIsNone(replay.json()["code"])
        visible_codes = self.get(self.worker, f"{self.delivery_path}/proof-codes")
        self.assert_schema(f"{DELIVERIES}/{{order_id}}/proof-codes", "get", visible_codes)
        self.assertEqual(visible_codes.json()["results"][0]["id"], pickup.json()["challenge_id"])
        self.assertEqual(
            set(visible_codes.json()["results"][0]), {"id", "stage", "expires_at", "issued_at"}
        )
        self.post(
            self.worker,
            f"{self.delivery_path}/pickup-proof",
            {"challenge_id": pickup.json()["challenge_id"], "code": int(pickup.json()["code"])},
            status=400,
        )
        self.verify_code("PICKUP", pickup)
        self.post(self.customer, f"{self.order_path}/cancel", {"reason": "Отмена"}, status=409)
        self.post(self.worker, f"{self.order_path}/complete", status=409)
        self.post(self.worker, f"{self.delivery_path}/in-transit")
        handover = self.issue("HANDOVER")
        self.assertNotEqual(pickup.json()["code"], handover.json()["code"])
        self.verify_code("HANDOVER", handover)
        completed = self.get(self.worker, self.order_path)
        self.assert_schema(f"{ORDERS}/{{order_id}}", "get", completed)
        self.assertEqual(completed.json()["status"], "COMPLETED")
        self.assertEqual(completed.json()["detail"]["outcome"], "DELIVERED")
        self.assertIsNone(completed.json()["detail"]["pickup"])
        self.assertIsNone(completed.json()["detail"]["recipient"])
        agreements = self.get(self.worker, f"{self.order_path}/agreements")
        self.assert_schema(f"{ORDERS}/{{order_id}}/agreements", "get", agreements)
        revision = agreements.json()["results"][0]
        self.assertIsNone(revision["snapshot"]["recipient"])
        self.assertIsNone(revision["snapshot_hash"])
        self.assertEqual(revision["snapshot"]["payer"], "RECIPIENT")
        history = self.get(self.worker, f"{self.order_path}/events").json()["results"]
        self.assertIn("delivery.delivered", {event["type"] for event in history})
        listing = self.get(self.worker, ORDERS)
        self.assert_schema(ORDERS, "get", listing)
        self.assertEqual(listing.json()["results"][0]["delivery_phase"], "DELIVERED")

    def test_contact_failure_and_reviewed_return_proof(self):
        self.publish()
        self.arrive()
        self.pick_up_and_start_transit()
        attempts = f"{self.delivery_path}/contact-attempts"
        self.post(self.worker, attempts, {"channel": "PHONE", "result": "NO_ANSWER"})
        self.post(self.worker, attempts, {"channel": "PHONE", "result": "CONTACTED"})
        order = self.get(self.worker, self.order_path).json()
        self.assertNotIn("recipient-unavailable", order["available_actions"])
        self.post(self.worker, attempts, {"channel": "PHONE", "result": "REFUSED"})
        order = self.get(self.worker, self.order_path).json()
        self.assertIn("recipient-unavailable", order["available_actions"])
        contact_history = self.get(self.customer, attempts)
        self.assert_schema(f"{DELIVERIES}/{{order_id}}/contact-attempts", "get", contact_history)
        self.post(self.worker, f"{self.delivery_path}/recipient-unavailable", {"reason": "Отказ"})
        unavailable = self.get(self.customer, self.order_path).json()["detail"]
        self.assertEqual(unavailable["recipient_unavailable_reason"], "Отказ")
        self.assertIsNotNone(unavailable["waiting_since"])
        self.post(
            self.worker,
            f"{self.delivery_path}/return-request",
            {"return_amount_minor": 200, "reason": "Согласовать возврат"},
        )
        revisions = self.get(self.customer, f"{self.order_path}/agreements").json()["results"]
        proposed = revisions[-1]
        self.assertEqual(proposed["snapshot"]["return_amount_minor"], 200)
        self.assertEqual(proposed["snapshot"]["return_payer"], "SENDER")
        self.post(self.customer, f"/api/v1/agreements/{proposed['id']}/accept")
        returning = self.get(self.worker, self.order_path).json()
        self.assertEqual(returning["detail"]["phase"], "RETURNING")
        self.assertIsNone(returning["detail"]["recipient"])
        self.assertEqual(returning["return_payer"], "SENDER")
        self.assertEqual(returning["return_amount_minor"], 200)
        alternatives = f"{self.delivery_path}/alternative-proofs"
        self.post(
            self.worker,
            alternatives,
            {"stage": "RETURN", "reason": "NO_PHONE", "evidence": "Посылка у отправителя"},
        )
        response = self.get(self.customer, alternatives)
        self.assert_schema(f"{DELIVERIES}/{{order_id}}/alternative-proofs", "get", response)
        alternative = response.json()["results"][0]
        review = f"{alternatives}/{alternative['id']}/review"
        self.post(self.worker, review, {"approve": True, "review_note": "Подтверждаю"}, status=404)
        self.post(self.customer, review, {"approve": True, "review_note": "Получено лично"})
        returned = self.get(self.customer, self.order_path).json()
        self.assertEqual(returned["detail"]["outcome"], "RETURNED")
        self.assertIsNone(self.get(self.worker, alternatives).json()["results"][0]["review_note"])
        confirmed = self.get(self.worker, f"{self.delivery_path}/proofs")
        self.assert_schema(f"{DELIVERIES}/{{order_id}}/proofs", "get", confirmed)
        self.assertEqual(
            [(proof["stage"], proof["method"]) for proof in confirmed.json()["results"]],
            [("PICKUP", "CODE"), ("RETURN", "ALTERNATIVE")],
        )
        history = self.get(self.customer, f"{self.order_path}/events").json()["results"]
        topics = {event["type"] for event in history}
        self.assertIn("delivery.returned", topics)
        self.assertNotIn("delivery.delivered", topics)
