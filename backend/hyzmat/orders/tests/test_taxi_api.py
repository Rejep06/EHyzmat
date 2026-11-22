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
    CategoryRequirement,
    CategoryWorkflowConfig,
    PricingModel,
    RequirementKind,
    Workflow,
)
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
from hyzmat.taxi.models import Offer, TaxiAgreement
from hyzmat.taxi_tracking.services import record_taxi_point

from ..models import Order, OrderEvent

ORDERS = "/api/v1/orders"
AGREEMENTS = "/api/v1/agreements"


class TaxiOrderApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.owner = users.create(phone="+99365123101")
        cls.executor = users.create(phone="+99365123102")
        cls.second_executor = users.create(phone="+99365123103")
        cls.outsider = users.create(phone="+99365123104")
        region = Region.objects.create(
            code="taxi-api-region",
            name_ru="Тест",
            name_tk="Test",
            kind=RegionKind.VELAYAT,
            is_launched=True,
            source_reference="isolated test fixture",
        )
        cls.city = City.objects.create(
            region=region,
            code="taxi-api-city",
            name_ru="Тест",
            name_tk="Test",
            is_launched=True,
            source_reference="isolated test fixture",
        )
        group = CategoryGroup.objects.create(
            code="taxi-api-group", name_ru="Такси", name_tk="Taksi", is_published=True
        )
        cls.category = Category.objects.create(
            group=group,
            code="taxi-api",
            name_ru="Такси",
            name_tk="Taksi",
            workflow=Workflow.TAXI,
            is_published=True,
        )
        cls.category.current_config = CategoryWorkflowConfig.objects.create(
            category=cls.category,
            assignment_modes=AssignmentMode.values,
            default_assignment_mode=AssignmentMode.FIRST_AVAILABLE,
            pricing_models=[PricingModel.FIXED, PricingModel.NEGOTIATED],
        )
        cls.category.save(update_fields=["current_config"])
        CategoryAvailability.objects.create(category=cls.category, region=region, is_enabled=True)
        requirement = CategoryRequirement.objects.create(
            category=cls.category,
            code="vehicle",
            kind=RequirementKind.VEHICLE,
            name_ru="Автомобиль",
            name_tk="Ulag",
        )
        cls.executor_profile = cls._qualified_driver(cls.executor, requirement)
        cls.second_profile = cls._qualified_driver(cls.second_executor, requirement)
        cls.contract = SchemaGenerator().get_schema(request=None, public=True)

    @classmethod
    def _qualified_driver(cls, user, requirement):
        profile = ExecutorProfile.objects.create(
            user=user, home_city=cls.city, display_name="Водитель"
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
            make="Toyota",
            model="Corolla",
            color="Белый",
            passenger_capacity=4,
            luggage_capacity=2,
        )
        service = ExecutorService.objects.create(
            profile=profile,
            vehicle=vehicle,
            category=cls.category,
            city=cls.city,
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
            requirement=requirement,
            content_type="application/pdf",
            size_bytes=1024,
            digest="b" * 64,
        )
        Qualification.objects.create(
            case=service.approved_case, requirement=requirement, proof=proof
        )
        now = timezone.now()
        AvailabilitySession.objects.create(
            service=service, starts_at=now, expires_at=now + timedelta(hours=1)
        )
        record_taxi_point(
            user,
            service_id=service.pk,
            consent=True,
            client_point_id=uuid4(),
            latitude=37.9,
            longitude=58.3,
            accuracy_m=5,
            captured_at=now,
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

    def _contract(self, response, path, method="get"):
        schema = self.contract["paths"][path][method]["responses"][str(response.status_code)][
            "content"
        ]["application/json"]["schema"]
        Draft202012Validator({**self.contract, **schema}, format_checker=FormatChecker()).validate(
            response.json()
        )

    @staticmethod
    def _post(client, url, data=None, *, etag=None, key=None):
        headers = {"Idempotency-Key": str(key or uuid4())}
        if etag is not None:
            headers["If-Match"] = etag
        return client.post(url, data or {}, format="json", headers=headers)

    def _draft(self, **overrides):
        return {
            "workflow": "TAXI",
            "category_id": str(self.category.pk),
            "city_id": str(self.city.pk),
            "detail": {
                "pickup": {
                    "address": "CLIENT_PRIVATE_PICKUP",
                    "landmark": "CLIENT_PRIVATE_LANDMARK",
                    "latitude": 37.90371,
                    "longitude": 58.30319,
                },
                "dropoff": {"address": "CLIENT_PRIVATE_DROPOFF"},
                "comment": "CLIENT_PRIVATE_COMMENT",
                "passenger_count": 2,
                "luggage_count": 1,
            },
            "terms": {"amount_minor": 3000},
            **overrides,
        }

    def _publish(self, **overrides):
        created = self._post(self.customer, ORDERS, self._draft(**overrides))
        self.assertEqual(created.status_code, 201, created.content)
        self._contract(created, ORDERS, "post")
        path = f"{ORDERS}/{created.json()['order_id']}"
        published = self._post(self.customer, path + "/publish", etag=created["ETag"])
        self.assertEqual(published.status_code, 200, published.content)
        return path, published

    def _step(self, client, path, action, body=None):
        current = client.get(path)
        self.assertEqual(current.status_code, 200, current.content)
        result = self._post(client, path + "/" + action, body, etag=current["ETag"])
        self.assertEqual(result.status_code, 200, result.content)
        self._contract(result, ORDERS + "/{order_id}/" + action, "post")
        return result

    def _assign_quick(self):
        path, published = self._publish()
        invitation = self.worker.get(path).json()["invitation"]
        self._step(
            self.worker,
            path,
            "accept",
            {key: invitation[key] for key in ("search_round", "agreement_version")},
        )
        return path, published

    def _offer(self, client, path, amount):
        current = client.get(path)
        self.assertEqual(current.status_code, 200, current.content)
        invitation = current.json()["invitation"]
        self._step(
            client,
            path,
            "offers",
            {
                "search_round": invitation["search_round"],
                "agreement_version": invitation["agreement_version"],
                "amount_minor": amount,
                "eta_seconds": 180,
            },
        )
        response = client.get(path + "/offers")
        self._contract(response, ORDERS + "/{order_id}/offers")
        self.assertEqual(len(response.json()["results"]), 1)
        return response.json()["results"][0]

    def test_quick_search_redacts_route_and_completes_at_the_passengers_fare(self):
        path, published = self._publish()
        owner = self.customer.get(path)
        self._contract(owner, ORDERS + "/{order_id}")
        self.assertEqual(owner.json()["assignment_mode"], "FIRST_AVAILABLE")
        self.assertFalse(owner.json()["search_pending"])
        self.assertIsNone(owner.json()["detail"]["vehicle"])
        candidate = self.worker.get(path)
        self._contract(candidate, ORDERS + "/{order_id}")
        self.assertNotIn(b"CLIENT_PRIVATE", candidate.content)
        self.assertNotIn(b"straight_line", candidate.content)
        self.assertIsNone(candidate.json()["detail"]["pickup"])
        self.assertEqual(
            candidate.json()["detail"]["pickup_area"], {"latitude": 37.9, "longitude": 58.3}
        )
        self.assertIsNone(candidate.json()["detail"]["dropoff_area"])
        self.assertNotIn(b"37.90371", candidate.content)
        self.assertNotIn(b"58.30319", candidate.content)
        self.assertIsNone(candidate.json()["active_amount_minor"])
        self.assertEqual(candidate.json()["invitation"]["amount_minor"], 3000)
        self.assertEqual(candidate.json()["available_actions"], ["accept", "decline"])
        self.assertEqual(self.worker.get(path + "/agreements").status_code, 404)
        self.assertEqual(self.worker.get(path + "/events").status_code, 404)
        self.assertEqual(self.other.get(path).status_code, 404)
        self._step(
            self.worker,
            path,
            "accept",
            {"search_round": 1, "agreement_version": 1},
        )
        self.assertEqual(self.alternative.get(path).status_code, 404)
        assigned = self.worker.get(path)
        self._contract(assigned, ORDERS + "/{order_id}")
        self.assertEqual(assigned.json()["detail"]["pickup"]["address"], "CLIENT_PRIVATE_PICKUP")
        self.assertEqual(assigned.json()["active_amount_minor"], 3000)
        self.assertEqual(
            assigned.json()["detail"]["driver"]["profile_id"], str(self.executor_profile.pk)
        )
        self.assertEqual(assigned.json()["detail"]["vehicle"]["passenger_capacity"], 4)
        bad_arrival = self._post(self.worker, path + "/arrive", etag=assigned["ETag"])
        self.assertEqual(bad_arrival.status_code, 409)
        self._step(self.worker, path, "en-route")
        self._step(self.worker, path, "arrive")
        self._step(self.worker, path, "start")
        self._step(self.worker, path, "complete")
        completed = self.customer.get(path)
        self._contract(completed, ORDERS + "/{order_id}")
        detail = completed.json()["detail"]
        self.assertEqual(completed.json()["status"], "COMPLETED")
        self.assertEqual(detail["trip_outcome"], "TRIP_COMPLETED")
        self.assertEqual(detail["settled_amount_minor"], 3000)
        self.assertTrue(
            all(detail[field] for field in ("en_route_at", "arrived_at", "started_at", "ended_at"))
        )
        self.assertEqual(completed.json()["available_actions"], [])
        self.assertEqual(published.json()["status_version"], 2)

    def test_bids_require_explicit_choice_and_preserve_competing_offer_privacy(self):
        path, _ = self._publish(assignment_mode="BIDDING")
        self.assertEqual(
            self.worker.get(path).json()["available_actions"], ["make-offer", "decline"]
        )
        first = self._offer(self.worker, path, 3500)
        self.assertEqual(self.worker.get(path).json()["available_actions"], ["decline"])
        second = self._offer(self.alternative, path, 2700)
        self.assertEqual(self.other.get(path + "/offers").status_code, 404)
        self.assertEqual(self.customer.get(path).json()["status"], "NEGOTIATING")
        self.assertIsNone(self.customer.get(path).json()["detail"]["driver"])
        offers = self.customer.get(path + "/offers", {"limit": 1})
        self._contract(offers, ORDERS + "/{order_id}/offers")
        cursor = offers.json()["next_cursor"]
        self.assertTrue(cursor)
        next_page = self.customer.get(path + "/offers", {"cursor": cursor, "limit": 1})
        self.assertNotEqual(offers.json()["results"][0]["id"], next_page.json()["results"][0]["id"])
        self.assertEqual(self.worker.get(path + "/offers", {"cursor": cursor}).status_code, 400)
        selected_body = {
            "offer_id": first["id"],
            "search_round": first["search_round"],
            "agreement_version": first["agreement_version"],
        }
        denied = self._post(
            self.worker, path + "/select-offer", selected_body, etag=next_page["ETag"]
        )
        self.assertEqual(denied.status_code, 404)
        self._step(self.customer, path, "select-offer", selected_body)
        selected = self.customer.get(path)
        self._contract(selected, ORDERS + "/{order_id}")
        self.assertEqual(selected.json()["active_amount_minor"], 3500)
        self.assertEqual(selected.json()["status"], "ASSIGNED")
        self.assertEqual(self.alternative.get(path + "/offers").status_code, 404)
        driver_offers = self.worker.get(path + "/offers")
        self.assertEqual([row["id"] for row in driver_offers.json()["results"]], [first["id"]])
        history = self.worker.get(path + "/events")
        self._contract(history, ORDERS + "/{order_id}/events")
        event_ids = [row["event_id"] for row in history.json()["results"]]
        other_event = OrderEvent.objects.get(type="offer.created", entity_id=second["id"])
        self.assertNotIn(str(other_event.pk), event_ids)
        self.assertNotIn(second["id"].encode(), history.content)
        revisions = self.worker.get(path + "/agreements")
        self._contract(revisions, ORDERS + "/{order_id}/agreements")
        self.assertNotIn(
            second["agreement_version"], [row["version"] for row in revisions.json()["results"]]
        )
        self.assertIn(
            first["agreement_version"], [row["version"] for row in revisions.json()["results"]]
        )
        agreement = TaxiAgreement.objects.get(pk=Offer.objects.get(pk=first["id"]).agreement_id)
        self.assertEqual(
            set(agreement.acceptances.values_list("side", flat=True)), {"CLIENT", "EXECUTOR"}
        )

    def test_route_and_price_changes_need_consent_and_early_end_keeps_dispute_unconfirmed(self):
        path, _ = self._assign_quick()
        self._step(self.worker, path, "en-route")
        self._step(self.worker, path, "arrive")
        self._step(
            self.worker,
            path,
            "agreements",
            {"dropoff": {"address": "NEW_PRIVATE_DROPOFF"}, "amount_minor": 4000},
        )
        unchanged = self.customer.get(path)
        self._contract(unchanged, ORDERS + "/{order_id}")
        self.assertEqual(unchanged.json()["active_amount_minor"], 3000)
        self.assertEqual(unchanged.json()["pending_amount_minor"], 4000)
        self.assertEqual(unchanged.json()["detail"]["dropoff"]["address"], "CLIENT_PRIVATE_DROPOFF")
        self.assertNotIn("start", self.worker.get(path).json()["available_actions"])
        history = self.customer.get(path + "/agreements")
        self._contract(history, ORDERS + "/{order_id}/agreements")
        revisions = history.json()["results"]
        amendment = revisions[-1]
        self.assertEqual(revisions[0]["snapshot"]["dropoff"]["address"], "CLIENT_PRIVATE_DROPOFF")
        self.assertEqual(amendment["snapshot"]["dropoff"]["address"], "NEW_PRIVATE_DROPOFF")
        self.assertEqual(
            self._post(self.worker, path + "/start", etag=unchanged["ETag"]).status_code, 409
        )
        accepted = self._post(
            self.customer, f"{AGREEMENTS}/{amendment['id']}/accept", etag=unchanged["ETag"]
        )
        self.assertEqual(accepted.status_code, 200, accepted.content)
        self._contract(accepted, AGREEMENTS + "/{agreement_id}/accept", "post")
        updated = self.customer.get(path)
        self.assertEqual(updated.json()["active_amount_minor"], 4000)
        self.assertEqual(updated.json()["detail"]["dropoff"]["address"], "NEW_PRIVATE_DROPOFF")
        self._step(self.worker, path, "start")
        forbidden_pickup = self._post(
            self.customer,
            path + "/agreements",
            {"pickup": {"address": "OTHER_PICKUP"}},
            etag=self.customer.get(path)["ETag"],
        )
        self.assertEqual(forbidden_pickup.status_code, 409)
        self._step(
            self.worker,
            path,
            "complete",
            {"early_end_reason": "Дорога перекрыта", "reported_amount_minor": 1000},
        )
        early_end = self.customer.get(path)
        self._contract(early_end, ORDERS + "/{order_id}")
        self.assertEqual(early_end.json()["detail"]["trip_outcome"], "EARLY_END")
        self.assertEqual(early_end.json()["detail"]["reported_amount_minor"], 1000)
        self.assertIsNone(early_end.json()["detail"]["settled_amount_minor"])
        self.assertEqual(early_end.json()["active_amount_minor"], 4000)

    def test_planned_search_is_queued_and_can_be_rescheduled_after_cancellation(self):
        scheduled_at = (timezone.now() + timedelta(hours=2)).isoformat()
        path, _ = self._publish(scheduled_at=scheduled_at)
        queued = self.customer.get(path)
        self._contract(queued, ORDERS + "/{order_id}")
        self.assertTrue(queued.json()["search_pending"])
        self.assertIsNotNone(queued.json()["dispatch_at"])
        self.assertIsNotNone(queued.json()["scheduled_until"])
        self.assertEqual(queued.json()["search_round"], 0)
        self.assertEqual(self.worker.get(path).status_code, 404)
        listed = self.customer.get(ORDERS)
        self._contract(listed, ORDERS)
        self.assertTrue(listed.json()["results"][0]["search_pending"])
        self._step(self.customer, path, "cancel", {"reason": "Изменилось время"})
        cancelled = self.customer.get(path)
        self.assertIn("reopen-search", cancelled.json()["available_actions"])
        self.assertFalse(cancelled.json()["search_pending"])
        self._step(
            self.customer,
            path,
            "reopen-search",
            {
                "assignment_mode": "BIDDING",
                "amount_minor": 4500,
                "schedule": {"scheduled_at": None},
            },
        )
        immediate = self.customer.get(path)
        self._contract(immediate, ORDERS + "/{order_id}")
        self.assertEqual(immediate.json()["status"], "NEGOTIATING")
        self.assertFalse(immediate.json()["search_pending"])
        self.assertEqual(immediate.json()["pending_amount_minor"], 4500)
        self.assertIsNone(immediate.json()["scheduled_at"])
        self.assertEqual(self.worker.get(path).json()["invitation"]["amount_minor"], 4500)

    def test_pending_terms_leave_early_completion_available(self):
        path, _ = self._assign_quick()
        for action in ("en-route", "arrive", "start"):
            self._step(self.worker, path, action)
        self._step(self.worker, path, "agreements", {"amount_minor": 4500})
        pending = self.worker.get(path)
        self.assertIn("complete", pending.json()["available_actions"])
        normal = self._post(self.worker, path + "/complete", etag=pending["ETag"])
        self.assertEqual(normal.status_code, 409)
        self._step(
            self.worker,
            path,
            "complete",
            {"early_end_reason": "Продолжение невозможно", "reported_amount_minor": 3000},
        )
        ended = self.customer.get(path)
        self._contract(ended, ORDERS + "/{order_id}")
        self.assertEqual(ended.json()["detail"]["trip_outcome"], "EARLY_END")
        self.assertIsNone(ended.json()["detail"]["settled_amount_minor"])

    def test_proposal_replays_after_reassignment_and_does_not_disclose_other_workflows(self):
        path, _ = self._assign_quick()
        current = self.worker.get(path)
        key = uuid4()
        terms = {"amount_minor": 4500}
        proposed = self._post(
            self.worker, path + "/agreements", terms, etag=current["ETag"], key=key
        )
        self.assertEqual(proposed.status_code, 200, proposed.content)
        self._step(self.customer, path, "reopen-search", {"assignment_mode": "FIRST_AVAILABLE"})
        self.assertEqual(self.worker.get(path + "/agreements").status_code, 404)
        replay = self._post(self.worker, path + "/agreements", terms, etag=current["ETag"], key=key)
        self.assertEqual(replay.status_code, 200, replay.content)
        self.assertEqual(replay.json(), {**proposed.json(), "replayed": True})
        self.assertEqual(replay["ETag"], proposed["ETag"])
        for body in ({"amount_minor": 5000}, {"scope": "Работы", "amount_minor": 5000}):
            denied = self._post(
                self.other, path + "/agreements", body, etag=self.customer.get(path)["ETag"]
            )
            self.assertEqual(denied.status_code, 404, denied.content)

    def test_strict_create_validation_idempotency_and_bidding_preconditions(self):
        self.assertEqual(APIClient().get(ORDERS).status_code, 401)
        for bad_amount in (True, 1.0, "3000", -1):
            invalid = self._post(
                self.customer, ORDERS, self._draft(terms={"amount_minor": bad_amount})
            )
            self.assertEqual(invalid.status_code, 400, invalid.content)
        for invalid_point in (
            {},
            {"latitude": 37.9},
            {"latitude": 91, "longitude": 58.3},
            {"latitude": "37.9", "longitude": 58.3},
            {"latitude": True, "longitude": 58.3},
        ):
            body = self._draft()
            body["detail"]["pickup"] = invalid_point
            self.assertEqual(self._post(self.customer, ORDERS, body).status_code, 400)
        body = self._draft(scheduled_at="2030-01-01T12:00:00")
        self.assertEqual(self._post(self.customer, ORDERS, body).status_code, 400)
        key = uuid4()
        body = self._draft()
        first = self._post(self.customer, ORDERS, body, key=key)
        replay = self._post(self.customer, ORDERS, body, key=key)
        self.assertEqual(replay.json(), {**first.json(), "replayed": True})
        self.assertEqual(Order.objects.count(), 1)
        body["terms"]["amount_minor"] = 3300
        conflict = self._post(self.customer, ORDERS, body, key=key)
        self.assertEqual(conflict.json()["error"]["code"], "IDEMPOTENCY_CONFLICT")
        path, _ = self._publish(assignment_mode="BIDDING")
        offer_body = {
            "search_round": 1,
            "agreement_version": 1,
            "amount_minor": 3300,
            "eta_seconds": 60,
        }
        missing_match = self._post(self.worker, path + "/offers", offer_body)
        self.assertEqual(missing_match.status_code, 428)
        self._contract(missing_match, ORDERS + "/{order_id}/offers", "post")
        stale = self._post(self.worker, path + "/offers", offer_body, etag='"1"')
        self.assertEqual(stale.status_code, 412)
        offer_body["eta_seconds"] = True
        bad_eta = self._post(
            self.worker, path + "/offers", offer_body, etag=self.worker.get(path)["ETag"]
        )
        self.assertEqual(bad_eta.status_code, 400)
