"""Prepare synthetic records for Playwright against an isolated Hyzmat test database.

Run from the backend's Django shell; credentials and tokens are written to the
caller-selected private file. API authorization, file reads and decisions run
through the actual HTTP server during the browser suite.
"""

import json
import os
import sys
from io import BytesIO
from pathlib import Path
from secrets import token_urlsafe
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from hyzmat.access_control.credentials import totp_for_nonce
from hyzmat.access_control.models import (
    Action,
    AdminCredential,
    Permission,
    Role,
    RoleGrant,
    Scope,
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
from hyzmat.executors import services
from hyzmat.executors.documents import upload_document
from hyzmat.executors.models import VerificationState
from hyzmat.geo.models import City, Region, RegionKind
from PIL import Image, ImageDraw

TEST_DATABASE_PREFIXES = ("hyzmat_admin_a1_test", "hyzmat_admin_e2e", "hyzmat_handoff")
User = get_user_model()


def add_grant(user, actions, *, region=None, category=None, role=Role.SUPPORT):
    scope, _ = Scope.objects.get_or_create(
        region_id=region.pk if region else None,
        category_id=category.pk if category else None,
    )
    grant = RoleGrant.objects.create(
        user=user, scope=scope, role=role, reason="Isolated synthetic browser fixture"
    )
    grant.permissions.add(
        *(Permission.objects.get_or_create(code=code)[0] for code in actions)
    )
    return str(grant.pk)


def add_actor(index, *, region, category, review=False, harmless=False):
    phone = f"+993611939{index:02d}"
    password = token_urlsafe(26) + "-Aa1!"
    user = User.objects.create_user(phone=phone)
    grants = []
    if review:
        grants.extend(
            (
                add_grant(
                    user,
                    (
                        Action.EXECUTOR_IDENTITY_REVIEW,
                        Action.EXECUTOR_IDENTITY_DOCUMENTS_READ,
                    ),
                    region=region,
                    role=Role.REGIONAL_MANAGER,
                ),
                add_grant(
                    user,
                    (
                        Action.EXECUTOR_SERVICE_REVIEW,
                        Action.EXECUTOR_SERVICE_DOCUMENTS_READ,
                    ),
                    region=region,
                    category=category,
                    role=Role.MODERATOR,
                ),
            )
        )
    if harmless:
        add_grant(user, (Action.REVIEWS_MODERATE,))
    credential = AdminCredential.objects.create(
        user=user, password_hash=make_password(password)
    )
    return {
        "phone": phone,
        "password": password,
        "totp_secret": totp_for_nonce(credential.mfa_nonce).secret,
        "id": str(user.pk),
        "grant_ids": grants,
    }


def add_region(code, ru, tk):
    region = Region.objects.create(
        code=code,
        name_ru=ru,
        name_tk=tk,
        kind=RegionKind.VELAYAT,
        is_launched=True,
        source_reference="Isolated synthetic browser fixture",
    )
    city = City.objects.create(
        region=region,
        code=f"{code}-city",
        name_ru=ru,
        name_tk=tk,
        is_launched=True,
        source_reference="Isolated synthetic browser fixture",
    )
    return region, city


def add_category(group, code, ru, tk, regions):
    category = Category.objects.create(
        group=group,
        code=code,
        name_ru=ru,
        name_tk=tk,
        workflow=Workflow.HOME_SERVICE,
        is_published=True,
    )
    category.current_config = CategoryWorkflowConfig.objects.create(
        category=category,
        assignment_modes=[AssignmentMode.DIRECT],
        default_assignment_mode=AssignmentMode.DIRECT,
        pricing_models=[PricingModel.NEGOTIATED],
    )
    category.save(update_fields=["current_config"])
    for region in regions:
        CategoryAvailability.objects.create(
            category=category, region=region, is_enabled=True
        )
    requirement = CategoryRequirement.objects.create(
        category=category,
        code="a1-proof",
        kind=RequirementKind.QUALIFICATION,
        name_ru="Учебное подтверждение квалификации",
        name_tk="Synag hünär şahadatnamasy",
        is_active=True,
        is_required=True,
    )
    return category, requirement


def evidence_png():
    image = Image.new("RGB", (384, 192), "#e8f1ee")
    draw = ImageDraw.Draw(image)
    draw.rectangle((16, 16, 367, 175), outline="#176a55", width=2)
    draw.text((36, 82), "HYZMAT A1 / SYNTHETIC TEST DOCUMENT", fill="#176a55")
    output = BytesIO()
    image.save(output, format="PNG")
    return SimpleUploadedFile(
        "a1-synthetic.png", output.getvalue(), content_type="image/png"
    )


def add_submitted_case(user, *, service=None, requirement=None):
    case = services.create_verification(user, service.pk if service else None)
    document, version = upload_document(
        user, case.pk, requirement.pk if requirement else None, evidence_png()
    )
    response_case = services.run_case_command(
        case,
        user,
        "submit",
        {},
        key=f"a1-seed-{uuid4()}",
        expected_version=version,
        authorize=lambda _: None,
    )
    case.refresh_from_db()
    assert case.state == VerificationState.SUBMITTED and response_case is not None
    return {"id": str(case.pk), "document_id": str(document.pk)}


def add_executor(index, name, *, city, category, requirement):
    phone = f"+993611938{index:02d}"
    user = User.objects.create_user(phone=phone)
    profile = services.put_profile(
        user, display_name=name, biography="", home_city_id=city.pk
    )
    service = services.create_service(
        user,
        category_id=category.pk,
        city_id=city.pk,
        service_area_id=None,
        vehicle_id=None,
        pricing_model=PricingModel.NEGOTIATED,
    )
    return {
        "id": str(profile.pk),
        "name": name,
        "account_id": str(user.pk),
        "phone": phone,
        "service_id": str(service.pk),
        "identity": add_submitted_case(user),
        "category": add_submitted_case(user, service=service, requirement=requirement),
    }


def seed():
    database = settings.DATABASES["default"]["NAME"]
    host = settings.DATABASES["default"]["HOST"]
    if (
        settings.ENVIRONMENT != "test"
        or not database.startswith(TEST_DATABASE_PREFIXES)
        or not (host in {"127.0.0.1", "localhost", "::1"} or host.startswith("/"))
        or not settings.HYZMAT_KYC_LOCAL_STORAGE
        or not settings.ADMIN_MFA_KEY
    ):
        raise RuntimeError(
            "Use an isolated local test backend with private KYC and a new MFA key"
        )
    if User.objects.exists() or Region.objects.exists() or Category.objects.exists():
        raise RuntimeError("Use a clean, migrated test database")
    destination = Path(os.environ["ADMIN_E2E_FIXTURE"]).resolve()
    if destination.exists():
        raise RuntimeError("The private fixture destination already exists")
    control = json.loads(os.environ.get("ADMIN_E2E_DATABASE_CONTROL", "null"))
    with transaction.atomic():
        region, city = add_region("a1-visible", "Учебный регион А", "Synag sebiti A")
        foreign_region, foreign_city = add_region(
            "a1-foreign", "Учебный регион Б", "Synag sebiti B"
        )
        group = CategoryGroup.objects.create(
            code="a1-services",
            name_ru="Учебные услуги",
            name_tk="Synag hyzmatlary",
            is_published=True,
        )
        category, requirement = add_category(
            group,
            "a1-repair",
            "Учебный ремонт",
            "Synag abatlaýyş",
            (region, foreign_region),
        )
        foreign_category, foreign_requirement = add_category(
            group,
            "a1-clean",
            "Учебный клининг",
            "Synag arassaçylyk",
            (region, foreign_region),
        )
        actors = {
            key: add_actor(
                index,
                region=region,
                category=foreign_category if key == "wrong_category" else category,
                review=key != "limited",
                harmless=key in {"limited", "revocation"},
            )
            for index, key in enumerate(
                (
                    "reviewer",
                    "secondary",
                    "step_up",
                    "revocation",
                    "expiry",
                    "limited",
                    "wrong_category",
                    "http_smoke",
                ),
                start=1,
            )
        }
        executors = {
            key: add_executor(
                index,
                name,
                city=own_city,
                category=own_category,
                requirement=own_requirement,
            )
            for index, (
                key,
                name,
                own_city,
                own_category,
                own_requirement,
            ) in enumerate(
                (
                    ("visible", "Учебный исполнитель А", city, category, requirement),
                    ("secondary", "Учебный исполнитель Б", city, category, requirement),
                    (
                        "other_region",
                        "Учебный исполнитель — другой регион",
                        foreign_city,
                        category,
                        requirement,
                    ),
                    (
                        "other_category",
                        "Учебный исполнитель — другая категория",
                        city,
                        foreign_category,
                        foreign_requirement,
                    ),
                    (
                        "http_smoke",
                        "Учебный исполнитель API",
                        city,
                        category,
                        requirement,
                    ),
                ),
                start=1,
            )
        }
    data = {
        "actors": actors,
        "executors": executors,
        "database_control": control,
        "sms_directory": str(settings.HYZMAT_SMS_DIRECTORY)
        if settings.HYZMAT_SMS_DIRECTORY
        else None,
        "regions": {"visible": str(region.pk), "other": str(foreign_region.pk)},
        "categories": {"visible": str(category.pk), "other": str(foreign_category.pk)},
        "review": executors["visible"]["identity"],
        "file": {"id": executors["visible"]["identity"]["document_id"]},
    }
    with os.fdopen(
        os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
    ) as output:
        json.dump(data, output, ensure_ascii=False, indent=2)
    print(
        f"Synthetic A1 fixture created with {len(actors)} staff and {len(executors)} executors",
        file=sys.stderr,
    )


if __name__ == "__main__":
    seed()
