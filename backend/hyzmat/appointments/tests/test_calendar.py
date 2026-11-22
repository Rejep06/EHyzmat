from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.db.backends.postgresql.psycopg_any import DateTimeTZRange
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from hyzmat.appointments.booking_models import AppointmentBooking, ResourceReservation
from hyzmat.appointments.calendar import (
    _grid_starts,
    _working_windows,
    available_slots,
    available_staff,
)
from hyzmat.appointments.models import (
    AppointmentBranch,
    AppointmentProvider,
    AppointmentService,
    AppointmentStaffResource,
    ProviderKind,
    StaffServicePermission,
)
from hyzmat.catalog.models import AssignmentMode, Category, CategoryGroup, PricingModel, Workflow
from hyzmat.geo.models import City, Region, RegionKind
from hyzmat.orders.models import Order, OrderStatus


class CalendarTimezoneTests(SimpleTestCase):
    def setUp(self):
        self.zone = ZoneInfo("America/New_York")

    def test_fall_fold_preserves_both_real_slots_and_closed_minutes(self):
        start = datetime(2026, 11, 1, 5, tzinfo=UTC)
        end = start + timedelta(hours=2)
        periods = _working_windows({6: [(90, 105)]}, {}, self.zone, start, end)
        self.assertEqual(
            periods,
            [
                (start + timedelta(minutes=30), start + timedelta(minutes=45)),
                (start + timedelta(minutes=90), start + timedelta(minutes=105)),
            ],
        )
        grid = _grid_starts(start, end, self.zone)
        self.assertIn(start + timedelta(minutes=30), grid)
        self.assertIn(start + timedelta(minutes=90), grid)
        self.assertEqual(len(grid), 8)

    def test_spring_gap_has_no_imaginary_slots_and_elapsed_duration(self):
        start = datetime(2026, 3, 8, 6, 45, tzinfo=UTC)
        end = start + timedelta(minutes=30)
        self.assertEqual(
            _working_windows({6: [(105, 195)]}, {}, self.zone, start, end), [(start, end)]
        )
        grid = _grid_starts(start, end, self.zone)
        self.assertEqual([slot.astimezone(self.zone).hour for slot in grid], [1, 3])
        self.assertEqual(
            _working_windows({6: [(105, 195)]}, {date(2026, 3, 8): []}, self.zone, start, end),
            [],
        )


class CalendarScheduleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.owner = users.create_user("+99365123451")
        cls.customer = users.create_user("+99365123452")
        cls.region = Region.objects.create(
            kind=RegionKind.VELAYAT, code="calendar-region", name_ru="Регион", name_tk="Welaýat"
        )
        cls.city = City.objects.create(
            region=cls.region, code="calendar-city", name_ru="Город", name_tk="Şäher"
        )
        cls.group = CategoryGroup.objects.create(
            code="calendar-group", name_ru="Салоны", name_tk="Salonlar"
        )
        cls.category = Category.objects.create(
            group=cls.group,
            code="calendar-category",
            name_ru="Стрижка",
            name_tk="Saç kesimi",
            workflow=Workflow.APPOINTMENT,
        )
        provider = AppointmentProvider.objects.create(
            owner=cls.owner, kind=ProviderKind.ORGANIZATION, display_name="Салон"
        )
        cls.branch = AppointmentBranch.objects.create(
            provider=provider,
            city=cls.city,
            name="Филиал",
            address="Адрес",
            timezone="Asia/Ashgabat",
            min_lead_minutes=0,
        )
        cls.resource = AppointmentStaffResource.objects.create(
            branch=cls.branch, display_name="Мастер"
        )
        cls.service = AppointmentService.objects.create(
            branch=cls.branch,
            category=cls.category,
            name="Стрижка",
            duration_minutes=30,
            buffer_minutes=15,
            amount_minor=2500,
        )
        StaffServicePermission.objects.create(resource=cls.resource, service=cls.service)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        self.path = f"/api/v1/executor/me/appointment-staff/{self.resource.pk}/schedule"
        self.zone = ZoneInfo(self.branch.timezone)
        day = timezone.now().astimezone(self.zone).date() + timedelta(days=1)
        self.start = datetime(day.year, day.month, day.day, 9, tzinfo=self.zone).astimezone(UTC)
        self.end = self.start + timedelta(hours=2)
        self.day = day
        self.weekly = [{"weekday": day.weekday(), "start_minute": 540, "end_minute": 660}]

    def update(self, weekly, exceptions=(), version='"1"'):
        return self.client.put(
            self.path,
            {"weekly": weekly, "exceptions": list(exceptions)},
            format="json",
            HTTP_IF_MATCH=version,
        )

    def test_schedule_auth_version_break_and_override(self):
        self.client.force_authenticate(self.customer)
        self.assertEqual(self.client.get(self.path).status_code, 404)
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.get(self.path)["ETag"], '"1"')
        split = [
            {**self.weekly[0], "end_minute": 600},
            {**self.weekly[0], "start_minute": 615},
        ]
        response = self.update(split)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response["ETag"], '"2"')
        self.assertEqual(self.update(self.weekly).status_code, 412)
        slots = available_slots(self.service, start=self.start, end=self.end)
        self.assertEqual(
            [slot.starts_at for slot in slots],
            [self.start + timedelta(minutes=minutes) for minutes in (0, 15, 75)],
        )
        self.assertTrue(all(slot.staff_ids == (self.resource.pk,) for slot in slots))
        self.assertEqual(
            available_staff(
                self.service,
                starts_at=self.start + timedelta(minutes=30),
                ends_at=self.start + timedelta(minutes=60),
            ),
            [],
        )
        response = self.update(
            split, [{"date": str(self.day), "windows": [], "reason": "Выходной"}], '"2"'
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(available_slots(self.service, start=self.start, end=self.end), [])

    def test_exception_cannot_discard_an_existing_buffered_reservation(self):
        self.assertEqual(self.update(self.weekly).status_code, 200)
        ends_at = self.start + timedelta(minutes=30)
        reserved_until = self.start + timedelta(minutes=45)
        order = Order.objects.create(
            client=self.customer,
            category=self.category,
            city=self.city,
            workflow=Workflow.APPOINTMENT,
            assignment_mode=AssignmentMode.DIRECT,
            pricing_model=PricingModel.FIXED,
            status=OrderStatus.ASSIGNED,
        )
        booking = AppointmentBooking.objects.create(
            order=order,
            service=self.service,
            resource=self.resource,
            starts_at=self.start,
            ends_at=ends_at,
            reserved_until=reserved_until,
        )
        reservation = ResourceReservation.objects.create(
            booking=booking,
            resource=self.resource,
            period=DateTimeTZRange(self.start, reserved_until, bounds="[)"),
        )
        new_schedule = [{**self.weekly[0], "end_minute": 570}]
        response = self.update(new_schedule, version='"2"')
        self.assertEqual(response.status_code, 409, response.data)
        error = response.data["error"]
        self.assertEqual(error["code"], "CALENDAR_CONFLICT")
        self.assertEqual(error["fields"]["booking_ids"], [str(booking.pk)])
        self.assertEqual(self.client.get(self.path)["ETag"], '"2"')
        reservation.refresh_from_db()
        self.assertIsNone(reservation.released_at)
        slots = available_slots(self.service, start=self.start, end=self.end)
        self.assertEqual(slots[0].starts_at, reserved_until)
        self.assertEqual(
            available_staff(
                self.service,
                starts_at=self.start,
                ends_at=ends_at,
                exclude_booking_id=booking.pk,
            )[0].pk,
            self.resource.pk,
        )

    def test_availability_ignores_dates_beyond_horizon_without_overflow(self):
        start = datetime(9999, 12, 31, 23, 30, tzinfo=UTC)
        end = start + timedelta(minutes=29)
        self.assertEqual(available_slots(self.service, start=start, end=end), [])
        self.assertEqual(available_staff(self.service, starts_at=start, ends_at=end), [])
