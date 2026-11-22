from datetime import timedelta

from django.db import transaction
from django.db.models import F, OuterRef
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.access_control.authorization import (
    has_permission,
    is_restricted,
    require_permission,
    restricted_user_exists,
    scoped_queryset,
)
from hyzmat.access_control.models import Action
from hyzmat.accounts.models import User
from hyzmat.audit.services import record_admin_action, record_event
from hyzmat.core.errors import DomainError
from hyzmat.geo.models import Region
from hyzmat.geo.services import launched_cities, launched_regions

from .application_models import JobApplication, JobApplicationStatus
from .commands import execute_job_command, require_version
from .moderation_models import (
    ApplicationExport,
    ApplicationExportStatus,
    JobModerationDecision,
    ModerationAction,
    VacancyModerationCase,
    VacancyModerationState,
    VacancyReport,
    VacancyReportStatus,
)
from .vacancy_models import EmployerProfile, EmployerStatus, Vacancy, VacancyRevision, VacancyStatus

MAX_EXPORT_ROWS = 500
MAX_EXPORT_DAYS = 31
EXPORT_TTL = timedelta(hours=24)
EXPORT_FIELDS = ("id", "vacancy_id", "status", "created_at", "updated_at")
MODERATE = Action.JOB_VACANCIES_MODERATE
EMPLOYER_DECISIONS = (
    ModerationAction.VERIFY,
    ModerationAction.NEEDS_INFORMATION,
    ModerationAction.REJECT,
    ModerationAction.SUSPEND,
)
VACANCY_DECISIONS = (
    ModerationAction.PUBLISH,
    ModerationAction.NEEDS_INFORMATION,
    ModerationAction.REJECT,
)
REPORT_DECISIONS = (ModerationAction.UPHOLD, ModerationAction.DISMISS)
VACANCY_INTERVENTIONS = (ModerationAction.PAUSE, ModerationAction.CLOSE)


def _transition_error():
    return DomainError(
        "INVALID_TRANSITION", "Решение недоступно в текущем статусе.", status_code=409
    )


def _unavailable():
    return DomainError("FORBIDDEN_SCOPE", "Действие недоступно.", status_code=403)


def _get(queryset, pk, *, locked=False):
    if locked:
        queryset = queryset.select_for_update(of=("self",))
    obj = queryset.filter(pk=pk).first()
    if obj is None:
        raise NotFound()
    return obj


def admin_employers(actor):
    return scoped_queryset(EmployerProfile.objects.all(), actor, MODERATE, region_field="region_id")


def admin_vacancies(actor, queryset=None):
    if queryset is None:
        queryset = Vacancy.objects.all()
    return scoped_queryset(queryset, actor, MODERATE, region_field="region_id")


def vacancies_for_intervention(actor):
    scoped = scoped_queryset(
        Vacancy.objects.all(), actor, Action.JOB_VACANCIES_INTERVENE, region_field="region_id"
    )
    return admin_vacancies(actor, scoped)


def admin_reports(actor):
    return scoped_queryset(
        VacancyReport.objects.select_related("vacancy_revision"),
        actor,
        MODERATE,
        region_field="vacancy_revision__vacancy__region_id",
    )


def admin_applications(actor, action=Action.JOB_APPLICATIONS_READ, *, queryset=None):
    if queryset is None:
        queryset = JobApplication.objects.all()
    return scoped_queryset(queryset, actor, action, region_field="vacancy__region_id")


def admin_application_resume(actor, application_id, *, locked=False):
    queryset = (
        admin_applications(actor)
        .exclude(status=JobApplicationStatus.WITHDRAWN)
        .filter(
            ~restricted_user_exists(
                "jobs.resume.read",
                user_id=OuterRef("candidate_id"),
                region_id=OuterRef("vacancy__region_id"),
            ),
            candidate__status=User.Status.ACTIVE,
            resume_version__resume__candidate_id=F("candidate_id"),
            vacancy_revision__vacancy_id=F("vacancy_id"),
        )
        .select_related("vacancy_revision", "resume_version__file")
    )
    return _get(
        admin_applications(actor, Action.JOB_APPLICATIONS_RESUME_READ, queryset=queryset),
        application_id,
        locked=locked,
    )


def _current_case(vacancy):
    return VacancyModerationCase.objects.filter(
        vacancy_revision__vacancy=vacancy, vacancy_revision__revision=vacancy.revision
    )


def open_vacancy_case(vacancy):
    revision = VacancyRevision.objects.get(vacancy=vacancy, revision=vacancy.revision)
    case, created = VacancyModerationCase.objects.get_or_create(vacancy_revision=revision)
    if not created:
        if case.state != VacancyModerationState.NEEDS_INFORMATION:
            raise _transition_error()
        case.state = VacancyModerationState.PENDING
        case.save(update_fields=("state", "updated_at"))
    return case


def supersede_vacancy_case(vacancy):
    _current_case(vacancy).filter(
        state__in=(VacancyModerationState.PENDING, VacancyModerationState.NEEDS_INFORMATION)
    ).update(state=VacancyModerationState.SUPERSEDED, updated_at=timezone.now())


def vacancy_needs_information(vacancy):
    return _current_case(vacancy).filter(state=VacancyModerationState.NEEDS_INFORMATION).exists()


def vacancy_is_approved(vacancy):
    return _current_case(vacancy).filter(state=VacancyModerationState.APPROVED).exists()


def vacancy_intervention_actions(vacancy, case, actor):
    if case is None or vacancy.employer.owner_id == actor.pk:
        return ()
    if vacancy.status == VacancyStatus.PUBLISHED:
        return VACANCY_INTERVENTIONS
    if vacancy.status == VacancyStatus.PAUSED:
        return (ModerationAction.CLOSE,)
    return ()


def intervene_vacancy(request, vacancy_id, *, decision, reason, expected_version, key):
    from .vacancies import bump, emit_vacancy_event

    _get(vacancies_for_intervention(request.user), vacancy_id)

    def apply():
        vacancy = _get(
            vacancies_for_intervention(request.user).select_related("employer"),
            vacancy_id,
            locked=True,
        )
        if not vacancies_for_intervention(request.user).filter(pk=vacancy.pk).exists():
            raise NotFound()
        require_version(vacancy, expected_version)
        if vacancy.employer.owner_id == request.user.pk:
            raise _unavailable()
        case = _current_case(vacancy).select_for_update(of=("self",)).first()
        if decision not in vacancy_intervention_actions(vacancy, case, request.user):
            raise _transition_error()
        if decision == ModerationAction.PAUSE:
            case.state = VacancyModerationState.REJECTED
            case.save(update_fields=("state", "updated_at"))
            next_status = VacancyStatus.PAUSED
        else:
            next_status = VacancyStatus.CLOSED
        bump(vacancy, status=next_status)
        emit_vacancy_event(vacancy, "vacancy.closed", actor=request.user)
        return _moderation_receipt(
            request,
            model="vacancies.intervention",
            action=decision,
            target=vacancy,
            reason=reason,
            vacancy_case=case,
        )

    return execute_job_command(
        actor=request.user,
        command="jobs.vacancy.intervention",
        key=key,
        payload={
            "vacancy": vacancy_id,
            "decision": decision,
            "reason": reason,
            "version": expected_version,
        },
        operation=apply,
        rate_limit=(10, "jobs.vacancy.intervention"),
    )


def _moderation_receipt(request, *, model, action, target, reason, **reference):
    JobModerationDecision.objects.create(
        actor=request.user, action=action, reason=reason, entity_version=target.version, **reference
    )
    record_admin_action(request, f"jobs.{model}.decision", type(target).__name__, target.pk, reason)
    return target


def decide_employer(request, employer_id, *, decision, reason, expected_version, key):
    from .vacancies import bump

    scoped = admin_employers(request.user)
    _get(scoped, employer_id)

    def apply():
        employer = _get(admin_employers(request.user), employer_id, locked=True)
        require_version(employer, expected_version)
        if employer.owner_id == request.user.pk:
            raise _unavailable()
        if decision == ModerationAction.SUSPEND and employer.status == EmployerStatus.VERIFIED:
            next_status = EmployerStatus.SUSPENDED
        elif employer.status == EmployerStatus.PENDING_REVIEW or (
            employer.status == EmployerStatus.SUSPENDED and decision == ModerationAction.VERIFY
        ):
            next_status = {
                ModerationAction.VERIFY: EmployerStatus.VERIFIED,
                ModerationAction.NEEDS_INFORMATION: EmployerStatus.NEEDS_INFORMATION,
                ModerationAction.REJECT: EmployerStatus.REJECTED,
            }.get(decision)
        else:
            next_status = None
        if next_status is None:
            raise _transition_error()
        if next_status == EmployerStatus.VERIFIED and (
            not employer.owner.is_active
            or not launched_regions().filter(pk=employer.region_id).exists()
            or (
                employer.city_id is not None
                and not launched_cities()
                .filter(pk=employer.city_id, region=employer.region_id)
                .exists()
            )
        ):
            raise DomainError(
                "REGION_NOT_LAUNCHED", "Территория работодателя недоступна.", status_code=409
            )
        bump(employer, status=next_status)
        return _moderation_receipt(
            request,
            model="employers",
            action=decision,
            target=employer,
            reason=reason,
            employer=employer,
        )

    return execute_job_command(
        actor=request.user,
        command="jobs.employer.review",
        key=key,
        payload={
            "employer": employer_id,
            "decision": decision,
            "reason": reason,
            "version": expected_version,
        },
        operation=apply,
    )


def decide_vacancy(request, vacancy_id, *, decision, reason, expected_version, key):
    from .vacancies import bump, emit_vacancy_event, require_vacancy_launch

    _get(admin_vacancies(request.user), vacancy_id)

    def apply():
        vacancy = _get(admin_vacancies(request.user), vacancy_id, locked=True)
        require_version(vacancy, expected_version)
        if vacancy.employer.owner_id == request.user.pk:
            raise _unavailable()
        case = _current_case(vacancy).filter(state=VacancyModerationState.PENDING).first()
        if vacancy.status != VacancyStatus.PENDING_REVIEW or case is None:
            raise _transition_error()
        if decision == ModerationAction.PUBLISH:
            require_vacancy_launch(vacancy)
            now = timezone.now()
            if vacancy.expires_at <= now:
                raise _transition_error()
            case.state = VacancyModerationState.APPROVED
            bump(vacancy, status=VacancyStatus.PUBLISHED, published_at=now)
            emit_vacancy_event(vacancy, "vacancy.published", actor=request.user)
        elif decision == ModerationAction.NEEDS_INFORMATION:
            case.state = VacancyModerationState.NEEDS_INFORMATION
            bump(vacancy)
        elif decision == ModerationAction.REJECT:
            case.state = VacancyModerationState.REJECTED
            bump(vacancy, status=VacancyStatus.REJECTED)
        else:
            raise _transition_error()
        case.save(update_fields=("state", "updated_at"))
        return _moderation_receipt(
            request,
            model="vacancies",
            action=decision,
            target=vacancy,
            reason=reason,
            vacancy_case=case,
        )

    return execute_job_command(
        actor=request.user,
        command="jobs.vacancy.review",
        key=key,
        payload={
            "vacancy": vacancy_id,
            "decision": decision,
            "reason": reason,
            "version": expected_version,
        },
        operation=apply,
    )


def file_report(request, vacancy_id, *, category, reason, key):
    from .vacancies import is_available

    def apply():
        vacancy = _get(Vacancy.objects.all(), vacancy_id, locked=True)
        if vacancy.employer.owner_id == request.user.pk:
            raise _unavailable()
        if is_available(vacancy):
            revision = VacancyRevision.objects.get(vacancy=vacancy, revision=vacancy.revision)
        else:
            application = JobApplication.objects.filter(
                vacancy=vacancy, candidate=request.user
            ).first()
            if application is None:
                raise NotFound()
            revision = application.vacancy_revision
        if is_restricted(request.user, "jobs.vacancies.report", region_id=vacancy.region_id):
            raise _unavailable()
        report, created = VacancyReport.objects.get_or_create(
            vacancy_revision=revision,
            reporter=request.user,
            category=category,
            defaults={"reason": reason},
        )
        if not created:
            raise DomainError("CONFLICT", "Жалоба этого вида уже отправлена.", status_code=409)
        record_event(
            "jobs.vacancy.report",
            "VacancyReport",
            report.pk,
            actor=request.user,
            request_id=getattr(request, "request_id", None),
        )
        return report

    return execute_job_command(
        actor=request.user,
        command="jobs.vacancy.report",
        key=key,
        payload={"vacancy": vacancy_id, "category": category, "reason": reason},
        operation=apply,
        rate_limit=(5, "jobs.vacancy.report"),
    )


def decide_report(request, report_id, *, decision, reason, expected_version, key):
    from .vacancies import bump, emit_vacancy_event

    initial = _get(admin_reports(request.user), report_id)

    def apply():
        vacancy = _get(
            admin_vacancies(request.user), initial.vacancy_revision.vacancy_id, locked=True
        )
        report = _get(admin_reports(request.user), report_id, locked=True)
        require_version(report, expected_version)
        if request.user.pk in (report.reporter_id, vacancy.employer.owner_id):
            raise _unavailable()
        if report.status != VacancyReportStatus.OPEN or decision not in REPORT_DECISIONS:
            raise _transition_error()
        next_status = VacancyReportStatus.DISMISSED
        if decision == ModerationAction.UPHOLD:
            next_status = VacancyReportStatus.UPHELD
            if vacancy.revision == report.vacancy_revision.revision and vacancy.status in (
                VacancyStatus.PUBLISHED,
                VacancyStatus.PAUSED,
            ):
                _current_case(vacancy).update(
                    state=VacancyModerationState.REJECTED, updated_at=timezone.now()
                )
                bump(vacancy, status=VacancyStatus.PAUSED)
                emit_vacancy_event(vacancy, "vacancy.closed", actor=request.user)
        bump(report, status=next_status)
        return _moderation_receipt(
            request, model="reports", action=decision, target=report, reason=reason, report=report
        )

    return execute_job_command(
        actor=request.user,
        command="jobs.vacancy.report.review",
        key=key,
        payload={
            "report": report_id,
            "decision": decision,
            "reason": reason,
            "version": expected_version,
        },
        operation=apply,
    )


def request_application_export(request, *, region_id, created_from, created_before, reason, key):
    require_permission(request.user, Action.JOB_APPLICATIONS_EXPORT, region_id=region_id)
    if not Region.objects.filter(pk=region_id).exists():
        raise NotFound()
    if not timedelta() < created_before - created_from <= timedelta(days=MAX_EXPORT_DAYS):
        raise DomainError("BAD_REQUEST", "Укажите период экспорта не более 31 дня.")

    def apply():
        require_permission(request.user, Action.JOB_APPLICATIONS_EXPORT, region_id=region_id)
        export = ApplicationExport.objects.create(
            actor=request.user,
            region_id=region_id,
            created_from=created_from,
            created_before=created_before,
            reason=reason,
            expires_at=timezone.now() + EXPORT_TTL,
        )
        record_admin_action(
            request, "jobs.applications.export.request", "ApplicationExport", export.pk, reason
        )
        return export

    return execute_job_command(
        actor=request.user,
        command="jobs.applications.export",
        key=key,
        payload={
            "region_id": region_id,
            "created_from": created_from,
            "created_before": created_before,
            "reason": reason,
        },
        operation=apply,
        rate_limit=(3, "jobs.applications.export"),
    )


def get_application_export(actor, export_id):
    export = _get(
        ApplicationExport.objects.filter(actor=actor, expires_at__gt=timezone.now()), export_id
    )
    require_permission(actor, Action.JOB_APPLICATIONS_EXPORT, region_id=export.region_id)
    return export


@transaction.atomic
def prepare_application_exports(limit=10, now=None):
    from .vacancies import bump

    now = now or timezone.now()
    pending = list(
        ApplicationExport.objects.filter(status=ApplicationExportStatus.PENDING, expires_at__gt=now)
        .select_related("actor")
        .select_for_update(skip_locked=True, of=("self",))
        .order_by("created_at", "pk")[:limit]
    )
    for export in pending:
        if not has_permission(
            export.actor, Action.JOB_APPLICATIONS_EXPORT, region_id=export.region_id
        ):
            bump(export, status=ApplicationExportStatus.DENIED)
            continue
        rows = list(
            admin_applications(export.actor, Action.JOB_APPLICATIONS_EXPORT)
            .filter(
                vacancy__region_id=export.region_id,
                created_at__gte=export.created_from,
                created_at__lt=export.created_before,
            )
            .order_by("created_at", "pk")
            .values_list(*EXPORT_FIELDS)[: MAX_EXPORT_ROWS + 1]
        )
        if len(rows) > MAX_EXPORT_ROWS:
            bump(export, status=ApplicationExportStatus.TOO_LARGE)
        else:
            bump(
                export,
                status=ApplicationExportStatus.READY,
                rows=[[str(value) for value in row] for row in rows],
            )
        record_event("jobs.applications.export.prepare", "ApplicationExport", export.pk)
    expired = (
        ApplicationExport.objects.filter(expires_at__lte=now).exclude(rows=[]).values("pk")[:limit]
    )
    ApplicationExport.objects.filter(pk__in=expired).update(rows=[])
    return len(pending)
