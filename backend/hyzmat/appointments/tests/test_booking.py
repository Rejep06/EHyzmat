from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, timedelta
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.db.backends.postgresql.psycopg_any import DateTimeTZRange
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from hyzmat.access_control.models import Action
from hyzmat.appointments import booking
from hyzmat.appointments.booking_models import AppointmentBooking, BookingRevision, BookingStatus
from hyzmat.appointments.calendar_models import WeeklySchedule
from hyzmat.appointments.models import (
    AppointmentBranch,
    AppointmentProvider,
    AppointmentService,
    AppointmentStaffResource,
    ProviderKind,
    StaffServicePermission,
)
from hyzmat.audit.models import AdminAction, AuditEvent
from hyzmat.billing.models import CONFIG_ID, BillingConfiguration, BillingPolicyVersion, PolicyState
from hyzmat.catalog.models import (
    AssignmentMode,
    Category,
    CategoryAvailability,
    CategoryGroup,
    CategoryWorkflowConfig,
    PricingModel,
    Workflow,
)
from hyzmat.core.errors import DomainError
from hyzmat.executors.models import (
    ExecutorProfile,
    ExecutorService,
    VerificationCase,
    VerificationKind,
    VerificationState,
)
from hyzmat.geo.models import City, Region, RegionKind
from hyzmat.notifications.models import OutboxEvent
from hyzmat.orders import commands
from hyzmat.orders.models import (
    CapacityReservation,
    Order,
    OrderAssignment,
    OrderStatus,
    SearchRound,
)
from hyzmat.orders.tests.test_admin import ADMIN, grant, operator_client, post_admin


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class AppointmentBookingTests(TransactionTestCase):
    def setUp(self):
        users = get_user_model().objects
        self.owner = users.create_user("+99367123441")
        self.customer = users.create_user("+99367123442")
        self.other = users.create_user("+99367123443")
        self.person = users.create_user("+99367123444")
        self.region = Region.objects.create(
            code="appointment-region",
            kind=RegionKind.VELAYAT,
            name_ru="Регион",
            name_tk="Welaýat",
            is_launched=True,
            source_reference="Test fixture",
        )
        self.city = City.objects.create(
            region=self.region,
            code="appointment-city",
            name_ru="Город",
            name_tk="Şäher",
            is_launched=True,
            source_reference="Test fixture",
        )
        self.group = CategoryGroup.objects.create(
            code="appointments", name_ru="Запись", name_tk="Ýazgy", is_published=True
        )
        self.category = self.category_fixture(Workflow.APPOINTMENT)
        self.approve(self.owner, self.category)
        provider = AppointmentProvider.objects.create(
            owner=self.owner, kind=ProviderKind.ORGANIZATION, display_name="Салон"
        )
        self.branch = AppointmentBranch.objects.create(
            provider=provider,
            city=self.city,
            name="Филиал",
            address="Адрес",
            timezone="Asia/Ashgabat",
            min_lead_minutes=0,
            cancel_notice_minutes=120,
        )
        self.service = AppointmentService.objects.create(
            branch=self.branch,
            category=self.category,
            name="Стрижка",
            duration_minutes=30,
            buffer_minutes=15,
            amount_minor=2500,
        )
        self.resource = self.resource_fixture()
        self.starts_at = (timezone.now().astimezone(UTC) + timedelta(hours=8)).replace(
            minute=0, second=0, microsecond=0
        )

    def category_fixture(self, workflow, *, code=None):
        category = Category.objects.create(
            group=self.group,
            code=code or workflow.lower(),
            name_ru="Услуга",
            name_tk="Hyzmat",
            workflow=workflow,
            is_published=True,
        )
        category.current_config = CategoryWorkflowConfig.objects.create(
            category=category,
            assignment_modes=[AssignmentMode.DIRECT],
            default_assignment_mode=AssignmentMode.DIRECT,
            pricing_models=[PricingModel.FIXED],
        )
        category.save(update_fields=["current_config"])
        CategoryAvailability.objects.create(category=category, region=self.region, is_enabled=True)
        return category

    def approve(self, user, category):
        profile, _ = ExecutorProfile.objects.get_or_create(
            user=user, defaults={"display_name": "Мастер", "home_city": self.city}
        )
        if profile.identity_approved_case_id is None:
            profile.identity_approved_case = VerificationCase.objects.create(
                profile=profile,
                region=self.region,
                kind=VerificationKind.IDENTITY,
                state=VerificationState.APPROVED,
            )
            profile.save(update_fields=["identity_approved_case"])
        service = ExecutorService.objects.create(
            profile=profile,
            category=category,
            city=self.city,
            pricing_model=PricingModel.FIXED,
            is_active=True,
        )
        service.approved_case = VerificationCase.objects.create(
            profile=profile,
            region=self.region,
            service=service,
            category=category,
            kind=VerificationKind.CATEGORY,
            state=VerificationState.APPROVED,
        )
        service.save(update_fields=["approved_case"])

    def resource_fixture(self, *, executor=None, permitted=True):
        resource = AppointmentStaffResource.objects.create(
            branch=self.branch, display_name="Мастер", executor=executor
        )
        if permitted:
            StaffServicePermission.objects.create(resource=resource, service=self.service)
        WeeklySchedule.objects.bulk_create(
            [
                WeeklySchedule(resource=resource, weekday=day, start_minute=0, end_minute=1440)
                for day in range(7)
            ]
        )
        return resource

    def place(self, *, offset=0, actor=None, staff=None, key=None, service_version=1):
        start = self.starts_at + timedelta(minutes=offset)
        result = booking.book(
            actor=actor or self.customer,
            idempotency_key=key or str(uuid4()),
            service_id=self.service.pk,
            service_version=service_version,
            starts_at=start,
            ends_at=start + timedelta(minutes=30),
            staff_id=staff.pk if staff else None,
        )
        return AppointmentBooking.objects.get(order_id=result.order_id)

    def command(self, action, visit, *, actor=None, key=None, **params):
        return action(
            booking_id=visit.pk,
            actor=actor or self.owner,
            expected_version=visit.version,
            idempotency_key=key or str(uuid4()),
            **params,
        )

    def move(self, visit, offset, *, key=None, staff=None):
        start = self.starts_at + timedelta(minutes=offset)
        return self.command(
            booking.reschedule,
            visit,
            key=key,
            starts_at=start,
            ends_at=start + timedelta(minutes=30),
            staff_id=staff.pk if staff else None,
        )

    def assert_error(self, code, operation, *args, **kwargs):
        with self.assertRaises(DomainError) as error:
            operation(*args, **kwargs)
        self.assertEqual(error.exception.error_code, code)
        return error.exception

    def race(self, first_operation, second_operation):
        barrier = Barrier(2, timeout=5)

        def attempt(operation):
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    pid = cursor.fetchone()[0]
                barrier.wait()
                try:
                    operation()
                except DomainError as exc:
                    return pid, exc.error_code, exc.fields
                return pid, "SUCCESS", None
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(attempt, first_operation)
            second = pool.submit(attempt, second_operation)
            outcomes = (first.result(), second.result())
        self.assertNotEqual(outcomes[0][0], outcomes[1][0])
        return outcomes

    def test_competing_overlapping_bookings_on_distinct_connections(self):
        outcomes = self.race(
            lambda: self.place(actor=self.customer),
            lambda: self.place(actor=self.other, offset=15),
        )
        self.assertCountEqual([item[1] for item in outcomes], ["SUCCESS", "SLOT_UNAVAILABLE"])
        conflict = next(item[2] for item in outcomes if item[1] == "SLOT_UNAVAILABLE")
        self.assertTrue(conflict["alternatives"])
        self.assertEqual(AppointmentBooking.objects.count(), 1)

    def test_home_acceptance_and_appointment_compete_for_the_same_person(self):
        self.approve(self.person, self.category)
        linked = self.resource_fixture(executor=self.person)
        home = self.category_fixture(Workflow.HOME_SERVICE, code="plumbing")
        self.approve(self.person, home)
        draft = commands.create(
            actor=self.other,
            idempotency_key=str(uuid4()),
            category_id=home.pk,
            city_id=self.city.pk,
            assignment_mode=AssignmentMode.DIRECT,
            pricing_model=PricingModel.FIXED,
            detail={"description": "Ремонт", "address": "Адрес"},
            terms={"amount_minor": 2000},
            scheduled_at=self.starts_at,
            scheduled_until=self.starts_at + timedelta(minutes=30),
        )
        commands.publish(
            draft.order_id,
            actor=self.other,
            expected_version=draft.status_version,
            idempotency_key=str(uuid4()),
            executor_profile_id=ExecutorProfile.objects.get(user=self.person).pk,
        )
        order = Order.objects.get(pk=draft.order_id)
        outcomes = self.race(
            lambda: commands.accept_order(
                order.pk,
                actor=self.person,
                expected_version=order.status_version,
                idempotency_key=str(uuid4()),
                search_round=order.search_round,
                agreement_version=order.pending_agreement_version,
            ),
            lambda: self.place(staff=linked),
        )
        codes = {item[1] for item in outcomes}
        self.assertIn(codes, ({"SUCCESS", "SLOT_UNAVAILABLE"}, {"SUCCESS", "EXECUTOR_BUSY"}))
        self.assertEqual(
            CapacityReservation.objects.filter(
                executor=self.person, released_at__isnull=True
            ).count(),
            1,
        )

    def test_reschedule_is_atomic_keeps_sealed_terms_and_is_idempotent(self):
        visit = self.place()
        blocker = self.place(offset=60, actor=self.other)
        original_period = visit.reservation.period
        self.assert_error("SLOT_UNAVAILABLE", self.move, visit, 30)
        visit.refresh_from_db()
        self.assertEqual(visit.reservation.period, original_period)
        self.assertEqual(visit.revisions.count(), 1)
        AppointmentService.objects.filter(pk=self.service.pk).update(
            version=2, duration_minutes=60, buffer_minutes=30, amount_minor=9999
        )
        key = str(uuid4())
        result = self.move(visit, 15, key=key)
        replay = self.move(visit, 15, key=key)
        self.assertEqual(result.status_version, 2)
        self.assertTrue(replay.replayed)
        visit.refresh_from_db()
        self.assertEqual(visit.starts_at, self.starts_at + timedelta(minutes=15))
        self.assertEqual(visit.reservation.period.upper, blocker.starts_at)
        self.assertEqual(visit.revisions.count(), 2)
        self.assertIsNotNone(visit.revisions.get(version=1).superseded_at)
        self.assertEqual(visit.current_revision.snapshot["amount_minor"], 2500)
        self.assertEqual(visit.current_revision.snapshot["duration_minutes"], 30)
        with self.assertRaises(IntegrityError), transaction.atomic():
            BookingRevision.objects.filter(booking=visit, version=1).update(snapshot={})

    def test_staff_permissions_and_service_version_are_checked(self):
        unqualified = self.resource_fixture(permitted=False)
        self.assert_error("SLOT_UNAVAILABLE", self.place, staff=unqualified)
        self.assert_error("STALE_VERSION", self.place, service_version=2)
        visit = self.place()
        self.assertEqual(visit.resource_id, self.resource.pk)

    def test_paid_policy_preserves_an_existing_booking_and_its_resource(self):
        self.approve(self.person, self.category)
        resource = self.resource_fixture(executor=self.person)
        visit = self.place(staff=resource)
        policy = BillingPolicyVersion.objects.create(
            state=PolicyState.ACTIVE,
            executor_paid_access_enforced=True,
            activated_at=timezone.now(),
        )
        BillingConfiguration.objects.update_or_create(
            pk=CONFIG_ID, defaults={"active_policy": policy}
        )

        self.assert_error("ENTITLEMENT_REQUIRED", self.place, offset=90, actor=self.other)
        self.move(visit, 30, staff=resource)
        visit.refresh_from_db()
        self.assertEqual(visit.resource_id, resource.pk)
        self.assertEqual(visit.status, BookingStatus.CONFIRMED)
        self.assertEqual(visit.reservation.period.lower, self.starts_at + timedelta(minutes=30))

    def test_unlinked_staff_cannot_start_two_visits_during_overrun(self):
        first = self.place()
        second = self.place(offset=45, actor=self.other)
        self.assert_error("INVALID_TRANSITION", self.command, booking.check_in, first)
        with patch("hyzmat.appointments.booking.timezone.now", return_value=first.starts_at):
            self.command(booking.check_in, first)
            first.refresh_from_db()
            self.command(booking.start, first)
        first.refresh_from_db()
        with patch("hyzmat.appointments.booking.timezone.now", return_value=second.starts_at):
            self.assert_error("CALENDAR_CONFLICT", self.command, booking.check_in, second)
            self.command(booking.complete, first)
            self.command(booking.check_in, second)
        second.refresh_from_db()
        self.assertEqual(second.status, BookingStatus.CHECKED_IN)
        self.assertEqual(second.order.status, OrderStatus.ARRIVED)

    def test_shared_physical_capacity_and_planned_buffer_survive_completion(self):
        self.approve(self.person, self.category)
        linked = self.resource_fixture(executor=self.person)
        other_category = self.category_fixture(Workflow.HOME_SERVICE)
        other = Order.objects.create(
            client=self.other,
            category=other_category,
            city=self.city,
            workflow=Workflow.HOME_SERVICE,
            assignment_mode=AssignmentMode.DIRECT,
            pricing_model=PricingModel.FIXED,
            status=OrderStatus.ASSIGNED,
            search_round=1,
        )
        other_round = SearchRound.objects.create(
            order=other,
            number=1,
            assignment_mode=AssignmentMode.DIRECT,
            agreement_version=1,
            started_at=timezone.now(),
            expires_at=self.starts_at,
            closed_at=timezone.now(),
        )
        external = OrderAssignment.objects.create(
            order=other, search_round=other_round, executor=self.person, assigned_at=timezone.now()
        )
        capacity = CapacityReservation.objects.create(
            assignment=external,
            executor=self.person,
            period=DateTimeTZRange(self.starts_at, self.starts_at + timedelta(minutes=30), "[)"),
        )
        self.assert_error("SLOT_UNAVAILABLE", self.place, staff=linked)
        capacity.released_at = timezone.now()
        capacity.save(update_fields=["released_at"])
        visit = self.place(staff=linked)
        assignment = visit.order.assignments.get()
        self.assertEqual(assignment.reservation.period.upper, visit.reserved_until)
        external.is_executing = True
        external.save(update_fields=["is_executing"])
        with patch("hyzmat.appointments.booking.timezone.now", return_value=visit.starts_at):
            self.assert_error("CALENDAR_CONFLICT", self.command, booking.check_in, visit)
            external.is_executing = False
            external.save(update_fields=["is_executing"])
            self.command(booking.check_in, visit)
            visit.refresh_from_db()
            self.command(booking.start, visit)
            visit.refresh_from_db()
            self.command(booking.complete, visit)
        assignment.refresh_from_db()
        self.assertIsNotNone(assignment.released_at)
        self.assertIsNone(assignment.reservation.released_at)
        self.assertIsNone(visit.reservation.released_at)
        with self.assertRaises(IntegrityError), transaction.atomic():
            CapacityReservation.objects.filter(pk=capacity.pk).update(
                released_at=None,
                period=DateTimeTZRange(visit.ends_at, visit.reserved_until, "[)"),
            )

    def test_no_show_and_reminders_respect_schedule_and_actor(self):
        visit = self.place()
        self.assertEqual(booking.emit_due_reminders(), 1)
        self.assertEqual(booking.emit_due_reminders(), 0)
        self.move(visit, 15)
        self.assertEqual(booking.emit_due_reminders(), 1)
        self.assertEqual(booking.emit_due_reminders(), 0)
        visit.refresh_from_db()
        with patch(
            "hyzmat.appointments.booking.timezone.now",
            return_value=visit.starts_at - timedelta(hours=1),
        ):
            self.assert_error(
                "INVALID_TRANSITION",
                self.command,
                booking.cancel,
                visit,
                actor=self.customer,
                reason="Изменились планы",
            )
            self.assert_error(
                "INVALID_TRANSITION",
                self.command,
                booking.no_show,
                visit,
                reason="Клиент не пришёл",
            )
        with patch("hyzmat.appointments.booking.timezone.now", return_value=visit.ends_at):
            self.assert_error(
                "FORBIDDEN_SCOPE",
                self.command,
                booking.no_show,
                visit,
                actor=self.customer,
                reason="Клиент не пришёл",
            )
            self.command(booking.no_show, visit, reason="Клиент не пришёл")
        visit.refresh_from_db()
        self.assertEqual(visit.status, BookingStatus.NO_SHOW)
        self.assertEqual(visit.order.status, OrderStatus.CANCELLED)
        self.assertIsNotNone(visit.reservation.released_at)
        reminders = OutboxEvent.objects.filter(topic="appointment.reminder", entity_id=visit.pk)
        self.assertCountEqual(reminders.values_list("entity_version", flat=True), [1, 2])

    def admin_operator(self, phone, *, write=True):
        user = get_user_model().objects.create_user(phone)
        actions = [Action.APPOINTMENTS_ADMIN_READ]
        if write:
            actions += [Action.APPOINTMENTS_ADMIN_CANCEL, Action.APPOINTMENTS_ADMIN_RESCHEDULE]
        role_grant = grant(user, actions, region=self.region.pk, category=self.category.pk)
        client, csrf = operator_client(user)
        return client, csrf, role_grant

    def test_admin_calendars_exact_scope_and_distinct_slot_states(self):
        client, _, access = self.admin_operator("+99365000531")
        hidden_category = self.category_fixture(Workflow.APPOINTMENT, code="private-catalog")
        self.approve(self.owner, hidden_category)
        hidden_service = AppointmentService.objects.create(
            branch=self.branch,
            category=hidden_category,
            name="Unscoped service",
            duration_minutes=30,
            amount_minor=3500,
        )
        StaffServicePermission.objects.create(resource=self.resource, service=hidden_service)
        else_region = Region.objects.create(code="another", kind=RegionKind.VELAYAT)
        other_grant = grant(
            access.user,
            [Action.APPOINTMENTS_ADMIN_READ],
            region=else_region.pk,
            category=hidden_category.pk,
        )
        visit = self.place()
        hidden = booking.book(
            actor=self.other,
            idempotency_key=str(uuid4()),
            service_id=hidden_service.pk,
            service_version=1,
            starts_at=self.starts_at + timedelta(hours=2),
            ends_at=self.starts_at + timedelta(hours=2, minutes=30),
        )
        invisible = AppointmentBooking.objects.get(order_id=hidden.order_id)
        bookings = client.get(ADMIN + "appointments", secure=True)
        self.assertEqual(bookings.status_code, 200, bookings.content)
        self.assertEqual([row["id"] for row in bookings.json()["results"]], [str(visit.pk)])
        self.assertEqual(
            client.get(f"{ADMIN}appointments/{invisible.pk}", secure=True).status_code, 404
        )
        for endpoint, expected in (
            ("appointment-providers", self.branch.provider_id),
            ("appointment-branches", self.branch.pk),
            ("appointment-resources", self.resource.pk),
            ("appointment-services", self.service.pk),
        ):
            rows = client.get(ADMIN + endpoint, secure=True)
            self.assertEqual(rows.status_code, 200, rows.content)
            self.assertEqual([row["id"] for row in rows.json()["results"]], [str(expected)])
        params = {
            "branch_id": self.branch.pk,
            "resource_id": self.resource.pk,
            "starts_at": self.starts_at.isoformat(),
            "ends_at": (self.starts_at + timedelta(hours=3)).isoformat(),
        }
        path = ADMIN + "appointment-calendar"
        show = client.get(path, params, secure=True)
        self.assertEqual(show.status_code, 200, show.content)
        self.assertEqual([item["booking_id"] for item in show.json()["results"]], [str(visit.pk)])
        self.assertNotIn(self.customer.phone, show.content.decode())
        slots = {**params, "state": "AVAILABLE", "service_id": self.service.pk, "limit": 1}
        first = client.get(path, slots, secure=True)
        self.assertEqual(first.status_code, 200, first.content)
        self.assertTrue(first.json()["next_cursor"])
        row = first.json()["results"][0]
        self.assertEqual(row["state"], "AVAILABLE")
        self.assertIsNone(row["booking_id"])
        self.assertEqual(row["resource_id"], str(self.resource.pk))
        cursor = first.json()["next_cursor"]
        second = client.get(path, {**slots, "cursor": cursor}, secure=True)
        self.assertEqual(second.status_code, 200, second.content)
        self.assertGreater(second.json()["results"][0]["starts_at"], row["starts_at"])
        other_grant.revoked_at = timezone.now()
        other_grant.save(update_fields=["revoked_at"])
        self.assertEqual(
            client.get(path, {**slots, "cursor": cursor}, secure=True).status_code, 400
        )

    def test_admin_booking_reschedule_and_cancel_have_immutable_terms_and_audit(self):
        visit = self.place()
        client, csrf, _ = self.admin_operator("+99365000532")
        limited, limited_csrf, _ = self.admin_operator("+99365000533", write=False)
        path = f"{ADMIN}appointments/{visit.pk}"
        selected = self.starts_at + timedelta(hours=2)
        body = {
            "starts_at": selected.isoformat(),
            "ends_at": (selected + timedelta(minutes=30)).isoformat(),
            "reason": "По обращению сторон",
        }
        denied = post_admin(limited, path + "/reschedule", limited_csrf, body, version=1)
        self.assertEqual(denied.status_code, 403, denied.content)
        self.assertEqual(
            client.post(path + "/cancel", {"reason": "Проверка"}, secure=True).status_code, 403
        )
        old_terms = visit.current_revision.snapshot
        self.service.amount_minor = 9500
        self.service.save(update_fields=["amount_minor"])
        moved = post_admin(client, path + "/reschedule", csrf, body, version=1)
        self.assertEqual(moved.status_code, 200, moved.content)
        visit.refresh_from_db()
        self.assertEqual(visit.current_revision.snapshot, old_terms)
        cancelled = post_admin(
            client, path + "/cancel", csrf, {"reason": "Служебная причина"}, version=2
        )
        self.assertEqual(cancelled.status_code, 200, cancelled.content)
        detail = client.get(path, secure=True)
        self.assertEqual(detail.status_code, 200, detail.content)
        self.assertEqual(detail.json()["status"], BookingStatus.CANCELLED)
        self.assertEqual(
            [item["action"] for item in detail.json()["admin_history"]],
            [Action.APPOINTMENTS_ADMIN_CANCEL, Action.APPOINTMENTS_ADMIN_RESCHEDULE],
        )
        self.assertNotIn("Служебная", detail.content.decode())
        self.assertEqual(detail["ETag"], '"3"')
        revisions = client.get(path + "/revisions", secure=True)
        self.assertEqual([item["version"] for item in revisions.json()["results"]], [2, 1])
        self.assertEqual(AdminAction.objects.filter(event__target_id=visit.pk).count(), 2)

    def test_admin_two_reschedules_cannot_double_reserve_target(self):
        first = self.place()
        second = self.place(offset=60, actor=self.other)
        client_a, csrf_a, _ = self.admin_operator("+99365000534")
        client_b, csrf_b, _ = self.admin_operator("+99365000535")
        selected = self.starts_at + timedelta(hours=2)
        body = {
            "starts_at": selected.isoformat(),
            "ends_at": (selected + timedelta(minutes=30)).isoformat(),
            "reason": "Подтверждённый перенос",
        }

        def move(client, csrf, visit):
            response = post_admin(
                client, f"{ADMIN}appointments/{visit.pk}/reschedule", csrf, body, version=1
            )
            if response.status_code != 200:
                err = response.json()["error"]
                raise DomainError(err["code"], err["message"], status_code=response.status_code)

        outcomes = self.race(
            lambda: move(client_a, csrf_a, first),
            lambda: move(client_b, csrf_b, second),
        )
        self.assertCountEqual([outcome[1] for outcome in outcomes], ["SUCCESS", "SLOT_UNAVAILABLE"])
        self.assertEqual(AppointmentBooking.objects.filter(starts_at=selected).count(), 1)
        self.assertEqual(
            AuditEvent.objects.filter(action=Action.APPOINTMENTS_ADMIN_RESCHEDULE).count(), 1
        )
