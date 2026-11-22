import json
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from hyzmat.accounts.sessions import start_session
from hyzmat.appointments.booking_models import AppointmentBooking, BookingStatus
from hyzmat.appointments.models import (
    AppointmentBranch,
    AppointmentProvider,
    AppointmentService,
    AppointmentStaffResource,
    ProviderKind,
)
from hyzmat.catalog.models import AssignmentMode, Category, CategoryGroup, PricingModel, Workflow
from hyzmat.geo.models import City, Region, RegionKind
from hyzmat.notifications.events import publish_pending
from hyzmat.notifications.inbox import read_deliveries
from hyzmat.notifications.models import EventTopic, PushDelivery, PushSmsFallback
from hyzmat.notifications.push import dispatch_push, dispatch_sms_fallback, set_preference
from hyzmat.orders.events import record_event
from hyzmat.orders.models import Order, OrderAssignment, OrderStatus, SearchRound


class AppointmentInboxTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.customer = users.create(phone="+99361122501")
        cls.owner = users.create(phone="+99361122502")
        cls.previous = users.create(phone="+99361122503")
        cls.outsider = users.create(phone="+99361122504")
        region = Region.objects.create(
            code="appointment-events-region",
            kind=RegionKind.VELAYAT,
            name_ru="Регион",
            name_tk="Test",
        )
        city = City.objects.create(
            region=region, code="appointment-events-city", name_ru="Город", name_tk="Test"
        )
        group = CategoryGroup.objects.create(
            code="appointment-events", name_ru="Запись", name_tk="Test"
        )
        category = Category.objects.create(
            group=group,
            code="appointment-events-haircut",
            name_ru="Стрижка",
            name_tk="Test",
            workflow=Workflow.APPOINTMENT,
        )
        provider = AppointmentProvider.objects.create(
            owner=cls.owner, kind=ProviderKind.ORGANIZATION, display_name="Тестовый салон"
        )
        branch = AppointmentBranch.objects.create(
            provider=provider, city=city, name="Филиал", address="Закрытый адрес для теста"
        )
        service = AppointmentService.objects.create(
            branch=branch, category=category, name="Стрижка", duration_minutes=30, amount_minor=1000
        )
        current = AppointmentStaffResource.objects.create(branch=branch, display_name="Мастер")
        now = timezone.now()
        start, end = now + timedelta(hours=2), now + timedelta(hours=2, minutes=30)
        cls.order = Order.objects.create(
            client=cls.customer,
            city=city,
            category=category,
            workflow=Workflow.APPOINTMENT,
            assignment_mode=AssignmentMode.DIRECT,
            pricing_model=PricingModel.FIXED,
            status=OrderStatus.ASSIGNED,
            status_version=2,
            search_round=1,
            scheduled_at=start,
            scheduled_until=end,
        )
        cls.booking = AppointmentBooking.objects.create(
            order=cls.order,
            service=service,
            resource=current,
            starts_at=start,
            ends_at=end,
            reserved_until=end,
            version=2,
            revision=2,
        )
        old_round = SearchRound.objects.create(
            order=cls.order,
            number=1,
            agreement_version=1,
            assignment_mode=AssignmentMode.DIRECT,
            started_at=now,
            expires_at=now,
            closed_at=now,
        )
        OrderAssignment.objects.create(
            order=cls.order,
            search_round=old_round,
            executor=cls.previous,
            assigned_at=now,
            released_at=now,
        )
        for topic, version in (
            (EventTopic.APPOINTMENT_BOOKED, 1),
            (EventTopic.APPOINTMENT_REMINDER, 1),
            (EventTopic.APPOINTMENT_RESCHEDULED, 2),
            (EventTopic.APPOINTMENT_REMINDER, 2),
        ):
            record_event(
                cls.order,
                topic,
                entity_id=cls.booking.pk,
                entity_version=version,
                recipients=[cls.customer.pk, cls.owner.pk, cls.previous.pk, cls.outsider.pk],
            )
        publish_pending()

    def read(self, user):
        return [
            (event["type"], event["entity_version"])
            for _, event in read_deliveries(user, 0, limit=20)
        ]

    def test_test_sms_fallback_is_opt_in_deduplicated_and_rechecks_reminder(self):
        parent = Path(self.enterContext(TemporaryDirectory()))
        push, sms = parent / "push", parent / "sms"
        push.mkdir(mode=0o755)
        self.enterContext(
            self.settings(
                ENVIRONMENT="test",
                HYZMAT_PUSH_BACKEND="file",
                HYZMAT_PUSH_DIRECTORY=push,
                HYZMAT_PUSH_SMS_FALLBACK=True,
                HYZMAT_SMS_BACKEND="file",
                HYZMAT_SMS_DIRECTORY=sms,
            )
        )
        for _ in range(2):
            start_session(self.customer, uuid4(), timezone.now())
        for device in self.customer.devices.all():
            set_preference(device.pk, True, sms_fallback_enabled=True)
        for version in (3, 4):
            AppointmentBooking.objects.filter(pk=self.booking.pk).update(version=version)
            record_event(
                self.order,
                EventTopic.APPOINTMENT_REMINDER,
                entity_id=self.booking.pk,
                entity_version=version,
                recipients=[self.customer.pk],
            )
            self.assertEqual(publish_pending(), 1)
            with self.assertLogs("hyzmat.notifications.push", level="WARNING"):
                for _ in range(3):
                    self.assertEqual(dispatch_push(), 2)
                    PushDelivery.objects.update(next_attempt_at=timezone.now())
            if version == 4:
                AppointmentBooking.objects.filter(pk=self.booking.pk).update(version=5)
            self.assertEqual(dispatch_sms_fallback(), 1)
            self.assertEqual(dispatch_sms_fallback(), 0)

        files = list(sms.iterdir())
        self.assertEqual(len(files), 1)
        self.assertEqual(
            json.loads(files[0].read_text()),
            {"phone": self.customer.phone, "message": "Новое уведомление. Откройте приложение."},
        )
        self.assertEqual(PushSmsFallback.objects.filter(sent=True).count(), 1)

    def test_reminders_follow_current_version_and_former_staff_only_sees_transfer(self):
        self.assertEqual(self.read(self.previous), [(EventTopic.APPOINTMENT_RESCHEDULED, 2)])
        self.assertEqual(self.read(self.outsider), [])
        expected = [
            (EventTopic.APPOINTMENT_BOOKED, 1),
            (EventTopic.APPOINTMENT_RESCHEDULED, 2),
            (EventTopic.APPOINTMENT_REMINDER, 2),
        ]
        self.assertEqual(self.read(self.owner), expected)
        self.assertEqual(self.read(self.customer), expected)

        AppointmentBooking.objects.filter(pk=self.booking.pk).update(
            status=BookingStatus.CANCELLED, reason="Отменено", version=3
        )
        self.assertEqual(self.read(self.owner), expected[:-1])

    def test_provider_reads_common_order_and_former_staff_cannot_read_it(self):
        client = APIClient()
        path = f"/api/v1/orders/{self.order.pk}"
        client.force_authenticate(self.owner)
        response = client.get(path)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["appointment_id"], str(self.booking.pk))
        self.assertEqual(response.json()["booking_status"], BookingStatus.CONFIRMED)
        self.assertEqual(client.get(f"{path}/events").status_code, 200)
        self.assertEqual(client.get(f"{path}/agreements").json()["results"], [])
        client.force_authenticate(self.previous)
        self.assertEqual(client.get(path).status_code, 404)
