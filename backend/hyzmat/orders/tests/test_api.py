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
from hyzmat.executors.models import (
    AvailabilitySession,
    ExecutorProfile,
    ExecutorService,
    VerificationCase,
    VerificationKind,
    VerificationState,
)
from hyzmat.geo.models import City, Region, RegionKind

from ..models import Invitation, Order, OrderEvent

ORDERS = "/api/v1/orders"
AGREEMENTS = "/api/v1/agreements"


class HomeServiceOrderApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.owner = users.create(phone="+99365123001")
        cls.executor = users.create(phone="+99365123002")
        cls.second_executor = users.create(phone="+99365123003")
        cls.outsider = users.create(phone="+99365123004")
        cls.region = Region.objects.create(
            code="api-fixture-region",
            name_ru="Тест",
            name_tk="Test",
            kind=RegionKind.VELAYAT,
            is_launched=True,
            source_reference="isolated test fixture",
        )
        cls.city = City.objects.create(
            region=cls.region,
            code="api-fixture-city",
            name_ru="Тест",
            name_tk="Test",
            is_launched=True,
            source_reference="isolated test fixture",
        )
        group = CategoryGroup.objects.create(
            code="api-fixture-home", name_ru="Тест", name_tk="Test", is_published=True
        )
        cls.category = Category.objects.create(
            group=group,
            code="plumbing",
            name_ru="Сантехника",
            name_tk="Test",
            workflow=Workflow.HOME_SERVICE,
            is_published=True,
        )
        cls.category.current_config = CategoryWorkflowConfig.objects.create(
            category=cls.category,
            assignment_modes=[AssignmentMode.DIRECT, AssignmentMode.FIRST_AVAILABLE],
            default_assignment_mode=AssignmentMode.FIRST_AVAILABLE,
            pricing_models=[PricingModel.DIAGNOSTIC_THEN_QUOTE, PricingModel.FIXED],
        )
        cls.category.save(update_fields=["current_config"])
        CategoryAvailability.objects.create(
            category=cls.category, region=cls.region, is_enabled=True
        )
        cls.executor_profile = cls._verified_service(cls.executor)
        cls.second_profile = cls._verified_service(cls.second_executor)

    @classmethod
    def _verified_service(cls, user):
        profile = ExecutorProfile.objects.create(
            user=user, home_city=cls.city, display_name="Тестовый исполнитель"
        )
        identity = VerificationCase.objects.create(
            profile=profile,
            region=cls.region,
            kind=VerificationKind.IDENTITY,
            state=VerificationState.APPROVED,
        )
        profile.identity_approved_case = identity
        profile.save(update_fields=["identity_approved_case"])
        service = ExecutorService.objects.create(
            profile=profile,
            category=cls.category,
            city=cls.city,
            pricing_model=PricingModel.DIAGNOSTIC_THEN_QUOTE,
            is_active=True,
        )
        service.approved_case = VerificationCase.objects.create(
            profile=profile,
            service=service,
            region=cls.region,
            category=cls.category,
            kind=VerificationKind.CATEGORY,
            state=VerificationState.APPROVED,
        )
        service.save(update_fields=["approved_case"])
        now = timezone.now()
        AvailabilitySession.objects.create(
            service=service, starts_at=now, expires_at=now + timedelta(minutes=15)
        )
        return profile

    def setUp(self):
        self.customer = self._client(self.owner)
        self.worker = self._client(self.executor)
        self.alternative = self._client(self.second_executor)
        self.other = self._client(self.outsider)

    @staticmethod
    def _client(user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    @staticmethod
    def _post(client, url, data=None, *, etag=None, key=None):
        headers = {"Idempotency-Key": str(key or uuid4())}
        if etag is not None:
            headers["If-Match"] = etag
        return client.post(url, data or {}, format="json", headers=headers)

    def _draft(self, *, mode=AssignmentMode.DIRECT, fee=5000):
        return {
            "category_id": str(self.category.pk),
            "city_id": str(self.city.pk),
            "assignment_mode": mode,
            "pricing_model": PricingModel.DIAGNOSTIC_THEN_QUOTE,
            "detail": {
                "description": "Запрос с частным адресом CLIENT_PRIVATE_TEXT",
                "address": "CLIENT_PRIVATE_ADDRESS",
                "landmark": "CLIENT_PRIVATE_LANDMARK",
            },
            "terms": {"diagnostic_fee_minor": fee},
        }

    def _publish(self, *, mode=AssignmentMode.DIRECT, fee=5000):
        create = self._post(self.customer, ORDERS, self._draft(mode=mode, fee=fee))
        self.assertEqual(create.status_code, 201, create.content)
        path = f"{ORDERS}/{create.json()['order_id']}"
        payload = (
            {"executor_profile_id": str(self.executor_profile.pk)}
            if mode == AssignmentMode.DIRECT
            else {}
        )
        published = self._post(self.customer, path + "/publish", payload, etag=create["ETag"])
        self.assertEqual(published.status_code, 200, published.content)
        return path, published

    def _accept(self, client, path, published):
        invite = client.get(path).json()["invitation"]
        return self._post(
            client,
            path + "/accept",
            {
                "search_round": invite["search_round"],
                "agreement_version": invite["agreement_version"],
            },
            etag=published["ETag"],
        )

    @staticmethod
    def _assert_contract(response, contract, path, *, method="get"):
        entry = contract["paths"][path][method]["responses"][str(response.status_code)]
        schema = entry["content"]["application/json"]["schema"]
        Draft202012Validator({**contract, **schema}, format_checker=FormatChecker()).validate(
            response.json()
        )

    def test_create_idempotency_strict_types_precondition_and_scoped_cursors(self):
        body = self._draft()
        key = uuid4()
        self.assertEqual(APIClient().get(ORDERS).status_code, 401)
        self.assertEqual(self._post(self.customer, ORDERS, self._draft(fee=1.5)).status_code, 400)
        self.assertEqual(self._post(self.customer, ORDERS, self._draft(fee=1.0)).status_code, 400)
        wrong_time = {**body, "scheduled_at": "2030-01-01T12:00:00"}
        self.assertEqual(self._post(self.customer, ORDERS, wrong_time).status_code, 400)

        first = self._post(self.customer, ORDERS, body, key=key)
        self.assertEqual(first.status_code, 201, first.content)
        duplicate = self._post(self.customer, ORDERS, body, key=key)
        self.assertEqual(duplicate.status_code, 201)
        self.assertEqual(duplicate.json(), {**first.json(), "replayed": True})
        self.assertEqual(duplicate["ETag"], first["ETag"])
        conflict = self._post(self.customer, ORDERS, self._draft(fee=9000), key=key)
        self.assertEqual(conflict.json()["error"]["code"], "IDEMPOTENCY_CONFLICT")
        self.assertEqual(Order.objects.count(), 1)

        order_path = f"{ORDERS}/{first.json()['order_id']}"
        publish_body = {"executor_profile_id": str(self.executor_profile.pk)}
        without_match = self._post(self.customer, order_path + "/publish", publish_body)
        self.assertEqual(without_match.status_code, 428)
        stale = self._post(self.customer, order_path + "/publish", publish_body, etag='"9"')
        self.assertEqual(stale.status_code, 412)
        self.assertEqual(stale.json()["error"]["code"], "STALE_VERSION")
        self.assertEqual(self.other.get(order_path).status_code, 404)

        self.assertEqual(self._post(self.customer, ORDERS, body).status_code, 201)
        page = self.customer.get(ORDERS, {"limit": 1}).json()
        cursor = page["next_cursor"]
        self.assertTrue(cursor)
        second = self.customer.get(ORDERS, {"limit": 1, "cursor": cursor}).json()
        self.assertNotEqual(page["results"][0]["id"], second["results"][0]["id"])
        self.assertEqual(self.other.get(ORDERS, {"cursor": cursor}).status_code, 400)
        self.assertEqual(
            self.customer.get(ORDERS, {"cursor": cursor, "status": "DRAFT"}).status_code, 400
        )

    def test_diagnostic_agreement_has_separate_amount_consent_and_private_history(self):
        contract = SchemaGenerator().get_schema(request=None, public=True)
        contract_path = ORDERS + "/{order_id}"
        path, published = self._publish()
        invitation_response = self.worker.get(path)
        self.assertEqual(invitation_response.status_code, 200, invitation_response.content)
        self._assert_contract(invitation_response, contract, contract_path)
        snapshot = invitation_response.json()
        self.assertEqual(snapshot["available_actions"], ["accept", "decline"])
        self.assertEqual(snapshot["invitation"]["kind"], "DIAGNOSTIC_VISIT")
        self.assertEqual(snapshot["invitation"]["diagnostic_fee_minor"], 5000)
        self.assertIsNone(snapshot["invitation"]["work_amount_minor"])
        self.assertNotIn(b"CLIENT_PRIVATE", invitation_response.content)
        self.assertEqual(self.worker.get(path + "/agreements").status_code, 404)
        self.assertEqual(self.worker.get(path + "/events").status_code, 404)

        accepted = self._accept(self.worker, path, published)
        self.assertEqual(accepted.status_code, 200, accepted.content)
        self.assertEqual(
            self.worker.get(path).json()["detail"]["address"], "CLIENT_PRIVATE_ADDRESS"
        )
        arrived = self._post(self.worker, path + "/arrive", etag=accepted["ETag"])
        self.assertEqual(arrived.status_code, 200, arrived.content)
        started = self._post(self.worker, path + "/start", etag=arrived["ETag"])
        self.assertEqual(started.status_code, 200, started.content)

        quote = {
            "scope": "Ремонт трубы",
            "amount_minor": 75_000,
            "diagnostic_report": "Обнаружена течь",
            "line_items": [
                {"kind": "WORK", "description": "Работа", "amount_minor": 50_000},
                {"kind": "MATERIAL", "description": "Материалы", "amount_minor": 25_000},
            ],
        }
        proposed = self._post(self.worker, path + "/agreements", quote, etag=started["ETag"])
        self.assertEqual(proposed.status_code, 200, proposed.content)
        before = self.customer.get(path).json()
        self.assertEqual(before["active_agreement_version"], 1)
        self.assertEqual(before["active_amount_minor"], 5000)
        self.assertEqual(before["pending_agreement_version"], 2)
        self.assertIn("accept-agreement", before["available_actions"])
        prematurely = self._post(self.worker, path + "/start", etag=proposed["ETag"])
        self.assertEqual(prematurely.json()["error"]["code"], "AGREEMENT_NOT_ACCEPTED")

        revisions_response = self.customer.get(path + "/agreements")
        self._assert_contract(revisions_response, contract, contract_path + "/agreements")
        revisions = revisions_response.json()["results"]
        second = revisions[1]
        self.assertEqual(second["snapshot"]["diagnostic_fee_minor"], 5000)
        self.assertEqual(second["snapshot"]["work_amount_minor"], 75_000)
        rejected = self._post(
            self.customer, f"{AGREEMENTS}/{second['id']}/reject", etag=proposed["ETag"]
        )
        self.assertEqual(rejected.status_code, 200, rejected.content)
        after = self.customer.get(path).json()
        self.assertEqual(after["active_agreement_version"], 1)
        self.assertEqual(after["active_amount_minor"], 5000)
        self.assertIsNone(after["pending_agreement_version"])
        self.assertIn("complete", self.worker.get(path).json()["available_actions"])

        completed = self._post(
            self.worker,
            path + "/complete",
            {"report": "Диагностика выполнена"},
            etag=rejected["ETag"],
        )
        self.assertEqual(completed.status_code, 200, completed.content)
        confirmed = self._post(
            self.customer,
            path + "/confirm-completion",
            {"has_problem": True, "note": "CLIENT_PRIVATE_NOTE"},
            etag=completed["ETag"],
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.content)
        final = self.customer.get(path).json()
        self.assertTrue(final["detail"]["diagnostics_only_completed"])
        self.assertEqual(final["completion_outcome"], "CLIENT_REPORTED_PROBLEM")
        history = self.customer.get(path + "/events")
        self.assertEqual(history.status_code, 200, history.content)
        self._assert_contract(history, contract, contract_path + "/events")
        self.assertNotIn(b"CLIENT_PRIVATE", history.content)
        timestamps = [event["occurred_at"] for event in history.json()["results"]]
        self.assertEqual(timestamps, sorted(timestamps))
        self.assertTrue(
            OrderEvent.objects.filter(
                correlation_id=confirmed["X-Request-ID"], order_id=final["id"]
            ).exists()
        )

    def test_reopen_hides_old_round_and_preserves_candidate_conflicts(self):
        path, published = self._publish(mode=AssignmentMode.FIRST_AVAILABLE, fee=0)
        self.assertEqual(self.alternative.get(path).json()["invitation"]["diagnostic_fee_minor"], 0)
        accepted = self._accept(self.worker, path, published)
        self.assertEqual(accepted.status_code, 200, accepted.content)
        loser = self._post(
            self.alternative,
            path + "/accept",
            {"search_round": 1, "agreement_version": 1},
            etag=published["ETag"],
        )
        self.assertEqual(loser.status_code, 409)
        self.assertEqual(loser.json()["error"]["code"], "ORDER_ALREADY_ASSIGNED")

        reopened = self._post(
            self.customer,
            path + "/reopen-search",
            {"assignment_mode": "DIRECT", "executor_profile_id": str(self.second_profile.pk)},
            etag=accepted["ETag"],
        )
        self.assertEqual(reopened.status_code, 200, reopened.content)
        self.assertEqual(self.worker.get(path).status_code, 404)
        self.assertEqual(self.worker.get(path + "/events").status_code, 404)
        previous = self._post(
            self.worker,
            path + "/accept",
            {"search_round": 1, "agreement_version": 1},
            etag=reopened["ETag"],
        )
        self.assertEqual(previous.json()["error"]["code"], "OFFER_EXPIRED")
        accepted_new = self._accept(self.alternative, path, reopened)
        self.assertEqual(accepted_new.status_code, 200, accepted_new.content)
        agreements = self.alternative.get(path + "/agreements").json()["results"]
        self.assertEqual([agreement["version"] for agreement in agreements], [2])

    def test_invitation_expiry_removes_candidate_visibility(self):
        path, published = self._publish()
        Invitation.objects.filter(executor=self.executor).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        self.assertEqual(self.worker.get(path).status_code, 404)
        self.assertEqual(self.worker.get(ORDERS).json()["results"], [])
        expired = self._post(
            self.worker,
            path + "/accept",
            {"search_round": 1, "agreement_version": 1},
            etag=published["ETag"],
        )
        self.assertEqual(expired.status_code, 409)
        self.assertEqual(expired.json()["error"]["code"], "OFFER_EXPIRED")
