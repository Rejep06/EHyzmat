from datetime import timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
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
    ExecutorProfile,
    ExecutorService,
    VerificationCase,
    VerificationKind,
    VerificationState,
)
from hyzmat.geo.models import City, Region, RegionKind, ServiceArea
from hyzmat.orders.models import Order, OrderStatus

from .. import resources
from ..models import (
    AppointmentBooking,
    AppointmentBranch,
    AppointmentProvider,
    AppointmentService,
    AppointmentStaffResource,
    ProviderKind,
    StaffServicePermission,
)

PREFIX = "/api/v1/executor/me"


class AppointmentResourcesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.owner = users.create_user("+99361100011")
        cls.customer = users.create_user("+99361100012")
        cls.region = Region.objects.create(
            code="resources-region",
            name_ru="Тест",
            name_tk="Synag",
            kind=RegionKind.VELAYAT,
            is_launched=True,
            source_reference="fixture",
        )
        cls.city = City.objects.create(
            code="resources-city",
            name_ru="Тест",
            name_tk="Synag",
            region=cls.region,
            is_launched=True,
            source_reference="fixture",
        )
        group = CategoryGroup.objects.create(
            code="resources-group",
            name_ru="Тест",
            name_tk="Synag",
            is_published=True,
        )
        cls.category = Category.objects.create(
            code="resources-category",
            name_ru="Стрижка",
            name_tk="Saç kesmek",
            group=group,
            workflow=Workflow.APPOINTMENT,
            is_published=True,
        )
        cls.category.current_config = CategoryWorkflowConfig.objects.create(
            category=cls.category,
            assignment_modes=[AssignmentMode.DIRECT],
            default_assignment_mode=AssignmentMode.DIRECT,
            pricing_models=[PricingModel.FIXED],
        )
        cls.category.save(update_fields=("current_config",))
        CategoryAvailability.objects.create(
            category=cls.category, region=cls.region, is_enabled=True
        )

    def setUp(self):
        self.api = APIClient()
        self.api.force_authenticate(user=self.owner)
        self.other = APIClient()
        self.other.force_authenticate(user=self.customer)

    def command(self, method, path, data, *, expected=None, key=None, client=None):
        headers = {"Idempotency-Key": str(key or uuid4())}
        if expected is not None:
            headers["If-Match"] = f'"{expected}"'
        client = client or self.api
        return getattr(client, method)(f"{PREFIX}/{path}", data, format="json", headers=headers)

    def configured_records(self, kind=ProviderKind.ORGANIZATION):
        provider = AppointmentProvider.objects.create(
            owner=self.owner, display_name="Test", kind=kind
        )
        branch = AppointmentBranch.objects.create(
            provider=provider, city=self.city, name="Test", address="Street"
        )
        service = AppointmentService.objects.create(
            branch=branch,
            category=self.category,
            name="Haircut",
            duration_minutes=30,
            amount_minor=1200,
        )
        staff = AppointmentStaffResource.objects.create(
            branch=branch,
            display_name="Staff",
            executor=self.owner if kind == ProviderKind.INDIVIDUAL else None,
        )
        StaffServicePermission.objects.create(service=service, resource=staff)
        return provider, branch, service, staff

    def test_owner_can_manage_catalog_and_replay_writes(self):
        payload = {"kind": ProviderKind.ORGANIZATION, "display_name": "Test salon"}
        key = uuid4()
        created = self.command("post", "appointment-providers", payload, key=key)
        self.assertEqual(created.status_code, 201, created.data)
        provider = created.data["object_id"]
        replayed = self.command("post", "appointment-providers", payload, key=key)
        self.assertEqual(replayed.data, {**created.data, "replayed": True})
        conflict = self.command(
            "post", "appointment-providers", {**payload, "display_name": "Changed"}, key=key
        )
        self.assertEqual(conflict.data["error"]["code"], "IDEMPOTENCY_CONFLICT")
        branch_path = f"appointment-providers/{provider}/branches"
        branch = self.command(
            "post",
            branch_path,
            {"city_id": str(self.city.pk), "name": "Main", "address": "Street", "timezone": "UTC"},
        )
        self.assertEqual(branch.status_code, 201, branch.data)
        self.assertEqual(self.other.get(f"{PREFIX}/{branch_path}").status_code, 404)
        branch_path = f"appointment-branches/{branch.data['object_id']}"
        invalid = self.command(
            "post",
            f"{branch_path}/staff",
            {"display_name": "Staff", "executor_id": str(self.customer.pk)},
        )
        self.assertEqual(invalid.status_code, 400)
        staff = self.command("post", f"{branch_path}/staff", {"display_name": "Staff"})
        self.assertEqual(staff.status_code, 201, staff.data)
        staff_id = staff.data["object_id"]
        staff_card = self.api.get(f"{PREFIX}/appointment-staff/{staff_id}")
        self.assertFalse(staff_card.data["account_linked"])
        service = self.command(
            "post",
            f"{branch_path}/services",
            {
                "category_id": str(self.category.pk),
                "name": "Cut",
                "duration_minutes": 30,
                "amount_minor": 1000,
            },
        )
        self.assertEqual(service.status_code, 201, service.data)
        service_path = f"appointment-services/{service.data['object_id']}"
        permission = self.command(
            "put", f"{service_path}/staff", {"staff_ids": [staff_id]}, expected=1
        )
        self.assertEqual(permission.status_code, 200, permission.data)
        self.assertEqual(permission.headers["ETag"], '"2"')
        stale = self.command("patch", service_path, {"name": "Changed"}, expected=1)
        self.assertEqual(stale.data["error"]["code"], "STALE_VERSION")
        updated = self.command("patch", service_path, {"amount_minor": 2000}, expected=2)
        self.assertEqual(updated.headers["ETag"], '"3"')
        service_card = self.api.get(f"{PREFIX}/{service_path}")
        self.assertEqual(service_card.data["amount_minor"], 2000)
        branch_change = self.command(
            "patch", branch_path, {"cancel_notice_minutes": 90}, expected=1
        )
        self.assertEqual(branch_change.status_code, 200, branch_change.data)
        service_card = self.api.get(f"{PREFIX}/{service_path}")
        self.assertEqual(service_card.headers["ETag"], '"4"')
        self.assertEqual(self.other.get(f"{PREFIX}/{service_path}").status_code, 404)

    def approve(self, user, *, area=None):
        profile = ExecutorProfile.objects.create(
            user=user, display_name="Master", home_city=self.city
        )
        identity = VerificationCase.objects.create(
            profile=profile,
            region=self.region,
            kind=VerificationKind.IDENTITY,
            state=VerificationState.APPROVED,
        )
        profile.identity_approved_case = identity
        profile.save(update_fields=("identity_approved_case",))
        executor_service = ExecutorService.objects.create(
            profile=profile,
            category=self.category,
            city=self.city,
            service_area=area,
            pricing_model=PricingModel.FIXED,
            is_active=True,
        )
        approved = VerificationCase.objects.create(
            profile=profile,
            service=executor_service,
            region=self.region,
            category=self.category,
            kind=VerificationKind.CATEGORY,
            state=VerificationState.APPROVED,
        )
        executor_service.approved_case = approved
        executor_service.save(update_fields=("approved_case",))
        return executor_service

    def test_public_requires_real_city_wide_provider_and_staff_approvals(self):
        _, branch, service, staff = self.configured_records()
        self.assertFalse(resources.public_services().exists())
        area = ServiceArea.objects.create(
            city=self.city,
            code="local",
            name_ru="Зона",
            name_tk="Sebit",
            is_active=True,
            source_reference="fixture",
        )
        owner_scope = self.approve(self.owner, area=area)
        self.assertFalse(resources.public_services().exists())
        owner_scope.service_area = None
        owner_scope.save(update_fields=("service_area",))
        self.assertEqual(
            list(resources.public_services().values_list("pk", flat=True)), [service.pk]
        )
        linked = AppointmentStaffResource.objects.create(
            branch=branch, display_name="Account linked", executor=self.customer
        )
        StaffServicePermission.objects.create(service=service, resource=linked)
        self.assertEqual(
            list(resources.eligible_resources(service).values_list("pk", flat=True)), [staff.pk]
        )
        self.approve(self.customer)
        self.assertEqual(
            set(resources.eligible_resources(service).values_list("pk", flat=True)),
            {staff.pk, linked.pk},
        )
        owner_scope.is_active = False
        owner_scope.save(update_fields=("is_active",))
        self.assertFalse(resources.public_services().exists())

    def test_management_keeps_existing_visits_and_individual_identity(self):
        provider, branch, service, staff = self.configured_records(ProviderKind.INDIVIDUAL)
        attempt = self.command(
            "post", f"appointment-branches/{branch.pk}/staff", {"display_name": "Another"}
        )
        self.assertEqual(attempt.data["error"]["code"], "CONFLICT")
        starts_at = timezone.now() + timedelta(days=1)
        ends_at = starts_at + timedelta(minutes=30)
        order = Order.objects.create(
            client=self.customer,
            category=self.category,
            category_config=self.category.current_config,
            city=self.city,
            workflow=Workflow.APPOINTMENT,
            assignment_mode=AssignmentMode.DIRECT,
            pricing_model=PricingModel.FIXED,
            status=OrderStatus.ASSIGNED,
            scheduled_at=starts_at,
            scheduled_until=ends_at,
        )
        booking = AppointmentBooking.objects.create(
            order=order,
            service=service,
            resource=staff,
            starts_at=starts_at,
            ends_at=ends_at,
            reserved_until=ends_at,
        )
        for method, path, body in (
            ("patch", f"appointment-providers/{provider.pk}", {"is_active": False}),
            ("patch", f"appointment-branches/{branch.pk}", {"address": "Other street"}),
            ("patch", f"appointment-staff/{staff.pk}", {"is_active": False}),
            ("put", f"appointment-services/{service.pk}/staff", {"staff_ids": []}),
        ):
            with self.subTest(path=path):
                denied = self.command(method, path, body, expected=1)
                self.assertEqual(denied.status_code, 409, denied.data)
                self.assertEqual(denied.data["error"]["code"], "CALENDAR_CONFLICT")
        booking.refresh_from_db()
        self.assertEqual(booking.status, AppointmentBooking.Status.CONFIRMED)
        self.assertTrue(
            StaffServicePermission.objects.filter(service=service, resource=staff).exists()
        )
