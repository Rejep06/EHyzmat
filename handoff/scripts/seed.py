#!/usr/bin/env python3
"""Seed a disposable local test DB. Synthetic identities, no credentials in stdout."""

import json
from datetime import timedelta
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from hyzmat.access_control.models import Action, Permission, Role, RoleGrant, Scope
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
    CategoryRequirement,
    CategoryWorkflowConfig,
    PricingModel,
    RequirementKind,
    Workflow,
)
from hyzmat.delivery.policy_models import DeliveryPolicy
from hyzmat.executors.models import (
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
from hyzmat.jobs.resume_models import CandidateResume, CandidateResumeVersion
from hyzmat.jobs.vacancy_models import (
    EmployerKind,
    EmployerProfile,
    EmployerStatus,
    EmploymentType,
    Vacancy,
    VacancyRevision,
    VacancyStatus,
    WorkplaceMode,
)

PHONES = {
    "customer": "+99366123451",
    "executor": "+99366123452",
    "employer": "+99366123453",
    "outsider": "+99366123454",
    "manager": "+99366123455",
    "owner": "+99366123456",
}
REGION = "handoff-test-region"
SOURCE = "Handoff synthetic disposable fixture"


def guard():
    db = settings.DATABASES["default"]
    if (
        settings.ENVIRONMENT != "test"
        or settings.HYZMAT_SMS_BACKEND != "file"
        or db["HOST"] not in {"127.0.0.1", "::1", "localhost", "db"}
        or not db["NAME"].startswith("hyzmat_handoff")
    ):
        raise SystemExit("Use a disposable local hyzmat_handoff* DB, HYZMAT_ENV=test and file SMS.")
    if Region.objects.filter(code=REGION).exists():
        raise SystemExit("Handoff fixture already exists. Reuse its IDs or create a new test DB.")
    if get_user_model().objects.filter(phone__in=PHONES.values()).exists():
        raise SystemExit("Seed identities already exist. Create a new disposable test DB.")


def create_category(group, region, workflow):
    category = Category.objects.create(
        group=group,
        code=f"handoff-{workflow.lower().replace('_', '-')}",
        name_ru=f"Тест {workflow}",
        name_tk=f"Synag {workflow}",
        workflow=workflow,
        is_published=True,
    )
    modes = [AssignmentMode.DIRECT]
    if workflow in {Workflow.HOME_SERVICE, Workflow.TAXI, Workflow.DELIVERY}:
        modes.append(AssignmentMode.FIRST_AVAILABLE)
    pricing = [PricingModel.FIXED]
    if workflow == Workflow.TAXI:
        modes.append(AssignmentMode.BIDDING)
        pricing.append(PricingModel.NEGOTIATED)
    category.current_config = CategoryWorkflowConfig.objects.create(
        category=category,
        assignment_modes=modes,
        default_assignment_mode=modes[0],
        pricing_models=pricing,
    )
    category.save(update_fields=["current_config"])
    CategoryAvailability.objects.create(category=category, region=region, is_enabled=True)
    return category


def approve_service(profile, category, city):
    service = ExecutorService.objects.create(
        profile=profile,
        category=category,
        city=city,
        pricing_model=PricingModel.FIXED,
        is_active=True,
    )
    service.approved_case = VerificationCase.objects.create(
        profile=profile,
        service=service,
        category=category,
        region=city.region,
        kind=VerificationKind.CATEGORY,
        state=VerificationState.APPROVED,
    )
    service.save(update_fields=["approved_case"])
    return service


def taxi_fixtures(category, service):
    requirement = CategoryRequirement.objects.create(
        category=category,
        code="handoff-vehicle",
        kind=RequirementKind.VEHICLE,
        name_ru="Тестовый транспорт",
        name_tk="Synag ulag",
    )
    service.vehicle = Vehicle.objects.create(
        profile=service.profile,
        make="Test",
        model="Fixture",
        color="Белый",
        passenger_capacity=4,
        luggage_capacity=2,
    )
    service.save(update_fields=["vehicle"])
    document = VerificationDocument.objects.create(
        case=service.approved_case,
        requirement=requirement,
        content_type="image/png",
        size_bytes=1,
        digest="0" * 64,
    )
    Qualification.objects.create(
        case=service.approved_case, requirement=requirement, proof=document
    )


def delivery_fixture(category, customer, manager, now):
    DeliveryPolicy.objects.create(
        category=category,
        version=1,
        allowed_content_codes=["test-parcel"],
        max_weight_grams=5000,
        max_length_cm=50,
        max_width_cm=50,
        max_height_cm=50,
        max_declared_value_minor=100_000,
        legal_reference=SOURCE,
        development_only=True,
        created_by=customer,
        approved_by=manager,
        approved_at=now,
        approval_key=uuid4(),
        approval_reason=SOURCE,
        approval_category_version=category.version,
    )


def appointment_fixture(executor, city, category):
    provider = AppointmentProvider.objects.create(
        owner=executor,
        kind=ProviderKind.ORGANIZATION,
        display_name="Синтетический салон",
    )
    branch = AppointmentBranch.objects.create(
        provider=provider,
        city=city,
        name="Синтетический филиал",
        address="Тестовый адрес",
        min_lead_minutes=0,
        cancel_notice_minutes=0,
    )
    staff = AppointmentStaffResource.objects.create(branch=branch, display_name="Тестовый ресурс")
    service = AppointmentService.objects.create(
        branch=branch,
        category=category,
        name="Тестовая услуга",
        duration_minutes=30,
        buffer_minutes=15,
        amount_minor=7000,
    )
    StaffServicePermission.objects.create(service=service, resource=staff)
    WeeklySchedule.objects.bulk_create(
        [
            WeeklySchedule(resource=staff, weekday=day, start_minute=0, end_minute=1440)
            for day in range(7)
        ]
    )
    return service


def job_fixture(employer_user, candidate, region, now):
    employer = EmployerProfile.objects.create(
        owner=employer_user,
        kind=EmployerKind.ORGANIZATION,
        display_name="Синтетический работодатель",
        region=region,
        status=EmployerStatus.VERIFIED,
    )
    vacancy = Vacancy.objects.create(
        employer=employer,
        region=region,
        title="Синтетическая вакансия",
        responsibilities="Тестовая отчётность",
        schedule="Тестовый график",
        conditions="Тестовый сценарий",
        workplace_mode=WorkplaceMode.REMOTE,
        employment_type=EmploymentType.FULL_TIME,
        expires_at=now + timedelta(days=7),
        published_at=now,
        status=VacancyStatus.PUBLISHED,
    )
    VacancyRevision.objects.create(
        vacancy=vacancy,
        revision=1,
        snapshot={"title": vacancy.title},
        created_by=employer_user,
    )
    resume = CandidateResume.objects.create(candidate=candidate)
    CandidateResumeVersion.objects.create(
        resume=resume,
        version=1,
        summary="Синтетическое резюме",
        skills=["Python"],
    )
    return vacancy


@transaction.atomic
def seed():
    guard()
    # Bootstrap the owner manually with configure_admin_access in the trusted terminal.
    users = {
        name: get_user_model().objects.create_user(phone=phone)
        for name, phone in PHONES.items()
        if name != "owner"
    }
    now = timezone.now()
    region = Region.objects.create(
        code=REGION,
        kind=RegionKind.VELAYAT,
        name_ru="Синтетический регион",
        name_tk="Synag welaýaty",
        is_launched=True,
        source_reference=SOURCE,
    )
    city = City.objects.create(
        region=region,
        code="handoff-test-city",
        name_ru="Синтетический город",
        name_tk="Synag şäheri",
        is_launched=True,
        source_reference=SOURCE,
    )
    group = CategoryGroup.objects.create(
        code="handoff-test-group",
        name_ru="Тест",
        name_tk="Synag",
        is_published=True,
    )
    categories = {
        workflow: create_category(group, region, workflow) for workflow in Workflow.values
    }
    profile = ExecutorProfile.objects.create(
        user=users["executor"],
        display_name="Синтетический исполнитель",
        home_city=city,
    )
    profile.identity_approved_case = VerificationCase.objects.create(
        profile=profile,
        region=region,
        kind=VerificationKind.IDENTITY,
        state=VerificationState.APPROVED,
    )
    profile.save(update_fields=["identity_approved_case"])
    services = {
        workflow: approve_service(profile, category, city)
        for workflow, category in categories.items()
    }
    taxi_fixtures(categories[Workflow.TAXI], services[Workflow.TAXI])
    delivery_fixture(categories[Workflow.DELIVERY], users["customer"], users["manager"], now)
    appointment = appointment_fixture(users["executor"], city, categories[Workflow.APPOINTMENT])
    vacancy = job_fixture(users["employer"], users["customer"], region, now)

    scope, _ = Scope.objects.get_or_create(region_id=region.pk, category_id=None)
    grant = RoleGrant.objects.create(
        user=users["manager"],
        role=Role.REGIONAL_MANAGER,
        scope=scope,
        reason=SOURCE,
    )
    grant.permissions.add(
        *(
            Permission.objects.get_or_create(code=code)[0]
            for code in (
                Action.CATALOG_PROPOSALS_REVIEW,
                Action.EXECUTOR_SERVICE_REVIEW,
            )
        )
    )
    return {
        "region": region.pk,
        "city": city.pk,
        "executor_profile": profile.pk,
        "categories": {key: value.pk for key, value in categories.items()},
        "services": {key: value.pk for key, value in services.items()},
        "appointment_service": appointment.pk,
        "vacancy": vacancy.pk,
        "phones": PHONES,
    }


print(json.dumps(seed(), default=str, ensure_ascii=False, indent=2))
