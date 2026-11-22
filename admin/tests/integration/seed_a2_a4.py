"""Extend the fresh A1 synthetic fixture with isolated A2–A4 scenarios."""

import json
import os
import runpy
import sys
from datetime import timedelta
from pathlib import Path
from secrets import token_urlsafe
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.utils import timezone
from hyzmat.access_control.credentials import totp_for_nonce
from hyzmat.access_control.models import (
    Action,
    AdminCredential,
    Appeal,
    Restriction,
    RestrictionKind,
    Role,
    Sanction,
    Scope,
)
from hyzmat.case_evidence.services import (
    finalize_evidence,
    initiate_evidence,
    upload_evidence,
)
from hyzmat.cases.models import (
    CaseAction,
    CasePriority,
    CaseReason,
    CaseStatus,
    CaseTarget,
    Complaint,
    DisputeCase,
)
from hyzmat.catalog.models import (
    AssignmentMode,
    Category,
    CategoryProposal,
    PricingModel,
    ProposalStatus,
    Workflow,
)
from hyzmat.geo.models import City, Region, ServiceArea
from hyzmat.jobs.application_models import JobApplication
from hyzmat.jobs.moderation import open_vacancy_case
from hyzmat.jobs.moderation_models import (
    VacancyModerationCase,
    VacancyModerationState,
    VacancyReport,
    VacancyReportCategory,
)
from hyzmat.jobs.resume_models import CandidateResume, CandidateResumeVersion
from hyzmat.jobs.resumes import upload_resume_file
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
from hyzmat.orders.models import Order, OrderAssignment, OrderStatus, SearchRound
from hyzmat.reputation.models import Review, ReviewTargetRole, ReviewTextState

FIXTURE_SOURCE = "Isolated synthetic admin A2–A4 test fixture"
USER = get_user_model()


def staff(index, actions, *, grant, role=Role.SUPPORT, region=None, category=None):
    user = USER.objects.create_user(phone=f"+993611936{index:02d}")
    password = token_urlsafe(26) + "-Aa1!"
    credential = AdminCredential.objects.create(
        user=user, password_hash=make_password(password)
    )
    grant_id = grant(user, actions, region=region, category=category, role=role)
    return user, {
        "phone": user.phone,
        "password": password,
        "id": str(user.pk),
        "totp_secret": totp_for_nonce(credential.mfa_nonce).secret,
        "grant_ids": [grant_id],
    }


def setup_staff(fixture, seed, territory, other, category):
    grant = seed["add_grant"]
    support_actions = (
        Action.COMPLAINTS_REVIEW,
        Action.COMPLAINTS_EVIDENCE_READ,
        Action.COMPLAINTS_EVIDENCE_HOLD,
        Action.RESTRICTIONS_MANAGE,
        Action.RESTRICTION_APPEALS_REVIEW,
        Action.REVIEWS_MODERATE,
    )
    rows = (
        (
            "catalog_owner",
            Role.SUPER_ADMIN,
            None,
            None,
            (
                Action.GEO_TERRITORIES_MANAGE,
                Action.CATALOG_CATEGORIES_MANAGE,
                Action.CATALOG_PROPOSALS_REVIEW,
                Action.GRANTS_MANAGE,
            ),
        ),
        (
            "catalog_scoped",
            Role.MODERATOR,
            territory,
            category,
            (Action.CATALOG_CATEGORIES_MANAGE, Action.CATALOG_PROPOSALS_REVIEW),
        ),
        ("support", Role.MODERATOR, territory, category, support_actions),
        ("support_secondary", Role.MODERATOR, territory, category, support_actions),
        (
            "support_arbiter",
            Role.MODERATOR,
            territory,
            category,
            (*support_actions, Action.COMPLAINTS_ARBITRATE),
        ),
        ("support_other", Role.MODERATOR, other, category, support_actions),
        ("support_http", Role.MODERATOR, territory, category, support_actions),
        ("support_http_appeal", Role.MODERATOR, territory, category, support_actions),
        (
            "jobs_moderator",
            Role.MODERATOR,
            territory,
            None,
            (Action.JOB_VACANCIES_MODERATE, Action.JOB_VACANCIES_INTERVENE),
        ),
        (
            "jobs_exporter",
            Role.MODERATOR,
            territory,
            None,
            (Action.JOB_APPLICATIONS_READ, Action.JOB_APPLICATIONS_EXPORT),
        ),
        (
            "jobs_readonly",
            Role.MODERATOR,
            territory,
            None,
            (Action.JOB_APPLICATIONS_READ,),
        ),
        (
            "jobs_other",
            Role.MODERATOR,
            other,
            None,
            (Action.JOB_VACANCIES_MODERATE, Action.JOB_APPLICATIONS_READ),
        ),
    )
    # Separate test actors avoid reusing an accepted TOTP when running the full UI suite.
    rows += (
        (
            "catalog_global",
            Role.MODERATOR,
            None,
            None,
            (
                Action.CATALOG_CATEGORIES_MANAGE,
                Action.CATALOG_PROPOSALS_REVIEW,
            ),
        ),
        (
            "catalog_proposal_scoped",
            Role.MODERATOR,
            territory,
            category,
            (
                Action.CATALOG_CATEGORIES_MANAGE,
                Action.CATALOG_PROPOSALS_REVIEW,
            ),
        ),
        ("support_dashboard", Role.MODERATOR, territory, category, support_actions),
        (
            "jobs_resume",
            Role.MODERATOR,
            territory,
            None,
            (Action.JOB_APPLICATIONS_READ,),
        ),
    )
    users = {}
    for index, (label, role, region, own_category, actions) in enumerate(rows, start=1):
        user, entry = staff(
            index, actions, grant=grant, role=role, region=region, category=own_category
        )
        if label == "jobs_exporter":
            # Keep the same role and valid session when the export grant is revoked.
            grant(
                user, (Action.REVIEWS_MODERATE,), role=Role.MODERATOR, region=territory
            )
        if label == "jobs_resume":
            # Revoking the CV grant leaves metadata access and the same role intact.
            entry["grant_ids"] = [grant(
                user, (Action.JOB_APPLICATIONS_RESUME_READ,), role=Role.MODERATOR, region=territory
            )]
        fixture["actors"][label] = entry
        users[label] = user
    return users


def participant(index):
    return USER.objects.create_user(phone=f"+993611935{index:02d}")


def setup_catalog(territory, other, category, proposer):
    def proposal(label, region):
        row = CategoryProposal.objects.create(
            owner=proposer,
            name=f"Учебное предложение {label}",
            description="Синтетическое предложение для проверки маршрута модерации.",
            group=category.group,
            parent_category=category,
            region=region,
            workflow=Workflow.HOME_SERVICE,
            status=ProposalStatus.SUBMITTED,
            create_key=uuid4(),
            create_fingerprint="0" * 64,
        )
        return str(row.pk)

    city = City.objects.get(region=territory)
    area = ServiceArea.objects.create(
        city=city,
        code="a24-test-area",
        name_ru="Учебная зона",
        name_tk="Synag zolagy",
        source_reference=FIXTURE_SOURCE,
        is_active=True,
    )
    return {
        "group_id": str(category.group_id),
        "category_id": str(category.pk),
        "city_id": str(city.pk),
        "area_id": str(area.pk),
        "proposal_id": proposal("A", territory),
        "other_proposal_id": proposal("B", other),
        "grant_user_id": str(proposer.pk),
    }


def setup_jobs(territory, other):
    def employer(index, label, region, status):
        return EmployerProfile.objects.create(
            owner=participant(index),
            kind=EmployerKind.ORGANIZATION,
            display_name=f"Учебный работодатель {label}",
            region=region,
            status=status,
        )

    def vacancy(owner, label, status):
        now = timezone.now()
        row = Vacancy.objects.create(
            employer=owner,
            region=owner.region,
            city=City.objects.get(region=owner.region),
            title=f"Учебная вакансия {label}",
            responsibilities="Синтетическое описание.",
            required_skills=["Проверка"],
            workplace_mode=WorkplaceMode.REMOTE,
            employment_type=EmploymentType.FULL_TIME,
            schedule="Рабочие дни",
            conditions="Синтетические условия.",
            expires_at=now + timedelta(days=7),
            status=status,
            published_at=now if status == VacancyStatus.PUBLISHED else None,
        )
        revision = VacancyRevision.objects.create(
            vacancy=row,
            revision=1,
            snapshot={"title": row.title},
            created_by=owner.owner,
        )
        if status == VacancyStatus.PENDING_REVIEW:
            open_vacancy_case(row)
        else:
            VacancyModerationCase.objects.create(
                vacancy_revision=revision, state=VacancyModerationState.APPROVED
            )
        return row, revision

    pending = employer(1, "на проверке", territory, EmployerStatus.PENDING_REVIEW)
    pending_vacancy, _ = vacancy(pending, "на проверке", VacancyStatus.PENDING_REVIEW)
    published = employer(2, "проверен", territory, EmployerStatus.VERIFIED)
    active, active_revision = vacancy(
        published, "опубликована", VacancyStatus.PUBLISHED
    )
    foreign_owner = employer(3, "вне области", other, EmployerStatus.VERIFIED)
    foreign, foreign_revision = vacancy(
        foreign_owner, "в другом регионе", VacancyStatus.PUBLISHED
    )
    reporter = participant(4)
    file = None
    if settings.HYZMAT_JOBS_CV_LOCAL_STORAGE:
        file = upload_resume_file(
            reporter,
            SimpleUploadedFile(
                "synthetic-resume.txt",
                "Учебный текст CV · ýörite".encode(),
                content_type="text/plain",
            ),
        )
    resume = CandidateResume.objects.create(candidate=reporter)
    resume_revision = CandidateResumeVersion.objects.create(
        resume=resume,
        version=1,
        summary="PRIVATE SYNTHETIC CV - MUST NOT BE DISCLOSED",
        skills=["Тестовая квалификация"],
        file=file,
    )

    def application(row, revision):
        return JobApplication.objects.create(
            vacancy=row,
            vacancy_revision=revision,
            candidate=reporter,
            resume_version=resume_revision,
            cover_letter="PRIVATE SYNTHETIC LETTER - MUST NOT BE DISCLOSED",
        )

    visible_application = application(active, active_revision)
    foreign_application = application(foreign, foreign_revision)
    resume.version = 2
    resume.save(update_fields=["version"])
    CandidateResumeVersion.objects.create(
        resume=resume, version=2, summary="UNSUBMITTED SYNTHETIC CV UPDATE"
    )

    def report(revision, report_category):
        return VacancyReport.objects.create(
            vacancy_revision=revision,
            reporter=reporter,
            category=report_category,
            reason="Учебное обращение по опубликованной вакансии.",
        )

    return {
        "employer_id": str(pending.pk),
        "other_employer_id": str(foreign_owner.pk),
        "vacancy_id": str(pending_vacancy.pk),
        "published_vacancy_id": str(active.pk),
        "other_vacancy_id": str(foreign.pk),
        "report_id": str(report(active_revision, VacancyReportCategory.FRAUD).pk),
        "secondary_report_id": str(
            report(active_revision, VacancyReportCategory.SPAM).pk
        ),
        "other_report_id": str(
            report(foreign_revision, VacancyReportCategory.FAKE_COMPANY).pk
        ),
        "cv_file_configured": file is not None,
        "application_id": str(visible_application.pk),
        "other_application_id": str(foreign_application.pk),
    }


def add_complaint(region, category, client, executor, actor, *, safety, evidence_png):
    now = timezone.now()
    city = City.objects.get(region=region)
    order = Order.objects.create(
        client=client,
        category=category,
        city=city,
        workflow=Workflow.HOME_SERVICE,
        assignment_mode=AssignmentMode.DIRECT,
        pricing_model=PricingModel.NEGOTIATED,
        status=OrderStatus.COMPLETED,
        search_round=1,
    )
    round_ = SearchRound.objects.create(
        order=order,
        number=1,
        assignment_mode=AssignmentMode.DIRECT,
        agreement_version=1,
        started_at=now,
        expires_at=now + timedelta(minutes=5),
        closed_at=now,
    )
    OrderAssignment.objects.create(
        order=order,
        search_round=round_,
        executor=executor,
        assigned_at=now,
        released_at=now,
    )
    complaint = Complaint.objects.create(
        reporter=client,
        reported_user=executor,
        order=order,
        region=region,
        category=category,
        target_type=CaseTarget.ORDER,
        reason=CaseReason.SAFETY_THREAT if safety else CaseReason.SERVICE_QUALITY,
        priority=CasePriority.SAFETY if safety else CasePriority.STANDARD,
        description="Синтетическое описание обращения для проверки интерфейса.",
        desired_resolution="Проверить обстоятельства обращения.",
    )
    state = CaseStatus.IN_REVIEW if actor else CaseStatus.SUBMITTED
    dispute = DisputeCase.objects.create(
        complaint=complaint,
        assigned_to=actor,
        status=state,
        deadline_at=now + timedelta(days=1),
        respondent_visible_at=now if actor else None,
    )
    CaseAction.objects.create(
        dispute=dispute,
        actor=actor or client,
        kind="START_REVIEW" if actor else "SUBMITTED",
        version=1,
        status=state,
    )
    evidence_id = None
    if safety:
        upload = evidence_png()
        target, _ = initiate_evidence(
            client,
            complaint.pk,
            client_upload_id=uuid4(),
            content_type="image/png",
            size_bytes=upload.size,
        )
        upload_evidence(client, complaint.pk, target, upload)
        evidence_id = finalize_evidence(client, complaint.pk, target.pk).pk
    return complaint, {
        "id": str(complaint.pk),
        "order_id": str(order.pk),
        "evidence_id": str(evidence_id) if evidence_id else None,
    }


def setup_support(territory, other, category, actors, png):
    reporter = participant(5)
    respondent = participant(6)
    tasks = (
        ("safety", territory, actors["support"], True),
        ("unassigned", territory, None, False),
        ("other_region", other, actors["support_other"], True),
        ("http_safety", territory, actors["support_http"], True),
        ("http_unassigned", territory, None, False),
    )
    records = {}
    data = {}
    for label, region, actor, safety in tasks:
        records[label], data[label] = add_complaint(
            region,
            category,
            reporter,
            respondent,
            actor,
            safety=safety,
            evidence_png=png,
        )
    complaint = records["http_safety"]
    review = Review.objects.create(
        order=complaint.order,
        category=category,
        author=reporter,
        target=respondent,
        target_role=ReviewTargetRole.EXECUTOR,
        score=4,
        text="Учебный отзыв об исполнении.",
        text_state=ReviewTextState.PENDING,
    )
    scope, _ = Scope.objects.get_or_create(
        region_id=territory.pk, category_id=category.pk
    )
    # A separate synthetic pre-existing sanction is needed for an open appeal.
    # The HTTP suite issues and revokes its own evidence-linked sanction on http_safety.
    legacy = Restriction.objects.create(
        user=respondent,
        kind=RestrictionKind.SANCTION,
        sanction=Sanction.WARNING,
        case=records["safety"],
        evidence_id=data["safety"]["evidence_id"],
        scope=scope,
        reason=FIXTURE_SOURCE,
        issued_by=actors["support_http"],
        expires_at=timezone.now() + timedelta(days=1),
    )
    appeal = Appeal.objects.create(
        restriction=legacy, submitted_by=respondent, statement="Учебное оспаривание."
    )
    return data, {
        "review_id": str(review.pk),
        "appeal_id": str(appeal.pk),
        "restriction_id": str(legacy.pk),
    }


def main():
    seed_file = Path(__file__).with_name("seed_backend.py")
    seed = runpy.run_path(str(seed_file))
    db = settings.DATABASES["default"]
    if (
        settings.ENVIRONMENT != "test"
        or not db["NAME"].startswith(seed["TEST_DATABASE_PREFIXES"])
        or db["HOST"] not in {"localhost", "127.0.0.1", "::1"}
        or not settings.HYZMAT_CASE_EVIDENCE_LOCAL_STORAGE
        or settings.HYZMAT_SMS_BACKEND != "file"
    ):
        raise RuntimeError(
            "A2–A4 fixture requires an isolated test DB and local synthetic file providers"
        )
    destination = Path(os.environ["ADMIN_E2E_FIXTURE"]).resolve()
    if not destination.exists():
        seed["seed"]()
    if destination.stat().st_mode & 0o077:
        raise RuntimeError("Private fixture must be readable only by its owner")
    fixture = json.loads(destination.read_text(encoding="utf-8"))
    if any(key in fixture for key in ("catalog", "jobs", "complaints")):
        raise RuntimeError(
            "Extended fixture already present; use a fresh isolated A1 database"
        )
    territory = Region.objects.get(pk=fixture["regions"]["visible"], code="a1-visible")
    other = Region.objects.get(pk=fixture["regions"]["other"], code="a1-foreign")
    category = Category.objects.get(
        pk=fixture["categories"]["visible"], code="a1-repair"
    )
    with transaction.atomic():
        actors = setup_staff(fixture, seed, territory, other, category)
        fixture["catalog"] = setup_catalog(territory, other, category, participant(7))
        fixture["jobs"] = setup_jobs(territory, other)
        fixture["complaints"], fixture["support"] = setup_support(
            territory,
            other,
            category,
            actors,
            seed["evidence_png"],
        )
    temporary = destination.with_name(f".{destination.name}.{uuid4()}")
    with os.fdopen(
        os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
    ) as output:
        json.dump(fixture, output, ensure_ascii=False, indent=2)
    os.replace(temporary, destination)
    print("Synthetic A2–A4 fixture created", file=sys.stderr)


if __name__ == "__main__":
    main()
