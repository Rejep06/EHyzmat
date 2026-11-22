from datetime import UTC, datetime, time, timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from drf_spectacular.generators import SchemaGenerator
from jsonschema import Draft202012Validator, FormatChecker
from rest_framework.test import APIClient

from hyzmat.appointments.calendar_models import WeeklySchedule
from hyzmat.appointments.models import (
    AppointmentBranch,
    AppointmentProvider,
    AppointmentService,
    AppointmentStaffResource,
    ProviderKind,
    StaffServicePermission,
)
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
    ExecutorProfile,
    ExecutorService,
    VerificationCase,
    VerificationKind,
    VerificationState,
)
from hyzmat.geo.models import City, Region, RegionKind
from hyzmat.orders.models import Order, OrderStatus

BOOKINGS = "/api/v1/appointments"
AVAILABILITY = "/api/v1/appointment-availability"
SERVICES = "/api/v1/appointment-services"


class AppointmentApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.customer = users.create_user("+99364123001")
        cls.provider_user = users.create_user("+99364123002")
        cls.other = users.create_user("+99364123003")
        region = Region.objects.create(
            code="appointments-api-region",
            kind=RegionKind.VELAYAT,
            name_ru="Тестовый регион",
            name_tk="Synag welaýaty",
            is_launched=True,
            source_reference="isolated test fixture",
        )
        cls.city = City.objects.create(
            region=region,
            code="appointments-api-city",
            name_ru="Тестовый город",
            name_tk="Synag şäheri",
            is_launched=True,
            source_reference="isolated test fixture",
        )
        group = CategoryGroup.objects.create(
            code="appointments-api-group", name_ru="Салон", name_tk="Salon", is_published=True
        )
        category = Category.objects.create(
            group=group,
            code="appointments-api",
            name_ru="Стрижка",
            name_tk="Saç kesmek",
            workflow=Workflow.APPOINTMENT,
            is_published=True,
        )
        category.current_config = CategoryWorkflowConfig.objects.create(
            category=category,
            assignment_modes=[AssignmentMode.DIRECT],
            default_assignment_mode=AssignmentMode.DIRECT,
            pricing_models=[PricingModel.FIXED],
        )
        category.save(update_fields=["current_config"])
        CategoryAvailability.objects.create(category=category, region=region, is_enabled=True)
        profile = ExecutorProfile.objects.create(
            user=cls.provider_user, display_name="Тестовый салон", home_city=cls.city
        )
        profile.identity_approved_case = VerificationCase.objects.create(
            profile=profile,
            region=region,
            kind=VerificationKind.IDENTITY,
            state=VerificationState.APPROVED,
        )
        profile.save(update_fields=["identity_approved_case"])
        executor_service = ExecutorService.objects.create(
            profile=profile,
            category=category,
            city=cls.city,
            pricing_model=PricingModel.FIXED,
            is_active=True,
        )
        executor_service.approved_case = VerificationCase.objects.create(
            profile=profile,
            service=executor_service,
            category=category,
            region=region,
            kind=VerificationKind.CATEGORY,
            state=VerificationState.APPROVED,
        )
        executor_service.save(update_fields=["approved_case"])

        cls.provider = AppointmentProvider.objects.create(
            owner=cls.provider_user, kind=ProviderKind.ORGANIZATION, display_name="Салон"
        )
        cls.branch = AppointmentBranch.objects.create(
            provider=cls.provider,
            city=cls.city,
            name="Филиал",
            address="Улица, 2",
            min_lead_minutes=0,
            cancel_notice_minutes=0,
        )
        cls.service = AppointmentService.objects.create(
            branch=cls.branch,
            category=category,
            name="Стрижка",
            duration_minutes=30,
            buffer_minutes=15,
            amount_minor=7_000,
        )
        cls.staff = AppointmentStaffResource.objects.create(
            branch=cls.branch, display_name="Мастер"
        )
        cls.unqualified = AppointmentStaffResource.objects.create(
            branch=cls.branch, display_name="Другой мастер"
        )
        StaffServicePermission.objects.create(service=cls.service, resource=cls.staff)
        WeeklySchedule.objects.bulk_create(
            [
                WeeklySchedule(
                    resource=resource, weekday=weekday, start_minute=8 * 60, end_minute=18 * 60
                )
                for resource in (cls.staff, cls.unqualified)
                for weekday in range(7)
            ]
        )
        cls.contract = SchemaGenerator().get_schema(request=None, public=True)

    def setUp(self):
        self.start = datetime.combine((timezone.now() + timedelta(days=2)).date(), time(5), UTC)
        self.guest = APIClient()
        self.customer_api = self.client_for(self.customer)
        self.owner_api = self.client_for(self.provider_user)
        self.other_api = self.client_for(self.other)

    @staticmethod
    def client_for(user):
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

    def get(self, client, path, data=None, *, status=200):
        response = client.get(path, data)
        self.assertEqual(response.status_code, status, response.content)
        return response

    def post(self, client, path, data, *, status=200, version=None, key=None):
        headers = {"HTTP_IDEMPOTENCY_KEY": str(key or uuid4())}
        if version is not None:
            headers["HTTP_IF_MATCH"] = version
        response = client.post(path, data, format="json", **headers)
        self.assertEqual(response.status_code, status, response.content)
        return response

    def interval(self, offset=0):
        start = self.start + timedelta(minutes=offset)
        return {
            "starts_at": start.isoformat(),
            "ends_at": (start + timedelta(minutes=30)).isoformat(),
        }

    def booking_body(self):
        return {
            "service_id": str(self.service.pk),
            "service_version": self.service.version,
            **self.interval(),
        }

    def test_public_availability_booking_overlap_and_atomic_reschedule(self):
        catalog = self.get(self.guest, SERVICES, {"city_id": str(self.city.pk)})
        self.assert_schema(SERVICES, "get", catalog)
        card = catalog.json()["results"][0]
        self.assertEqual(card["branch"]["address"], self.branch.address)
        self.assertEqual(card["version"], self.service.version)
        self.assertEqual(card["payment_mode"], "DIRECT_AT_PROVIDER")
        self.assertNotIn("owner_id", catalog.content.decode())
        providers = self.get(self.guest, "/api/v1/appointment-providers")
        self.assert_schema("/api/v1/appointment-providers", "get", providers)
        self.assertEqual(providers.json()["results"][0]["id"], str(self.provider.pk))
        staff = self.get(
            self.guest, "/api/v1/appointment-staff", {"service_id": str(self.service.pk)}
        )
        self.assert_schema("/api/v1/appointment-staff", "get", staff)
        self.assertEqual(
            staff.json()["results"],
            [
                {
                    "id": str(self.staff.pk),
                    "branch_id": str(self.branch.pk),
                    "display_name": "Мастер",
                }
            ],
        )

        search = self.get(
            self.guest,
            AVAILABILITY,
            {
                **self.interval(),
                "service_id": str(self.service.pk),
                "branch_id": str(self.branch.pk),
                "ends_at": (self.start + timedelta(hours=2)).isoformat(),
                "limit": 2,
            },
        )
        self.assert_schema(AVAILABILITY, "get", search)
        self.assertEqual(search.json()["time_zone"], self.branch.timezone)
        self.assertEqual(len(search.json()["results"]), 2)
        self.assertEqual(search.json()["results"][0]["staff_ids"], [str(self.staff.pk)])

        key = uuid4()
        body = self.booking_body()
        created = self.post(self.customer_api, BOOKINGS, body, status=201, key=key)
        self.assert_schema(BOOKINGS, "post", created)
        url = created["Location"]
        self.assertEqual(created["ETag"], '"1"')
        self.get(self.other_api, url, status=404)
        state = self.get(self.owner_api, url)
        self.assert_schema(f"{BOOKINGS}/{{booking_id}}", "get", state)
        self.assertEqual(state.json()["status"], "CONFIRMED")
        self.assertEqual(state.json()["terms"]["amount_minor"], 7_000)
        self.assertEqual(state.json()["staff_id"], str(self.staff.pk))
        self.assertNotIn(self.customer.phone, state.content.decode())

        conflict = self.post(self.other_api, BOOKINGS, {**body, **self.interval(30)}, status=409)
        self.assert_schema(BOOKINGS, "post", conflict)
        self.assertEqual(conflict.json()["error"]["code"], "SLOT_UNAVAILABLE")
        alternatives = conflict.json()["error"]["fields"]["alternatives"]
        self.assertTrue(alternatives)
        self.assertEqual(alternatives[0]["staff_ids"], [str(self.staff.pk)])

        moved = self.post(
            self.customer_api,
            f"{url}/reschedule",
            {**self.interval(15), "staff_id": str(self.staff.pk)},
            version=created["ETag"],
        )
        self.assertEqual(moved["ETag"], '"2"')
        revisions = self.get(self.customer_api, f"{url}/revisions")
        self.assert_schema(f"{BOOKINGS}/{{booking_id}}/revisions", "get", revisions)
        current, former = revisions.json()["results"]
        self.assertEqual((current["version"], former["version"]), (2, 1))
        self.assertIsNone(current["superseded_at"])
        self.assertIsNotNone(former["superseded_at"])
        self.assertEqual(current["snapshot"]["amount_minor"], former["snapshot"]["amount_minor"])
        replay = self.post(self.customer_api, BOOKINGS, body, status=201, key=key)
        self.assertTrue(replay.json()["replayed"])
        self.assertEqual(replay["ETag"], '"1"')
        self.assertEqual(replay.json()["booking_id"], created.json()["booking_id"])
        self.assertEqual(Order.objects.filter(workflow=Workflow.APPOINTMENT).count(), 1)

    def test_visit_lifecycle_booking_validation_and_history(self):
        body = self.booking_body()
        wrong_terms = self.post(
            self.customer_api, BOOKINGS, {**body, "service_version": 99}, status=412
        )
        self.assertEqual(wrong_terms.json()["error"]["code"], "STALE_VERSION")
        self.post(
            self.customer_api,
            BOOKINGS,
            {**body, "starts_at": self.start.astimezone().replace(tzinfo=None).isoformat()},
            status=400,
        )
        created = self.post(self.customer_api, BOOKINGS, body, status=201)
        url = created["Location"]
        self.post(self.other_api, f"{url}/check-in", {}, status=404, version=created["ETag"])
        self.post(self.customer_api, f"{url}/cancel", {"reason": "Отмена"}, status=428)
        self.post(
            self.customer_api, f"{url}/cancel", {"reason": "Отмена"}, status=412, version='"999"'
        )
        future = self.get(self.owner_api, BOOKINGS, {"period": "UPCOMING"})
        self.assert_schema(BOOKINGS, "get", future)
        self.assertEqual(future.json()["results"][0]["id"], created.json()["booking_id"])

        with patch("hyzmat.appointments.booking.timezone.now", return_value=self.start):
            self.post(
                self.owner_api,
                f"{url}/check-in",
                {"status": "COMPLETED"},
                status=400,
                version=created["ETag"],
            )
            checked_in = self.post(self.owner_api, f"{url}/check-in", {}, version=created["ETag"])
            started = self.post(self.owner_api, f"{url}/start", {}, version=checked_in["ETag"])
            self.post(self.owner_api, f"{url}/complete", {}, version=started["ETag"])
        state = self.get(self.customer_api, url).json()
        self.assertEqual(state["status"], "COMPLETED")
        self.assertEqual(state["available_actions"], [])
        past = self.get(self.customer_api, BOOKINGS, {"period": "HISTORY"})
        self.assertEqual(past.json()["results"][0]["id"], created.json()["booking_id"])
        order = Order.objects.get(pk=created.json()["order_id"])
        self.assertEqual(order.status, OrderStatus.COMPLETED)
