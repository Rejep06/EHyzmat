from datetime import timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.gis.geos import Point
from django.test import TestCase
from django.utils import timezone
from rest_framework.exceptions import NotFound
from rest_framework.test import APIClient

from hyzmat.access_control.models import Restriction, RestrictionKind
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
from hyzmat.core.errors import DomainError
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
from hyzmat.orders.models import Invitation, Order, OrderAssignment, OrderStatus, SearchRound
from hyzmat.taxi.models import TaxiDetails
from hyzmat.taxi_tracking.models import TaxiPoint
from hyzmat.taxi_tracking.services import (
    MAX_POINTS_PER_DRIVER,
    STORE_FOR,
    fresh_taxi_services,
    purge_expired_taxi_points,
    rank_taxi_services,
    record_taxi_point,
    rider_tracking,
)

TRACKING = "/api/v1/executor/me/taxi-tracking"


class TaxiTrackingTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        region = Region.objects.create(
            code="tracking-region",
            kind=RegionKind.VELAYAT,
            name_ru="Регион",
            name_tk="Sebit",
            is_launched=True,
            source_reference="Test fixture",
        )
        self.city = City.objects.create(
            region=region,
            code="tracking-city",
            name_ru="Город",
            name_tk="Şäher",
            is_launched=True,
            source_reference="Test fixture",
        )
        group = CategoryGroup.objects.create(
            code="tracking", name_ru="Такси", name_tk="Taksi", is_published=True
        )
        self.category = Category.objects.create(
            group=group,
            code="tracking-taxi",
            workflow=Workflow.TAXI,
            name_ru="Такси",
            name_tk="Taksi",
            is_published=True,
        )
        config = CategoryWorkflowConfig.objects.create(
            category=self.category,
            assignment_modes=[AssignmentMode.FIRST_AVAILABLE],
            default_assignment_mode=AssignmentMode.FIRST_AVAILABLE,
            pricing_models=[PricingModel.FIXED],
        )
        self.category.current_config = config
        self.category.save(update_fields=["current_config"])
        CategoryAvailability.objects.create(category=self.category, region=region, is_enabled=True)
        self.requirement = CategoryRequirement.objects.create(
            category=self.category,
            code="vehicle",
            kind=RequirementKind.VEHICLE,
            name_ru="Автомобиль",
            name_tk="Ulag",
        )
        users = get_user_model().objects
        self.rider = users.create_user("+99366123456")
        self.driver = users.create_user("+99367123456")
        self.other = users.create_user("+99368123456")
        self.third = users.create_user("+99365123456")
        self.service, self.lease = self.available_service(self.driver)

    def available_service(self, driver, *, passengers=4, luggage=2):
        profile = ExecutorProfile.objects.create(
            user=driver, display_name="Водитель", home_city=self.city
        )
        identity = VerificationCase.objects.create(
            profile=profile,
            region=self.city.region,
            kind=VerificationKind.IDENTITY,
            state=VerificationState.APPROVED,
        )
        profile.identity_approved_case = identity
        profile.save(update_fields=["identity_approved_case"])
        vehicle = Vehicle.objects.create(
            profile=profile,
            make="Example",
            model="Example",
            color="white",
            passenger_capacity=passengers,
            luggage_capacity=luggage,
        )
        service = ExecutorService.objects.create(
            profile=profile,
            category=self.category,
            city=self.city,
            vehicle=vehicle,
            pricing_model=PricingModel.FIXED,
            is_active=True,
        )
        approval = VerificationCase.objects.create(
            profile=profile,
            service=service,
            region=self.city.region,
            category=self.category,
            kind=VerificationKind.CATEGORY,
            state=VerificationState.APPROVED,
        )
        document = VerificationDocument.objects.create(
            case=approval,
            requirement=self.requirement,
            content_type="image/png",
            size_bytes=1,
            digest="a" * 64,
        )
        Qualification.objects.create(case=approval, requirement=self.requirement, proof=document)
        service.approved_case = approval
        service.save(update_fields=["approved_case"])
        lease = AvailabilitySession.objects.create(
            service=service,
            starts_at=self.now - timedelta(minutes=1),
            expires_at=self.now + timedelta(minutes=10),
        )
        return service, lease

    def taxi_order(self, status=OrderStatus.SEARCHING, *, coordinates=True):
        order = Order.objects.create(
            client=self.rider,
            category=self.category,
            city=self.city,
            workflow=Workflow.TAXI,
            status=status,
            search_round=1,
            assignment_mode=AssignmentMode.FIRST_AVAILABLE,
            pricing_model=PricingModel.FIXED,
        )
        TaxiDetails.objects.create(
            order=order,
            pickup={
                "address": "Private address",
                "longitude": 58.38 if coordinates else None,
                "latitude": 37.95 if coordinates else None,
            },
            dropoff={"address": "Private destination"},
            passenger_count=2,
            luggage_count=1,
        )
        round_ = SearchRound.objects.create(
            order=order,
            number=1,
            assignment_mode=order.assignment_mode,
            agreement_version=1,
            started_at=self.now,
            expires_at=self.now + timedelta(minutes=10),
        )
        return order, round_

    def input(self, **overrides):
        return {
            "client_point_id": uuid4(),
            "service_id": self.service.pk,
            "latitude": 37.951,
            "longitude": 58.38,
            "accuracy_m": 12,
            "captured_at": self.now,
            "consent": True,
            **overrides,
        }

    def put_point(self, driver=None, **overrides):
        return record_taxi_point(driver or self.driver, **self.input(**overrides), now=self.now)

    @staticmethod
    def api(user):
        api = APIClient()
        api.force_authenticate(user=user)
        return api

    def test_requires_consent_and_current_own_qualified_service_lease(self):
        body = {**self.input(), "captured_at": self.now.isoformat()}
        stranger_api = self.api(self.other)
        self.assertEqual(
            stranger_api.post(f"{TRACKING}/points", body, format="json").status_code, 404
        )
        driver_api = self.api(self.driver)
        opted_out = driver_api.post(f"{TRACKING}/points", {**body, "consent": False}, format="json")
        self.assertEqual(opted_out.status_code, 403)
        self.assertFalse(TaxiPoint.objects.exists())

        naive_time = driver_api.post(
            f"{TRACKING}/points", {**body, "captured_at": "2026-11-11T01:00:00"}, format="json"
        )
        self.assertEqual(naive_time.status_code, 400)
        written = driver_api.post(f"{TRACKING}/points", body, format="json")
        self.assertEqual(written.status_code, 201)
        self.assertEqual(driver_api.get(TRACKING).json()["status"], "ONLINE")

        self.lease.stopped_at = self.now
        self.lease.save(update_fields=["stopped_at"])
        self.assertEqual(driver_api.get(TRACKING).json()["status"], "OFFLINE")
        stopped = driver_api.post(f"{TRACKING}/points", body, format="json")
        self.assertEqual(stopped.status_code, 409)
        AvailabilitySession.objects.create(
            service=self.service,
            starts_at=self.now,
            expires_at=self.now + timedelta(minutes=10),
        )
        self.assertIsNone(driver_api.get(TRACKING).json()["position"])

    def test_accepted_points_have_distinct_timestamps_and_idempotent_replay(self):
        body = self.input()
        point, created = record_taxi_point(self.driver, **body, now=self.now)
        self.assertTrue(created)
        replay, created = record_taxi_point(
            self.driver, **body, now=self.now + timedelta(seconds=20)
        )
        self.assertFalse(created)
        self.assertEqual(replay.pk, point.pk)
        self.assertEqual(replay.received_at, self.now)
        for changes, expected in (
            ({"longitude": 58.39}, "IDEMPOTENCY_CONFLICT"),
            ({"client_point_id": uuid4()}, "INVALID_TRANSITION"),
            ({"accuracy_m": float("inf")}, "BAD_REQUEST"),
            ({"latitude": 91}, "BAD_REQUEST"),
            (
                {
                    "client_point_id": uuid4(),
                    "captured_at": self.now + timedelta(seconds=1),
                },
                "RATE_LIMITED",
            ),
            (
                {
                    "client_point_id": uuid4(),
                    "captured_at": self.now + timedelta(seconds=6),
                },
                "BAD_REQUEST",
            ),
        ):
            with self.subTest(expected=expected), self.assertRaises(DomainError) as raised:
                record_taxi_point(self.driver, **{**body, **changes}, now=self.now)
            self.assertEqual(raised.exception.error_code, expected)
        self.assertEqual(TaxiPoint.objects.count(), 1)

    def test_passenger_sees_only_current_assignment_and_explicit_trip_point(self):
        self.put_point()
        order, round_ = self.taxi_order(OrderStatus.ASSIGNED)
        assignment = OrderAssignment.objects.create(
            order=order,
            search_round=round_,
            executor=self.driver,
            assigned_at=self.now,
            is_executing=True,
        )
        self.lease.stopped_at = self.now
        self.lease.save(update_fields=["stopped_at"])
        path = f"/api/v1/taxi-orders/{order.pk}/tracking"
        rider_api = self.api(self.rider)
        self.assertIsNone(rider_api.get(path).json()["position"])
        self.assertEqual(self.api(self.other).get(path).status_code, 404)
        self.assertEqual(self.api(self.driver).get(path).status_code, 404)

        later = self.now + timedelta(seconds=4)
        record_taxi_point(
            self.driver,
            **self.input(service_id=None, order_id=order.pk, captured_at=later),
            now=later,
        )
        response = rider_api.get(path)
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result["status"], "BUSY")
        self.assertTrue(result["connected"])
        self.assertEqual(result["position"]["latitude"], 37.951)
        self.assertGreater(result["straight_line_to_pickup_m"], 100)
        self.assertIsNone(result["road_eta_seconds"])

        stale = rider_tracking(self.rider, order.pk, now=later + timedelta(seconds=46))
        self.assertFalse(stale["connected"])
        self.assertFalse(stale["position"]["fresh"])
        self.assertIsNone(stale["straight_line_to_pickup_m"])
        self.assertEqual(self.api(self.driver).delete(TRACKING).status_code, 204)
        self.assertIsNone(rider_api.get(path).json()["position"])
        self.assertFalse(TaxiPoint.objects.exists())

        assignment.released_at = later
        assignment.is_executing = False
        assignment.save(update_fields=["released_at", "is_executing"])
        self.assertEqual(rider_api.get(path).status_code, 404)

    def test_scheduled_reservation_does_not_permit_location_before_execution(self):
        order, round_ = self.taxi_order(OrderStatus.ASSIGNED)
        order.scheduled_at = self.now + timedelta(hours=1)
        order.scheduled_until = self.now + timedelta(hours=2)
        order.save(update_fields=["scheduled_at", "scheduled_until"])
        OrderAssignment.objects.create(
            order=order, search_round=round_, executor=self.driver, assigned_at=self.now
        )
        path = f"/api/v1/taxi-orders/{order.pk}/tracking"
        self.assertEqual(self.api(self.rider).get(path).status_code, 404)
        with self.assertRaises(NotFound):
            self.put_point(service_id=None, order_id=order.pk)
        self.assertFalse(TaxiPoint.objects.exists())

    def test_gps_restriction_hides_existing_points_from_passenger_and_matching(self):
        self.put_point()
        order, round_ = self.taxi_order(OrderStatus.ASSIGNED)
        OrderAssignment.objects.create(
            order=order,
            search_round=round_,
            executor=self.driver,
            assigned_at=self.now,
            is_executing=True,
        )
        later = self.now + timedelta(seconds=4)
        record_taxi_point(
            self.driver,
            **self.input(service_id=None, order_id=order.pk, captured_at=later),
            now=later,
        )
        self.assertTrue(rider_tracking(self.rider, order.pk, now=later)["connected"])
        Restriction.objects.create(
            user=self.driver,
            kind=RestrictionKind.ACTION,
            action="taxi.location.write",
            reason="GPS restriction",
            issued_by=self.other,
            starts_at=self.now,
        )
        self.assertFalse(rider_tracking(self.rider, order.pk, now=later)["connected"])
        self.assertIsNone(self.api(self.driver).get(TRACKING).json()["position"])
        self.assertFalse(
            fresh_taxi_services(
                ExecutorService.objects.filter(pk=self.service.pk), order, later
            ).exists()
        )

    def test_public_available_taxi_requires_fresh_exact_service_and_no_restriction_or_trip(self):
        api = APIClient()
        filters = {
            "category_id": str(self.category.pk),
            "city_id": str(self.city.pk),
            "available": "true",
        }

        def profiles():
            response = api.get("/api/v1/executors", filters)
            self.assertEqual(response.status_code, 200)
            return response.json()["results"]

        self.assertEqual(profiles(), [])
        point, _ = self.put_point()
        visible = profiles()
        self.assertEqual(len(visible), 1)
        self.assertEqual(visible[0]["id"], str(self.service.profile_id))
        self.assertTrue(visible[0]["services"][0]["available"])

        self.service.approved_case = None
        self.service.save(update_fields=["approved_case"])
        self.assertEqual(profiles(), [])
        self.service.approved_case = VerificationCase.objects.get(service=self.service)
        self.service.save(update_fields=["approved_case"])

        distant_city = City.objects.create(
            region=self.city.region,
            code="tracking-distant",
            name_ru="Другой город",
            name_tk="Başga şäher",
            is_launched=True,
            source_reference="Test fixture",
        )
        other_service = ExecutorService.objects.create(
            profile=self.service.profile,
            category=self.category,
            city=distant_city,
            vehicle=self.service.vehicle,
            pricing_model=PricingModel.FIXED,
            is_active=True,
        )
        other_lease = AvailabilitySession.objects.create(
            service=other_service,
            starts_at=self.now,
            expires_at=self.now + timedelta(minutes=10),
        )
        TaxiPoint.objects.filter(pk=point.pk).update(availability_session=other_lease)
        self.assertEqual(profiles(), [])
        TaxiPoint.objects.filter(pk=point.pk).update(
            availability_session=self.lease,
            captured_at=self.now - timedelta(seconds=46),
        )
        self.assertEqual(profiles(), [])
        TaxiPoint.objects.filter(pk=point.pk).update(captured_at=self.now)
        restriction = Restriction.objects.create(
            user=self.driver,
            kind=RestrictionKind.ACTION,
            action="taxi.location.write",
            reason="GPS restriction",
            issued_by=self.other,
            starts_at=self.now,
        )
        self.assertEqual(profiles(), [])
        restriction.revoked_at = self.now
        restriction.save(update_fields=["revoked_at"])
        self.assertEqual(len(profiles()), 1)

        order, round_ = self.taxi_order(OrderStatus.ASSIGNED)
        OrderAssignment.objects.create(
            order=order,
            search_round=round_,
            executor=self.driver,
            assigned_at=self.now,
            is_executing=True,
        )
        self.assertEqual(profiles(), [])

    def test_matching_filters_freshness_and_capacity_and_ranks_distance_with_fairness(self):
        second, second_lease = self.available_service(self.other)
        third, _ = self.available_service(self.third)
        order, round_ = self.taxi_order()
        self.put_point()
        self.put_point(self.other, service_id=second.pk, latitude=37.952)
        self.put_point(self.third, service_id=third.pk, latitude=37.970)
        queryset = ExecutorService.objects.filter(category=self.category)
        eligible = fresh_taxi_services(queryset, order, self.now)
        self.assertCountEqual(
            eligible.values_list("pk", flat=True), [self.service.pk, second.pk, third.pk]
        )
        self.assertEqual(
            rank_taxi_services(eligible, order, self.now, limit=3),
            [self.service.pk, second.pk, third.pk],
        )
        Invitation.objects.create(
            order=order,
            search_round=round_,
            executor=self.driver,
            executor_service=self.service,
            agreement_version=1,
            created_at=self.now,
            expires_at=self.now + timedelta(minutes=10),
        )
        self.assertEqual(
            rank_taxi_services(eligible, order, self.now, limit=3),
            [second.pk, self.service.pk, third.pk],
        )
        second_lease.stopped_at = self.now
        second_lease.save(update_fields=["stopped_at"])
        order.taxi.passenger_count = 5
        self.assertFalse(fresh_taxi_services(queryset, order, self.now).exists())
        order.taxi.passenger_count = 2
        self.assertCountEqual(
            fresh_taxi_services(queryset, order, self.now).values_list("pk", flat=True),
            [self.service.pk, third.pk],
        )
        self.assertFalse(
            fresh_taxi_services(queryset, order, self.now + timedelta(seconds=46)).exists()
        )
        text_only, _ = self.taxi_order(coordinates=False)
        self.assertEqual(
            rank_taxi_services(
                fresh_taxi_services(queryset, text_only, self.now), text_only, self.now, limit=3
            ),
            [third.pk, self.service.pk],
        )

    def test_buffer_and_cleanup_are_bounded(self):
        old = self.now - timedelta(minutes=2)
        TaxiPoint.objects.bulk_create(
            [
                TaxiPoint(
                    driver=self.driver,
                    client_point_id=uuid4(),
                    availability_session=self.lease,
                    position=Point(58.38, 37.95, srid=4326),
                    accuracy_m=12,
                    captured_at=old,
                    received_at=old,
                    expires_at=old + STORE_FOR,
                )
                for _ in range(MAX_POINTS_PER_DRIVER + 3)
            ]
        )
        self.put_point()
        self.assertEqual(TaxiPoint.objects.count(), MAX_POINTS_PER_DRIVER)
        removed = purge_expired_taxi_points(now=self.now + STORE_FOR, limit=3)
        self.assertEqual(removed, 3)
        self.assertEqual(TaxiPoint.objects.count(), MAX_POINTS_PER_DRIVER - 3)
