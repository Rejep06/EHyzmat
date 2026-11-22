from django.db.models import OuterRef, Q
from rest_framework.exceptions import NotFound

from hyzmat.access_control.authorization import is_restricted, restricted_user_exists
from hyzmat.core.errors import DomainError
from hyzmat.notifications.events import enqueue_event

from . import resumes, vacancies
from .application_models import JobApplication, JobApplicationActorRole, JobApplicationStatus
from .commands import execute_job_command, require_version
from .vacancy_models import EmployerProfile, EmployerStatus, Vacancy

EMPLOYER_TRANSITIONS = {
    JobApplicationStatus.SUBMITTED: (JobApplicationStatus.VIEWED, JobApplicationStatus.REJECTED),
    JobApplicationStatus.VIEWED: (JobApplicationStatus.SHORTLISTED, JobApplicationStatus.REJECTED),
    JobApplicationStatus.SHORTLISTED: (
        JobApplicationStatus.INTERVIEW,
        JobApplicationStatus.REJECTED,
    ),
    JobApplicationStatus.INTERVIEW: (JobApplicationStatus.HIRED, JobApplicationStatus.REJECTED),
}
APPLY_RATE = (5, "jobs-application-submissions")


def visible_applications(actor):
    if not actor or not actor.is_authenticated or not actor.is_active:
        return JobApplication.objects.none()
    return JobApplication.objects.filter(
        Q(candidate=actor) | Q(vacancy__employer__owner=actor),
        ~restricted_user_exists(
            "jobs.applications.read", user_id=actor.pk, region_id=OuterRef("vacancy__region_id")
        ),
    )


def application_details(queryset, actor):
    return queryset.select_related(
        "vacancy__employer", "vacancy_revision", "resume_version__file", "job_conversation"
    ).annotate(
        resume_read_blocked=restricted_user_exists(
            "jobs.applications.resume.read",
            user_id=actor.pk,
            region_id=OuterRef("vacancy__region_id"),
        )
    )


def get_application(actor, application_id):
    application = (
        application_details(visible_applications(actor), actor).filter(pk=application_id).first()
    )
    if application is None:
        raise NotFound()
    return application


def can_read_resume_snapshot(application, actor):
    if not actor or not actor.is_authenticated or not actor.is_active:
        return False
    if actor.pk != application.candidate_id and (
        actor.pk != application.vacancy.employer.owner_id
        or application.status == JobApplicationStatus.WITHDRAWN
        or application.vacancy.employer.status != EmployerStatus.VERIFIED
    ):
        return False
    return not getattr(application, "resume_read_blocked", True)


def _require_action(actor, action, vacancy):
    if is_restricted(actor, action, region_id=vacancy.region_id):
        raise DomainError("FORBIDDEN_SCOPE", "Действие недоступно.", status_code=403)


def _lock_vacancy(vacancy_id):
    vacancy = (
        Vacancy.objects.select_related("employer")
        .select_for_update(of=("self",))
        .filter(pk=vacancy_id)
        .first()
    )
    if vacancy is None:
        raise NotFound()
    return vacancy


def _lock_application(actor, application_id):
    scope = visible_applications(actor).filter(pk=application_id)
    vacancy_id = scope.values_list("vacancy_id", flat=True).first()
    if vacancy_id is None:
        raise NotFound()
    _lock_vacancy(vacancy_id)
    application = scope.select_related("vacancy__employer").select_for_update(of=("self",)).first()
    if application is None:
        raise NotFound()
    return application


def _record_status(application, actor, role, previous_status=None):
    application.status_events.create(
        actor=actor,
        actor_role=role,
        status=application.status,
        previous_status=previous_status,
        version=application.version,
    )
    enqueue_event(
        "job.application.created" if previous_status is None else "job.application.updated",
        entity_id=application.pk,
        entity_version=application.version,
        recipients=[application.candidate_id, application.vacancy.employer.owner_id],
        vacancy_id=application.vacancy_id,
        application_id=application.pk,
        actor_id=actor.pk,
    )


def create(*, actor, vacancy_id, resume_version, cover_letter, idempotency_key):
    from .chat import create_job_conversation

    def operation():
        vacancy = _lock_vacancy(vacancy_id)
        if not vacancies.is_available(vacancy, lock_employer=True):
            if vacancy.published_at is None:
                raise NotFound()
            raise DomainError(
                "VACANCY_CLOSED", "Вакансия больше не принимает отклики.", status_code=409
            )
        if vacancy.employer.owner_id == actor.pk:
            raise DomainError(
                "FORBIDDEN_SCOPE", "Нельзя откликнуться на свою вакансию.", status_code=403
            )
        _require_action(actor, "jobs.applications.apply", vacancy)
        if JobApplication.objects.filter(vacancy=vacancy, candidate=actor).exists():
            raise DomainError("ALREADY_APPLIED", "Отклик уже существует.", status_code=409)
        revision = vacancy.revisions.get(revision=vacancy.revision)
        application = JobApplication.objects.create(
            vacancy=vacancy,
            vacancy_revision=revision,
            candidate=actor,
            resume_version=resumes.current_resume_version(actor, expected_version=resume_version),
            cover_letter=cover_letter,
        )
        create_job_conversation(application)
        _record_status(application, actor, JobApplicationActorRole.CANDIDATE)
        return application

    return execute_job_command(
        actor=actor,
        command="jobs.applications.apply",
        key=idempotency_key,
        payload={
            "vacancy_id": vacancy_id,
            "resume_version": resume_version,
            "cover_letter": cover_letter,
        },
        operation=operation,
        rate_limit=APPLY_RATE,
    )


def _update_status(application, actor, role, status):
    previous_status = application.status
    application.status = status
    application.version += 1
    application.save(update_fields=["status", "version", "updated_at"])
    _record_status(application, actor, role, previous_status)
    return application


def _invalid_transition():
    return DomainError(
        "INVALID_TRANSITION", "Статус отклика не допускает это действие.", status_code=409
    )


def withdraw(*, actor, application_id, expected_version, idempotency_key):
    def operation():
        application = _lock_application(actor, application_id)
        if application.candidate_id != actor.pk:
            raise DomainError(
                "FORBIDDEN_SCOPE", "Отозвать отклик может его автор.", status_code=403
            )
        _require_action(actor, "jobs.applications.withdraw", application.vacancy)
        require_version(application, expected_version)
        if application.status == JobApplicationStatus.WITHDRAWN:
            raise _invalid_transition()
        return _update_status(
            application, actor, JobApplicationActorRole.CANDIDATE, JobApplicationStatus.WITHDRAWN
        )

    return execute_job_command(
        actor=actor,
        command="jobs.applications.withdraw",
        key=idempotency_key,
        payload={"application_id": application_id, "version": expected_version},
        operation=operation,
    )


def transition(*, actor, application_id, status, expected_version, idempotency_key):
    def operation():
        application = _lock_application(actor, application_id)
        if application.vacancy.employer.owner_id != actor.pk:
            raise DomainError(
                "FORBIDDEN_SCOPE", "Изменить статус может владелец вакансии.", status_code=403
            )
        employer = EmployerProfile.objects.select_for_update(no_key=True).get(
            pk=application.vacancy.employer_id
        )
        if employer.status != EmployerStatus.VERIFIED:
            raise DomainError(
                "EMPLOYER_VERIFICATION_REQUIRED",
                "Требуется проверка работодателя.",
                status_code=403,
            )
        _require_action(actor, "jobs.applications.status", application.vacancy)
        require_version(application, expected_version)
        if status not in EMPLOYER_TRANSITIONS.get(application.status, ()):
            raise _invalid_transition()
        return _update_status(application, actor, JobApplicationActorRole.EMPLOYER, status)

    return execute_job_command(
        actor=actor,
        command="jobs.applications.status",
        key=idempotency_key,
        payload={"application_id": application_id, "version": expected_version, "status": status},
        operation=operation,
    )
