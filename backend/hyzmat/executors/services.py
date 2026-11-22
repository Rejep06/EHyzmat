import hashlib
import json
from datetime import timedelta
from itertools import pairwise

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Exists, F, Func, JSONField, OuterRef, Prefetch, Q, Subquery
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.access_control.authorization import (
    has_permission,
    is_restricted,
    restricted_user_exists,
    scoped_queryset,
)
from hyzmat.access_control.models import Action
from hyzmat.billing.entitlements import require_standard, standard_access_filter, start_trial
from hyzmat.catalog.models import Category, CategoryRequirement, Workflow
from hyzmat.catalog.services import (
    category_available,
    required_vehicle_requirements,
    visible_in_service_city,
)
from hyzmat.core.errors import DomainError
from hyzmat.geo.models import City, ServiceArea

from .models import (
    AvailabilitySession,
    ExecutorProfile,
    ExecutorService,
    Qualification,
    ServiceSchedule,
    Vehicle,
    VerificationCase,
    VerificationCommand,
    VerificationKind,
    VerificationState,
    VerificationTransition,
)

MAX_DOCUMENTS_PER_CASE = 10
AVAILABILITY_MINUTES = 15


def require_profile(user, *, lock=False):
    profiles = ExecutorProfile.objects
    if lock:
        profiles = profiles.select_for_update()
    profile = profiles.filter(user=user).first()
    if profile is None:
        raise NotFound()
    return profile


def get_own_service(profile, service_id):
    service = ExecutorService.objects.filter(profile=profile, pk=service_id).first()
    if service is None:
        raise NotFound()
    return service


def get_owned_case(user, case_id):
    case = case_details().filter(profile__user=user, pk=case_id).first()
    if case is None:
        raise NotFound()
    return case


def case_details():
    return VerificationCase.objects.select_related("service__vehicle").prefetch_related("documents")


def review_permission(case, *, documents=False):
    if case.kind == VerificationKind.IDENTITY:
        return (
            Action.EXECUTOR_IDENTITY_DOCUMENTS_READ
            if documents
            else Action.EXECUTOR_IDENTITY_REVIEW
        )
    return Action.EXECUTOR_SERVICE_DOCUMENTS_READ if documents else Action.EXECUTOR_SERVICE_REVIEW


def staff_verification_cases(actor):
    eligible = VerificationCase.objects.exclude(
        Q(profile__user=actor) | Q(state=VerificationState.DRAFT)
    )
    identities = scoped_queryset(
        eligible.filter(kind=VerificationKind.IDENTITY),
        actor,
        Action.EXECUTOR_IDENTITY_REVIEW,
        region_field="region_id",
    )
    categories = scoped_queryset(
        eligible.filter(kind=VerificationKind.CATEGORY),
        actor,
        Action.EXECUTOR_SERVICE_REVIEW,
        region_field="region_id",
        category_field="category_id",
    )
    return eligible.filter(Q(pk__in=identities.values("pk")) | Q(pk__in=categories.values("pk")))


def with_submission_time(cases):
    latest = VerificationTransition.objects.filter(case_id=OuterRef("pk"), command="submit")
    return cases.annotate(
        submitted_at=Subquery(latest.order_by("-version").values("occurred_at")[:1])
    )


def reviewer_is_eligible(case):
    return (
        case.reviewer_id is not None
        and case.reviewer_id != case.profile.user_id
        and has_permission(
            case.reviewer,
            review_permission(case),
            region_id=case.region_id,
            category_id=case.category_id,
        )
        and not is_restricted(case.reviewer, "admin.session")
    )


def may_recover_verification(case, actor):
    return (
        case.state == VerificationState.UNDER_REVIEW
        and case.reviewer_id != actor.pk
        and not reviewer_is_eligible(case)
    )


def has_verified_identity(user):
    now = timezone.now()
    return (
        ExecutorProfile.objects.filter(
            user=user,
            identity_approved_case__state=VerificationState.APPROVED,
            identity_approved_case__kind=VerificationKind.IDENTITY,
            identity_approved_case__profile_id=F("pk"),
        )
        .filter(
            Q(identity_approved_case__identity_valid_until__isnull=True)
            | Q(identity_approved_case__identity_valid_until__gt=now)
        )
        .exists()
    )


def _qualified_services(queryset, now):
    valid_proof = Qualification.objects.filter(
        case_id=OuterRef(OuterRef("approved_case_id")), requirement_id=OuterRef("pk")
    ).filter(Q(valid_until__isnull=True) | Q(valid_until__gt=now))
    missing_required_proof = CategoryRequirement.objects.filter(
        category_id=OuterRef("category_id"), is_required=True, is_active=True
    ).filter(~Exists(valid_proof))
    return (
        queryset.filter(
            approved_case__state=VerificationState.APPROVED,
            approved_case__kind=VerificationKind.CATEGORY,
            approved_case__service_id=F("pk"),
        )
        .filter(~Exists(missing_required_proof))
        .filter(
            ~Q(category__workflow=Workflow.TAXI)
            | Q(
                vehicle__profile_id=F("profile_id"),
                vehicle__passenger_capacity__isnull=False,
                vehicle__luggage_capacity__isnull=False,
            )
        )
    )


def has_current_qualification(service_id):
    return _qualified_services(
        ExecutorService.objects.filter(pk=service_id), timezone.now()
    ).exists()


def _eligible_services(queryset, *, now):
    eligible = visible_in_service_city(queryset).filter(
        Q(service_area__isnull=True) | Q(service_area__is_active=True),
        Q(profile__identity_approved_case__identity_valid_until__isnull=True)
        | Q(profile__identity_approved_case__identity_valid_until__gt=now),
        profile__user__status="ACTIVE",
        profile__identity_approved_case__state=VerificationState.APPROVED,
        profile__identity_approved_case__kind=VerificationKind.IDENTITY,
        profile__identity_approved_case__profile_id=F("profile_id"),
        category__current_config__pricing_models__contains=Func(
            F("pricing_model"), function="JSONB_BUILD_ARRAY", output_field=JSONField()
        ),
    )
    return _qualified_services(eligible, now).filter(
        ~restricted_user_exists(
            "executor.service.activate",
            user_id=OuterRef("profile__user_id"),
            region_id=OuterRef("city__region_id"),
            category_id=OuterRef("category_id"),
        ),
        ~restricted_user_exists(
            "executor.orders.accept",
            user_id=OuterRef("profile__user_id"),
            region_id=OuterRef("city__region_id"),
            category_id=OuterRef("category_id"),
        ),
    )


def has_active_service(user, *, region_id=None, category_id=None):
    services = ExecutorService.objects.filter(profile__user=user, is_active=True)
    if region_id:
        services = services.filter(city__region_id=region_id)
    if category_id:
        services = services.filter(category_id=category_id)
    return _eligible_services(services, now=timezone.now()).exists()


def public_profiles(filters):
    from hyzmat.orders.models import OrderAssignment
    from hyzmat.reputation.reviews import annotate_service_ratings
    from hyzmat.taxi_tracking.services import fresh_taxi_position_exists

    now = timezone.now()
    available_now = AvailabilitySession.objects.filter(
        service_id=OuterRef("pk"), stopped_at__isnull=True, expires_at__gt=now
    )
    busy = OrderAssignment.objects.filter(
        executor_id=OuterRef("profile__user_id"), is_executing=True
    )
    taxi_available = fresh_taxi_position_exists(now) & ~Exists(busy)
    entitled = standard_access_filter("profile__user_id", now=now)
    services = _eligible_services(ExecutorService.objects.filter(is_active=True), now=now).annotate(
        available=entitled
        & Exists(available_now)
        & (~Q(category__workflow=Workflow.TAXI) | taxi_available)
    )
    for key, field in (
        ("category_id", "category_id"),
        ("region_id", "city__region_id"),
        ("city_id", "city_id"),
        ("service_area_id", "service_area_id"),
        ("pricing_model", "pricing_model"),
        ("available", "available"),
    ):
        if key in filters:
            services = services.filter(**{field: filters[key]})
    services = annotate_service_ratings(services)
    if "min_rating" in filters:
        services = services.filter(rating__gte=filters["min_rating"])
    if "min_reviews" in filters:
        services = services.filter(review_count__gte=filters["min_reviews"])
    services = services.select_related("city").order_by("category_id", "city_id", "id")
    return ExecutorProfile.objects.filter(
        Exists(services.filter(profile_id=OuterRef("pk")))
    ).prefetch_related(Prefetch("services", queryset=services, to_attr="public_services"))


def _check_restriction(user, action, *, region_id, category_id=None):
    if not user.is_active or is_restricted(
        user, action, region_id=region_id, category_id=category_id
    ):
        raise DomainError("FORBIDDEN_SCOPE", "Действие ограничено.", status_code=403)


@transaction.atomic
def put_profile(user, *, display_name, biography, home_city_id):
    # Serialize first creation and edits on the person, including a missing profile row.
    type(user).objects.select_for_update(no_key=True).get(pk=user.pk)
    if not City.objects.filter(pk=home_city_id).exists():
        raise DomainError("BAD_REQUEST", "Город отсутствует.")
    profile, _ = ExecutorProfile.objects.update_or_create(
        user=user,
        defaults={
            "display_name": display_name,
            "biography": biography,
            "home_city_id": home_city_id,
        },
    )
    return profile


@transaction.atomic
def set_vehicle_capacity(user, vehicle_id, *, passenger_capacity, luggage_capacity):
    profile = require_profile(user)
    vehicle = Vehicle.objects.select_for_update().filter(pk=vehicle_id, profile=profile).first()
    if vehicle is None:
        raise NotFound()
    if vehicle.passenger_capacity is None:
        vehicle.passenger_capacity = passenger_capacity
        vehicle.luggage_capacity = luggage_capacity
        vehicle.save(update_fields=["passenger_capacity", "luggage_capacity"])
    elif (vehicle.passenger_capacity, vehicle.luggage_capacity) != (
        passenger_capacity,
        luggage_capacity,
    ):
        raise DomainError(
            "INVALID_TRANSITION",
            "Вместимость уже указана. Изменение требует нового допуска автомобиля.",
            status_code=409,
        )
    return vehicle


@transaction.atomic
def create_service(user, *, category_id, city_id, service_area_id, vehicle_id, pricing_model):
    profile = require_profile(user, lock=True)
    city = City.objects.filter(pk=city_id).first()
    category = Category.objects.select_related("current_config").filter(pk=category_id).first()
    if not city or not category:
        raise DomainError("BAD_REQUEST", "Город или категория отсутствует.")
    _check_restriction(
        user, "executor.service.apply", region_id=city.region_id, category_id=category.id
    )
    if service_area_id and not ServiceArea.objects.filter(pk=service_area_id, city=city).exists():
        raise DomainError("BAD_REQUEST", "Зона не принадлежит выбранному городу.")
    vehicle = Vehicle.objects.filter(pk=vehicle_id, profile=profile).first() if vehicle_id else None
    if vehicle_id and vehicle is None:
        raise DomainError("BAD_REQUEST", "Транспорт отсутствует в профиле.")
    if category.workflow == Workflow.TAXI and (
        vehicle is None or vehicle.passenger_capacity is None
    ):
        raise DomainError("BAD_REQUEST", "Для такси укажите автомобиль с вместимостью.")
    if category.current_config and pricing_model not in category.current_config.pricing_models:
        raise DomainError("BAD_REQUEST", "Эта модель цены не поддерживается в категории.")
    service, created = ExecutorService.objects.get_or_create(
        profile=profile,
        category=category,
        city=city,
        service_area_id=service_area_id,
        defaults={"pricing_model": pricing_model, "vehicle_id": vehicle_id},
    )
    if not created and (service.pricing_model != pricing_model or service.vehicle_id != vehicle_id):
        raise DomainError(
            "IDEMPOTENCY_CONFLICT", "Допуск с этой областью уже существует.", status_code=409
        )
    return service


def _assert_service_access(user, service):
    region_id = service.city.region_id
    _check_restriction(
        user, "executor.service.activate", region_id=region_id, category_id=service.category_id
    )
    _check_restriction(
        user, "executor.orders.accept", region_id=region_id, category_id=service.category_id
    )
    if not category_available(service.category_id, city_id=service.city_id) or (
        service.service_area_id and not service.service_area.is_active
    ):
        raise DomainError(
            "REGION_NOT_LAUNCHED", "Категория в этой территории пока закрыта.", status_code=409
        )
    if not has_verified_identity(user):
        raise DomainError(
            "VERIFICATION_REQUIRED", "Нужно действующее подтверждение личности.", status_code=403
        )
    config = service.category.current_config
    if config is None or service.pricing_model not in config.pricing_models:
        raise DomainError(
            "CATEGORY_NOT_APPROVED",
            "Модель цены услуги больше не поддерживается.",
            status_code=403,
        )
    if not _qualified_services(
        ExecutorService.objects.filter(pk=service.pk), timezone.now()
    ).exists():
        raise DomainError(
            "CATEGORY_NOT_APPROVED", "Нужно действующее одобрение услуги.", status_code=403
        )


@transaction.atomic
def set_service_active(user, service_id, is_active):
    profile = require_profile(user, lock=True)
    service = get_own_service(profile, service_id)
    if is_active:
        _assert_service_access(user, service)
        if profile.first_service_activated_at is None:
            trial = start_trial(user.pk, timezone.now())
            profile.first_service_activated_at = trial.starts_at
            profile.save(update_fields=["first_service_activated_at"])
    else:
        service.sessions.filter(stopped_at__isnull=True).update(stopped_at=timezone.now())
    if service.is_active != is_active:
        service.is_active = is_active
        service.save(update_fields=["is_active"])
    return service


def availability_for(profile):
    now = timezone.now()
    eligible = _eligible_services(profile.services.filter(is_active=True), now=now).filter(
        standard_access_filter("profile__user_id", now=now)
    )
    return AvailabilitySession.objects.filter(
        service_id__in=eligible.values("id"), stopped_at__isnull=True, expires_at__gt=now
    )


@transaction.atomic
def set_availability(user, service_id, available):
    profile = require_profile(user, lock=True)
    service = get_own_service(profile, service_id)
    now = timezone.now()
    open_sessions = service.sessions.filter(stopped_at__isnull=True)
    if not available:
        open_sessions.update(stopped_at=now)
        return None

    if not service.is_active:
        raise DomainError("CATEGORY_NOT_APPROVED", "Сначала активируйте услугу.", status_code=403)
    _assert_service_access(user, service)
    require_standard(user, now=now)
    active = open_sessions.filter(expires_at__gt=now).first()
    if active is not None:
        return active
    open_sessions.update(stopped_at=now)
    return AvailabilitySession.objects.create(
        service=service, starts_at=now, expires_at=now + timedelta(minutes=AVAILABILITY_MINUTES)
    )


@transaction.atomic
def replace_schedule(user, service_id, windows):
    profile = require_profile(user, lock=True)
    service = get_own_service(profile, service_id)
    windows = sorted(windows, key=lambda window: (window["weekday"], window["starts_at"]))
    for previous, current in pairwise(windows):
        if previous["weekday"] == current["weekday"] and previous["ends_at"] > current["starts_at"]:
            raise DomainError(
                "CALENDAR_CONFLICT", "Интервалы расписания пересекаются.", status_code=409
            )
    service.schedule.all().delete()
    return ServiceSchedule.objects.bulk_create(
        [ServiceSchedule(service=service, **window) for window in windows]
    )


def _record_transition(case, user, *, command):
    VerificationTransition.objects.create(
        case=case,
        version=case.version,
        actor=user,
        state=case.state,
        reason=case.reason,
        command=command,
    )


@transaction.atomic
def create_verification(user, service_id):
    profile = require_profile(user, lock=True)
    service = get_own_service(profile, service_id) if service_id else None
    region_id = service.city.region_id if service else profile.home_city.region_id
    category_id = service.category_id if service else None
    _check_restriction(user, "executor.verify.submit", region_id=region_id, category_id=category_id)
    existing = profile.verification_cases.filter(
        service=service,
        state__in=(
            VerificationState.DRAFT,
            VerificationState.SUBMITTED,
            VerificationState.UNDER_REVIEW,
            VerificationState.NEEDS_INFORMATION,
        ),
    ).first()
    if existing is not None:
        return existing
    case = VerificationCase.objects.create(
        profile=profile,
        service=service,
        region_id=region_id,
        category_id=category_id,
        kind=VerificationKind.CATEGORY if service else VerificationKind.IDENTITY,
    )
    _record_transition(case, user, command="create")
    return case


def check_upload(case, requirement_id):
    if case.state not in {VerificationState.DRAFT, VerificationState.NEEDS_INFORMATION}:
        raise DomainError("INVALID_TRANSITION", "Заявка закрыта для загрузки.", status_code=409)
    if case.kind == VerificationKind.IDENTITY:
        if requirement_id:
            raise DomainError("BAD_REQUEST", "Для проверки личности требование не указывается.")
    elif (
        not requirement_id
        or not CategoryRequirement.objects.filter(
            pk=requirement_id, category_id=case.category_id, is_active=True
        ).exists()
    ):
        raise DomainError("BAD_REQUEST", "Требование не относится к категории заявки.")


def _required_requirements(case):
    return CategoryRequirement.objects.filter(
        category_id=case.category_id, is_active=True, is_required=True
    )


def _check_submittable(case):
    if case.kind == VerificationKind.IDENTITY:
        evidence_ready = case.documents.filter(requirement__isnull=True).exists()
    else:
        evidence_ready = (
            not _required_requirements(case)
            .filter(~Exists(case.documents.filter(requirement_id=OuterRef("pk"))))
            .exists()
        )
        if _required_requirements(case).filter(kind="VEHICLE").exists():
            evidence_ready = evidence_ready and bool(case.service.vehicle_id)
        if case.category.workflow == Workflow.TAXI:
            evidence_ready = (
                evidence_ready
                and required_vehicle_requirements(case.category_id).exists()
                and Vehicle.objects.filter(
                    pk=case.service.vehicle_id,
                    profile_id=case.profile_id,
                    passenger_capacity__isnull=False,
                ).exists()
            )
    if not evidence_ready:
        raise DomainError(
            "VERIFICATION_REQUIRED", "Приложите обязательные материалы.", status_code=403
        )


def _accept_proofs(case, proofs):
    now = timezone.now()
    document_ids = [proof["document_id"] for proof in proofs]
    documents = case.documents.in_bulk(document_ids)
    if len(documents) != len(document_ids):
        raise DomainError("BAD_REQUEST", "Выберите разные документы из текущей заявки.")
    if any(proof["valid_until"] and proof["valid_until"] <= now for proof in proofs):
        raise DomainError("BAD_REQUEST", "Срок подтверждения должен быть в будущем.")
    if case.kind == VerificationKind.IDENTITY:
        if len(proofs) != 1 or documents[document_ids[0]].requirement_id is not None:
            raise DomainError(
                "VERIFICATION_REQUIRED", "Выберите подтверждение личности.", status_code=403
            )
        case.identity_valid_until = proofs[0]["valid_until"]
        case.profile.identity_approved_case = case
        case.profile.save(update_fields=["identity_approved_case"])
        return

    _check_submittable(case)
    active_requirements = set(
        CategoryRequirement.objects.filter(
            category_id=case.category_id, is_active=True
        ).values_list("pk", flat=True)
    )
    qualifications = {}
    for proof in proofs:
        document = documents[proof["document_id"]]
        if (
            document.requirement_id not in active_requirements
            or document.requirement_id in qualifications
        ):
            raise DomainError(
                "BAD_REQUEST", "Выберите одно подтверждение на действующее требование."
            )
        qualifications[document.requirement_id] = Qualification(
            case=case,
            requirement_id=document.requirement_id,
            proof=document,
            valid_until=proof["valid_until"],
        )
    if _required_requirements(case).exclude(pk__in=qualifications).exists():
        raise DomainError(
            "VERIFICATION_REQUIRED",
            "Укажите подтверждение каждого обязательного требования.",
            status_code=403,
        )
    Qualification.objects.bulk_create(qualifications.values())
    case.service.approved_case = case
    case.service.save(update_fields=["approved_case"])


def _apply_transition(case, user, command, payload):
    if command == "submit" and case.state in {
        VerificationState.DRAFT,
        VerificationState.NEEDS_INFORMATION,
    }:
        _check_restriction(
            user, "executor.verify.submit", region_id=case.region_id, category_id=case.category_id
        )
        _check_submittable(case)
        case.state = VerificationState.SUBMITTED
        case.reviewer = None
    elif command == "start" and case.state == VerificationState.SUBMITTED:
        case.state = VerificationState.UNDER_REVIEW
        case.reviewer = user
    elif command == "reassign" and may_recover_verification(case, user):
        case.reviewer = user
    elif (
        command == "decide"
        and case.state == VerificationState.UNDER_REVIEW
        and case.reviewer_id == user.pk
    ):
        if payload["decision"] == VerificationState.APPROVED:
            _accept_proofs(case, payload["proofs"])
        case.state = payload["decision"]
    else:
        raise DomainError(
            "INVALID_TRANSITION",
            "Действие недоступно для текущего состояния заявки.",
            status_code=409,
        )
    case.reason = payload.get("reason", "")
    case.version += 1
    case.save()
    _record_transition(case, user, command=command)


@transaction.atomic
def run_case_command(case, user, command, payload, *, key, expected_version, authorize, audit=None):
    if audit is not None:
        # Grant writers take the target user's row lock before changing grants.
        get_user_model().objects.select_for_update().get(pk=user.pk)
    # Shared order for upload, commands and activation. Lock only the profile,
    # then its case so eligibility and review changes cannot overwrite each other.
    ExecutorProfile.objects.select_for_update().get(pk=case.profile_id)
    case = VerificationCase.objects.select_for_update().get(pk=case.pk)
    authorize(case)
    fingerprint = hashlib.sha256(
        json.dumps([command, expected_version, payload], sort_keys=True, default=str).encode()
    ).hexdigest()
    previous = VerificationCommand.objects.filter(case=case, actor=user, key=key).first()
    if previous:
        if previous.fingerprint != fingerprint:
            raise DomainError(
                "IDEMPOTENCY_CONFLICT", "Ключ уже использован для другого запроса.", status_code=409
            )
        return previous.result
    if case.version != expected_version:
        raise DomainError("STALE_VERSION", "Версия заявки изменилась.", status_code=412)

    _apply_transition(case, user, command, payload)
    if audit:
        audit(case)
    result = {"id": str(case.pk), "state": case.state, "version": case.version}
    VerificationCommand.objects.create(
        case=case, actor=user, key=key, command=command, fingerprint=fingerprint, result=result
    )
    return result
