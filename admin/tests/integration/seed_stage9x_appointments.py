"""Scoped Stage 9x appointment fixtures for synthetic admin browser tests."""

from datetime import UTC, timedelta
from uuid import uuid4

from django.utils import timezone
from hyzmat.access_control.models import Action
from hyzmat.appointments import booking
from hyzmat.appointments.booking_models import AppointmentBooking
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
from hyzmat.geo.models import City


def prepare_location(owner, city, category, label):
    CategoryAvailability.objects.create(category=category, region=city.region, is_enabled=True)
    profile = ExecutorProfile.objects.create(
        user=owner, display_name=f"Учебный мастер {label}", home_city=city
    )
    profile.identity_approved_case = VerificationCase.objects.create(
        profile=profile,
        region=city.region,
        kind=VerificationKind.IDENTITY,
        state=VerificationState.APPROVED,
    )
    profile.save(update_fields=["identity_approved_case"])
    executor_service = ExecutorService.objects.create(
        profile=profile,
        category=category,
        city=city,
        pricing_model=PricingModel.FIXED,
        is_active=True,
    )
    executor_service.approved_case = VerificationCase.objects.create(
        profile=profile,
        region=city.region,
        service=executor_service,
        category=category,
        kind=VerificationKind.CATEGORY,
        state=VerificationState.APPROVED,
    )
    executor_service.save(update_fields=["approved_case"])
    provider = AppointmentProvider.objects.create(
        owner=owner, kind=ProviderKind.ORGANIZATION, display_name=f"Учебный салон {label}"
    )
    branch = AppointmentBranch.objects.create(
        provider=provider,
        city=city,
        name=f"Учебный филиал {label}",
        address="Синтетический адрес",
        timezone="Asia/Ashgabat",
        min_lead_minutes=0,
    )
    service = AppointmentService.objects.create(
        branch=branch,
        category=category,
        name=f"Учебная запись {label}",
        duration_minutes=30,
        buffer_minutes=15,
        amount_minor=2500,
    )
    resource = AppointmentStaffResource.objects.create(
        branch=branch, display_name=f"Учебный ресурс {label}"
    )
    StaffServicePermission.objects.create(resource=resource, service=service)
    WeeklySchedule.objects.bulk_create(
        [
            WeeklySchedule(resource=resource, weekday=day, start_minute=0, end_minute=1440)
            for day in range(7)
        ]
    )
    return provider, branch, service, resource


def create_booking(client, service, resource, start):
    result = booking.book(
        actor=client,
        idempotency_key=str(uuid4()),
        service_id=service.pk,
        service_version=service.version,
        starts_at=start,
        ends_at=start + timedelta(minutes=30),
        staff_id=resource.pk,
    )
    return AppointmentBooking.objects.get(order_id=result.order_id)


def seed_appointments(fixture, a1, a24):
    visible = City.objects.get(region_id=fixture["regions"]["visible"], code="a1-visible-city")
    outside = City.objects.get(region_id=fixture["regions"]["other"], code="a1-foreign-city")
    group = CategoryGroup.objects.create(
        code="stage9x-appointments",
        name_ru="Учебная запись",
        name_tk="Synag ýazgysy",
        is_published=True,
    )
    category = Category.objects.create(
        group=group,
        code="stage9x-appointment-salon",
        name_ru="Учебный салон",
        name_tk="Synag salony",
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
    provider, branch, service, resource = prepare_location(
        a24["participant"](65), visible, category, "А"
    )
    _, _, outside_service, outside_resource = prepare_location(
        a24["participant"](66), outside, category, "Б"
    )
    client = a24["participant"](67)
    starts = (timezone.now().astimezone(UTC) + timedelta(days=1)).replace(
        minute=0, second=0, microsecond=0
    )
    selected = create_booking(client, service, resource, starts)
    occupied = create_booking(client, service, resource, starts + timedelta(hours=1))
    hidden = create_booking(client, outside_service, outside_resource, starts + timedelta(hours=3))
    _, actor = a24["staff"](
        64,
        (
            Action.APPOINTMENTS_ADMIN_READ,
            Action.APPOINTMENTS_ADMIN_CANCEL,
            Action.APPOINTMENTS_ADMIN_RESCHEDULE,
        ),
        region=visible.region,
        category=category,
        grant=a1["add_grant"],
    )
    _, reader = a24["staff"](
        65,
        (Action.APPOINTMENTS_ADMIN_READ,),
        region=visible.region,
        category=category,
        grant=a1["add_grant"],
    )
    fixture["actors"]["stage9x_appointments"] = actor
    fixture["actors"]["stage9x_appointment_reader"] = reader
    fixture.setdefault("stage9x", {})["appointments"] = {
        "booking_id": str(selected.pk),
        "occupied_booking_id": str(occupied.pk),
        "outside_booking_id": str(hidden.pk),
        "provider_id": str(provider.pk),
        "branch_id": str(branch.pk),
        "service_id": str(service.pk),
        "resource_id": str(resource.pk),
        "category_id": str(category.pk),
        "starts_at": starts.isoformat(),
        "occupied_start": occupied.starts_at.isoformat(),
        "occupied_end": occupied.ends_at.isoformat(),
        "move_start": (starts + timedelta(hours=2)).isoformat(),
        "move_end": (starts + timedelta(hours=2, minutes=30)).isoformat(),
    }
