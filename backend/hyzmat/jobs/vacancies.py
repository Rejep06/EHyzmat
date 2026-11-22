from datetime import timedelta

from django.db import transaction
from django.db.models import F, OuterRef, Q
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.access_control.authorization import is_restricted, restricted_user_exists
from hyzmat.accounts.models import User
from hyzmat.core.capabilities import FREE_LAUNCH
from hyzmat.core.errors import DomainError
from hyzmat.geo.services import launched_cities, launched_regions
from hyzmat.notifications.events import enqueue_event

from .commands import execute_job_command, require_version
from .vacancy_models import (
    MAX_EXPIRY_DAYS,
    EmployerProfile,
    EmployerStatus,
    Vacancy,
    VacancyRevision,
    VacancyStatus,
    VacancyView,
)

EDITABLE_VACANCY_STATUSES = (
    VacancyStatus.DRAFT,
    VacancyStatus.PUBLISHED,
    VacancyStatus.PAUSED,
    VacancyStatus.REJECTED,
)
TERMINAL_VACANCY_STATUSES = (VacancyStatus.CLOSED, VacancyStatus.EXPIRED)
EXPIRABLE_STATUSES = (VacancyStatus.PENDING_REVIEW, VacancyStatus.PUBLISHED, VacancyStatus.PAUSED)
VACANCY_PUBLICATION_RATE = (5, "jobs-vacancy-publication")
VACANCY_FIELDS = (
    "title",
    "responsibilities",
    "required_skills",
    "preferred_skills",
    "workplace_mode",
    "employment_type",
    "schedule",
    "experience",
    "conditions",
    "openings",
)


def bump(entity, **fields):
    for name, value in fields.items():
        setattr(entity, name, value)
    entity.version += 1
    entity.save(update_fields=[*fields, "version", "updated_at"])
    return entity


def _invalid_transition():
    return DomainError(
        "INVALID_TRANSITION", "Действие недоступно в текущем статусе.", status_code=409
    )


def _require_action(actor, action, region_id):
    if is_restricted(actor, action, region_id=region_id):
        raise DomainError("FORBIDDEN_SCOPE", "Действие недоступно.", status_code=403)


def _require_posting_enabled():
    if not FREE_LAUNCH.job_board_enabled or not FREE_LAUNCH.job_new_postings_enabled:
        raise DomainError("FEATURE_UNAVAILABLE", "Публикация вакансий недоступна.", status_code=403)


def require_territory(region_id, city_id=None):
    if not launched_regions().filter(pk=region_id).exists() or (
        city_id is not None
        and not launched_cities().filter(pk=city_id, region_id=region_id).exists()
    ):
        raise DomainError(
            "REGION_NOT_LAUNCHED", "Территория недоступна для вакансий.", status_code=409
        )


def _require_expiry(expires_at, now=None):
    now = now or timezone.now()
    if not now < expires_at <= now + timedelta(days=MAX_EXPIRY_DAYS):
        raise DomainError(
            "BAD_REQUEST", "Дата окончания должна быть в пределах ближайших 180 дней."
        )


def require_vacancy_launch(vacancy):
    _require_posting_enabled()
    employer = (
        EmployerProfile.objects.select_for_update(of=("self",), no_key=True)
        .select_related("owner")
        .get(pk=vacancy.employer_id)
    )
    if employer.status != EmployerStatus.VERIFIED or not employer.owner.is_active:
        raise DomainError(
            "EMPLOYER_VERIFICATION_REQUIRED", "Требуется проверка работодателя.", status_code=403
        )
    if employer.region_id != vacancy.region_id:
        raise DomainError("FORBIDDEN_SCOPE", "Территория вакансии недоступна.", status_code=403)
    require_territory(employer.region_id, employer.city_id)
    require_territory(vacancy.region_id, vacancy.city_id)
    _require_action(employer.owner, "jobs.vacancies.publish", vacancy.region_id)


def public_vacancies(*, now=None):
    if not FREE_LAUNCH.job_board_enabled:
        return Vacancy.objects.none()
    cities = launched_cities()
    return (
        Vacancy.objects.filter(
            status=VacancyStatus.PUBLISHED,
            expires_at__gt=now or timezone.now(),
            employer__status=EmployerStatus.VERIFIED,
            employer__owner__status=User.Status.ACTIVE,
            employer__region_id=F("region_id"),
            region__in=launched_regions(),
        )
        .filter(Q(city__isnull=True) | Q(city__in=cities, city__region_id=F("region_id")))
        .filter(
            Q(employer__city__isnull=True)
            | Q(employer__city__in=cities, employer__city__region_id=F("region_id"))
        )
        .filter(
            ~restricted_user_exists(
                "jobs.vacancies.publish",
                user_id=OuterRef("employer__owner_id"),
                region_id=OuterRef("region_id"),
            )
        )
        .select_related("employer")
    )


def is_available(vacancy, *, now=None, lock_employer=False):
    if lock_employer:
        EmployerProfile.objects.select_for_update(no_key=True).only("pk").get(
            pk=vacancy.employer_id
        )
    return public_vacancies(now=now).filter(pk=vacancy.pk).exists()


def viewed_vacancies(actor):
    queryset = public_vacancies()
    if actor and actor.is_authenticated:
        return queryset.filter(
            ~restricted_user_exists(
                "jobs.vacancies.read", user_id=actor.pk, region_id=OuterRef("region_id")
            )
        )
    return queryset


def record_view(vacancy, actor):
    if actor and actor.is_authenticated and actor.pk != vacancy.employer.owner_id:
        VacancyView.objects.get_or_create(
            vacancy=vacancy, viewer=actor, viewed_on=timezone.now().date()
        )


def get_employer(actor, *, lock=False):
    queryset = EmployerProfile.objects.filter(owner=actor)
    if lock:
        queryset = queryset.select_for_update(no_key=True)
    employer = queryset.first()
    if employer is None:
        raise NotFound()
    return employer


def create_employer(*, actor, key, fields):
    def operation():
        User.objects.select_for_update(no_key=True).only("pk").get(pk=actor.pk)
        if EmployerProfile.objects.filter(owner=actor).exists():
            raise DomainError("CONFLICT", "Профиль работодателя уже существует.", status_code=409)
        _require_action(actor, "jobs.employers.manage", fields["region_id"])
        require_territory(fields["region_id"], fields.get("city_id"))
        return EmployerProfile.objects.create(owner=actor, **fields)

    return execute_job_command(
        actor=actor, command="employers.create", key=key, payload=fields, operation=operation
    )


def update_employer(*, actor, key, expected_version, fields):
    def operation():
        employer = get_employer(actor, lock=True)
        _require_action(actor, "jobs.employers.manage", employer.region_id)
        require_version(employer, expected_version)
        if employer.status in (EmployerStatus.PENDING_REVIEW, EmployerStatus.SUSPENDED):
            raise _invalid_transition()
        region_id = fields.get("region_id", employer.region_id)
        city_id = fields.get("city_id", employer.city_id)
        _require_action(actor, "jobs.employers.manage", region_id)
        require_territory(region_id, city_id)
        if region_id != employer.region_id and employer.vacancies.exists():
            raise DomainError(
                "CONFLICT", "У профиля уже есть вакансии в текущей территории.", status_code=409
            )
        if not any(getattr(employer, name) != value for name, value in fields.items()):
            return employer
        return bump(employer, **fields, status=EmployerStatus.DRAFT)

    return execute_job_command(
        actor=actor,
        command="employers.update",
        key=key,
        payload={"version": expected_version, **fields},
        operation=operation,
    )


def submit_employer(*, actor, key, expected_version):
    def operation():
        employer = get_employer(actor, lock=True)
        _require_action(actor, "jobs.employers.manage", employer.region_id)
        require_version(employer, expected_version)
        if employer.status not in (
            EmployerStatus.DRAFT,
            EmployerStatus.REJECTED,
            EmployerStatus.NEEDS_INFORMATION,
        ):
            raise _invalid_transition()
        require_territory(employer.region_id, employer.city_id)
        return bump(employer, status=EmployerStatus.PENDING_REVIEW)

    return execute_job_command(
        actor=actor,
        command="employers.submit",
        key=key,
        payload={"version": expected_version},
        operation=operation,
    )


def owner_vacancies(actor):
    return Vacancy.objects.filter(employer__owner=actor).select_related("employer")


def get_owner_vacancy(actor, vacancy_id, *, lock=False):
    queryset = owner_vacancies(actor)
    if lock:
        queryset = queryset.select_for_update(of=("self",), no_key=True)
    vacancy = queryset.filter(pk=vacancy_id).first()
    if vacancy is None:
        raise NotFound()
    return vacancy


def _normalize_fields(fields):
    values = fields.copy()
    if "salary" in values:
        salary = values.pop("salary") or {}
        values.update(
            salary_amount_min_minor=salary.get("amount_min_minor"),
            salary_amount_max_minor=salary.get("amount_max_minor"),
            salary_currency=salary.get("currency", ""),
            salary_pay_period=salary.get("pay_period", ""),
        )
    return values


def _snapshot(vacancy):
    return {
        **{name: getattr(vacancy, name) for name in VACANCY_FIELDS},
        "employer_id": str(vacancy.employer_id),
        "employer_name": vacancy.employer.display_name,
        "employer_kind": vacancy.employer.kind,
        "region_id": str(vacancy.region_id),
        "city_id": str(vacancy.city_id) if vacancy.city_id else None,
        "salary": vacancy.salary,
        "expires_at": vacancy.expires_at.isoformat(),
    }


def _save_revision(vacancy, actor):
    return VacancyRevision.objects.create(
        vacancy=vacancy, revision=vacancy.revision, snapshot=_snapshot(vacancy), created_by=actor
    )


def emit_vacancy_event(vacancy, topic, *, actor=None):
    recipients = [vacancy.employer.owner_id]
    if topic == "vacancy.closed":
        recipients.extend(vacancy.applications.values_list("candidate_id", flat=True))
    enqueue_event(
        topic,
        entity_id=vacancy.pk,
        entity_version=vacancy.version,
        vacancy_id=vacancy.pk,
        actor_id=actor.pk if actor else None,
        recipients=recipients,
    )


def create_vacancy(*, actor, key, fields):
    def operation():
        _require_posting_enabled()
        employer = get_employer(actor, lock=True)
        _require_action(actor, "jobs.vacancies.manage", employer.region_id)
        require_territory(employer.region_id, fields.get("city_id"))
        _require_expiry(fields["expires_at"])
        vacancy = Vacancy.objects.create(
            employer=employer, region_id=employer.region_id, **_normalize_fields(fields)
        )
        _save_revision(vacancy, actor)
        return vacancy

    return execute_job_command(
        actor=actor,
        command="vacancies.create",
        key=key,
        payload=fields,
        operation=operation,
        rate_limit=(10, "vacancies.create"),
    )


def update_vacancy(*, actor, vacancy_id, key, expected_version, fields):
    from . import moderation

    def operation():
        _require_posting_enabled()
        vacancy = get_owner_vacancy(actor, vacancy_id, lock=True)
        _require_action(actor, "jobs.vacancies.manage", vacancy.region_id)
        require_version(vacancy, expected_version)
        pending = vacancy.status == VacancyStatus.PENDING_REVIEW
        if vacancy.status not in EDITABLE_VACANCY_STATUSES and not (
            pending and moderation.vacancy_needs_information(vacancy)
        ):
            raise _invalid_transition()
        require_territory(vacancy.region_id, fields.get("city_id", vacancy.city_id))
        _require_expiry(fields.get("expires_at", vacancy.expires_at))
        values = _normalize_fields(fields)
        if not any(getattr(vacancy, name) != value for name, value in values.items()):
            return vacancy
        was_public = vacancy.status == VacancyStatus.PUBLISHED
        if pending:
            moderation.supersede_vacancy_case(vacancy)
        bump(vacancy, **values, status=VacancyStatus.DRAFT, revision=vacancy.revision + 1)
        _save_revision(vacancy, actor)
        if was_public:
            emit_vacancy_event(vacancy, "vacancy.closed", actor=actor)
        return vacancy

    return execute_job_command(
        actor=actor,
        command="vacancies.update",
        key=key,
        payload={"vacancy_id": vacancy_id, "version": expected_version, **fields},
        operation=operation,
    )


def _submit(vacancy):
    from . import moderation

    _require_posting_enabled()
    if vacancy.status != VacancyStatus.DRAFT and not (
        vacancy.status == VacancyStatus.PENDING_REVIEW
        and moderation.vacancy_needs_information(vacancy)
    ):
        raise _invalid_transition()
    require_vacancy_launch(vacancy)
    _require_expiry(vacancy.expires_at)
    bump(vacancy, status=VacancyStatus.PENDING_REVIEW)
    moderation.open_vacancy_case(vacancy)
    return vacancy


def _resume(vacancy, actor):
    from . import moderation

    _require_posting_enabled()
    if vacancy.status != VacancyStatus.PAUSED or not moderation.vacancy_is_approved(vacancy):
        raise _invalid_transition()
    require_vacancy_launch(vacancy)
    _require_expiry(vacancy.expires_at)
    bump(vacancy, status=VacancyStatus.PUBLISHED, published_at=timezone.now())
    emit_vacancy_event(vacancy, "vacancy.published", actor=actor)
    return vacancy


def _end_publication(vacancy, status, *, actor=None):
    from . import moderation

    if vacancy.status == VacancyStatus.PENDING_REVIEW:
        moderation.supersede_vacancy_case(vacancy)
    bump(vacancy, status=status)
    emit_vacancy_event(vacancy, "vacancy.closed", actor=actor)
    return vacancy


def vacancy_transition(*, actor, vacancy_id, key, expected_version, action):
    def operation():
        vacancy = get_owner_vacancy(actor, vacancy_id, lock=True)
        _require_action(actor, "jobs.vacancies.manage", vacancy.region_id)
        require_version(vacancy, expected_version)
        if action == "submit":
            return _submit(vacancy)
        if action == "resume":
            return _resume(vacancy, actor)
        if action == "pause" and vacancy.status == VacancyStatus.PUBLISHED:
            return _end_publication(vacancy, VacancyStatus.PAUSED, actor=actor)
        if action == "close" and vacancy.status not in TERMINAL_VACANCY_STATUSES:
            return _end_publication(vacancy, VacancyStatus.CLOSED, actor=actor)
        raise _invalid_transition()

    return execute_job_command(
        actor=actor,
        command=f"vacancies.{action}",
        key=key,
        payload={"vacancy_id": vacancy_id, "version": expected_version},
        operation=operation,
        rate_limit=VACANCY_PUBLICATION_RATE if action in {"submit", "resume"} else None,
    )


@transaction.atomic
def expire_due(*, now=None, limit=100):
    due = list(
        Vacancy.objects.filter(status__in=EXPIRABLE_STATUSES, expires_at__lte=now or timezone.now())
        .order_by("expires_at", "pk")
        .select_for_update(skip_locked=True, no_key=True)[:limit]
    )
    for vacancy in due:
        _end_publication(vacancy, VacancyStatus.EXPIRED)
    return len(due)
