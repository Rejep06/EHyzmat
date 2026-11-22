from time import time

from django.core.cache import cache
from django.db.models import Count, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from redis.exceptions import RedisError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.accounts.rate_limits import ip_fingerprint
from hyzmat.core.errors import DomainError
from hyzmat.core.views import ErrorEnvelopeSerializer
from hyzmat.geo.http import (
    IDEMPOTENCY_KEY,
    IF_MATCH,
    PAGE_PARAMS,
    collection_response,
    command_key,
    versioned_response,
)

from . import vacancies
from .application_models import JobApplication
from .http import JobCommandReceiptSerializer, JobInputSerializer, job_receipt, job_version
from .vacancy_models import VacancyView
from .vacancy_serializers import (
    EmployerProfileInputSerializer,
    EmployerProfileSerializer,
    OwnedVacancyFiltersSerializer,
    OwnedVacancyPageSerializer,
    OwnedVacancySerializer,
    PublicVacancyPageSerializer,
    PublicVacancySerializer,
    VacancyFiltersSerializer,
    VacancyInputSerializer,
    VacancyRevisionPageSerializer,
    VacancyRevisionSerializer,
)

ETAG = OpenApiParameter("ETag", str, OpenApiParameter.HEADER, response=[200, 201], required=True)
READ_ERRORS = dict.fromkeys((400, 401, 403, 404), ErrorEnvelopeSerializer)
WRITE_ERRORS = {**READ_ERRORS, **dict.fromkeys((409, 412, 428, 429), ErrorEnvelopeSerializer)}
PUBLIC_READ_ERRORS = {**READ_ERRORS, **dict.fromkeys((429, 503), ErrorEnvelopeSerializer)}
VACANCY_READ_LIMIT = 60


def _limit_public_read(request):
    if request.user and request.user.is_authenticated:
        identity = f"account:{request.user.pk}"
    else:
        identity = f"ip:{ip_fingerprint(request.META.get('REMOTE_ADDR') or 'unavailable')}"
    key = f"job-vacancy-read:{identity}:{int(time()) // 60}"
    try:
        count = 1 if cache.add(key, 1, timeout=120) else cache.incr(key)
    except (OSError, RedisError, ValueError) as exc:
        raise DomainError(
            "SERVICE_UNAVAILABLE",
            "Поиск вакансий временно недоступен.",
            status_code=503,
            retryable=True,
        ) from exc
    if count > VACANCY_READ_LIMIT:
        raise DomainError(
            "RATE_LIMITED", "Слишком много запросов.", status_code=429, retryable=True
        )


def _validated(serializer_class, data, **options):
    serializer = serializer_class(data=data, **options)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def _filtered_vacancies(request, queryset, serializer=VacancyFiltersSerializer):
    filters = dict(_validated(serializer, request.query_params))
    query = filters.pop("query", None)
    skill = filters.pop("skill", None)
    queryset = queryset.filter(**filters)
    if query:
        queryset = queryset.filter(Q(title__icontains=query) | Q(responsibilities__icontains=query))
    if skill:
        queryset = queryset.filter(
            Q(required_skills__contains=[skill]) | Q(preferred_skills__contains=[skill])
        )
    return queryset


def _with_stats(queryset):
    stats = {}
    for name, model in (("view_count", VacancyView), ("application_count", JobApplication)):
        rows = (
            model.objects.filter(vacancy_id=OuterRef("pk"))
            .values("vacancy_id")
            .annotate(count=Count("pk"))
        )
        stats[name] = Coalesce(Subquery(rows.values("count")), 0)
    return queryset.annotate(**stats)


class EmployerProfileCreateView(APIView):
    @extend_schema(
        operation_id="createJobEmployer",
        tags=["jobs employers"],
        parameters=[IDEMPOTENCY_KEY, ETAG],
        request=EmployerProfileInputSerializer,
        responses={201: JobCommandReceiptSerializer, **WRITE_ERRORS},
    )
    def post(self, request):
        result = vacancies.create_employer(
            actor=request.user,
            key=command_key(request),
            fields=_validated(EmployerProfileInputSerializer, request.data),
        )
        return job_receipt(result, status=201)


class EmployerProfileMeView(APIView):
    @extend_schema(
        operation_id="getMyJobEmployer",
        tags=["jobs employers"],
        parameters=[ETAG],
        responses={200: EmployerProfileSerializer, **READ_ERRORS},
    )
    def get(self, request):
        employer = vacancies.get_employer(request.user)
        return versioned_response(EmployerProfileSerializer(employer).data, employer.version)

    @extend_schema(
        operation_id="updateMyJobEmployer",
        tags=["jobs employers"],
        parameters=[IF_MATCH, IDEMPOTENCY_KEY, ETAG],
        request=EmployerProfileInputSerializer,
        responses={200: JobCommandReceiptSerializer, **WRITE_ERRORS},
        description="Profile changes require separate employer verification.",
    )
    def patch(self, request):
        return job_receipt(
            vacancies.update_employer(
                actor=request.user,
                key=command_key(request),
                expected_version=job_version(request),
                fields=_validated(EmployerProfileInputSerializer, request.data, partial=True),
            )
        )


class EmployerProfileSubmitView(APIView):
    @extend_schema(
        operation_id="submitMyJobEmployer",
        tags=["jobs employers"],
        parameters=[IF_MATCH, IDEMPOTENCY_KEY, ETAG],
        request=None,
        responses={200: JobCommandReceiptSerializer, **WRITE_ERRORS},
    )
    def post(self, request):
        _validated(JobInputSerializer, request.data)
        return job_receipt(
            vacancies.submit_employer(
                actor=request.user,
                key=command_key(request),
                expected_version=job_version(request),
            )
        )


class VacancyCollectionView(APIView):
    def get_permissions(self):
        if self.request.method in ("GET", "HEAD"):
            return [AllowAny()]
        return super().get_permissions()

    @extend_schema(
        operation_id="listPublicJobVacancies",
        tags=["jobs vacancies"],
        parameters=[*PAGE_PARAMS, VacancyFiltersSerializer],
        responses={200: PublicVacancyPageSerializer, **PUBLIC_READ_ERRORS},
    )
    def get(self, request):
        _limit_public_read(request)
        queryset = _filtered_vacancies(request, vacancies.viewed_vacancies(request.user))
        return collection_response(request, queryset, PublicVacancySerializer)

    @extend_schema(
        operation_id="createJobVacancy",
        tags=["jobs vacancies"],
        parameters=[IDEMPOTENCY_KEY, ETAG],
        request=VacancyInputSerializer,
        responses={201: JobCommandReceiptSerializer, **WRITE_ERRORS},
        description="Create a draft in the employer's launched region.",
    )
    def post(self, request):
        result = vacancies.create_vacancy(
            actor=request.user,
            key=command_key(request),
            fields=_validated(VacancyInputSerializer, request.data),
        )
        return job_receipt(result, status=201)


class PublicVacancyDetailView(APIView):
    permission_classes = (AllowAny,)

    @extend_schema(
        operation_id="getPublicJobVacancy",
        tags=["jobs vacancies"],
        responses={200: PublicVacancySerializer, **PUBLIC_READ_ERRORS},
        description="Read a vacancy. Authenticated non-owner views count once per UTC day.",
    )
    def get(self, request, vacancy_id):
        _limit_public_read(request)
        vacancy = get_object_or_404(vacancies.viewed_vacancies(request.user), pk=vacancy_id)
        if request.method == "GET":
            vacancies.record_view(vacancy, request.user)
        return Response(PublicVacancySerializer(vacancy).data)


class OwnedVacancyCollectionView(APIView):
    @extend_schema(
        operation_id="listMyJobVacancies",
        tags=["jobs vacancies"],
        parameters=[*PAGE_PARAMS, OwnedVacancyFiltersSerializer],
        responses={200: OwnedVacancyPageSerializer, **READ_ERRORS},
    )
    def get(self, request):
        queryset = _filtered_vacancies(
            request, vacancies.owner_vacancies(request.user), OwnedVacancyFiltersSerializer
        )
        return collection_response(request, _with_stats(queryset), OwnedVacancySerializer)


class OwnedVacancyDetailView(APIView):
    @extend_schema(
        operation_id="getMyJobVacancy",
        tags=["jobs vacancies"],
        parameters=[ETAG],
        responses={200: OwnedVacancySerializer, **READ_ERRORS},
    )
    def get(self, request, vacancy_id):
        vacancy = get_object_or_404(
            _with_stats(vacancies.owner_vacancies(request.user)), pk=vacancy_id
        )
        return versioned_response(OwnedVacancySerializer(vacancy).data, vacancy.version)

    @extend_schema(
        operation_id="updateMyJobVacancy",
        tags=["jobs vacancies"],
        parameters=[IF_MATCH, IDEMPOTENCY_KEY, ETAG],
        request=VacancyInputSerializer,
        responses={200: JobCommandReceiptSerializer, **WRITE_ERRORS},
        description="Amend terms and save a draft revision for renewed review.",
    )
    def patch(self, request, vacancy_id):
        return job_receipt(
            vacancies.update_vacancy(
                actor=request.user,
                vacancy_id=vacancy_id,
                key=command_key(request),
                expected_version=job_version(request),
                fields=_validated(VacancyInputSerializer, request.data, partial=True),
            )
        )


class OwnedVacancyRevisionsView(APIView):
    @extend_schema(
        operation_id="listMyJobVacancyRevisions",
        tags=["jobs vacancies"],
        parameters=PAGE_PARAMS,
        responses={200: VacancyRevisionPageSerializer, **READ_ERRORS},
    )
    def get(self, request, vacancy_id):
        vacancy = vacancies.get_owner_vacancy(request.user, vacancy_id)
        return collection_response(request, vacancy.revisions.all(), VacancyRevisionSerializer)


class VacancyTransitionView(APIView):
    action = ""

    def post(self, request, vacancy_id):
        _validated(JobInputSerializer, request.data)
        return job_receipt(
            vacancies.vacancy_transition(
                actor=request.user,
                vacancy_id=vacancy_id,
                key=command_key(request),
                expected_version=job_version(request),
                action=self.action,
            )
        )


def _transition_schema(operation_id, description):
    return extend_schema_view(
        post=extend_schema(
            operation_id=operation_id,
            description=description,
            tags=["jobs vacancies"],
            parameters=[IF_MATCH, IDEMPOTENCY_KEY, ETAG],
            request=None,
            responses={200: JobCommandReceiptSerializer, **WRITE_ERRORS},
        )
    )


@_transition_schema("submitJobVacancy", "Submit the current revision for human review.")
class VacancySubmitView(VacancyTransitionView):
    action = "submit"


@_transition_schema("pauseJobVacancy", "Pause publication and retain applications.")
class VacancyPauseView(VacancyTransitionView):
    action = "pause"


@_transition_schema("resumeJobVacancy", "Resume a reviewed revision before its expiry.")
class VacancyResumeView(VacancyTransitionView):
    action = "resume"


@_transition_schema("closeJobVacancy", "Close the vacancy and retain participants' history.")
class VacancyCloseView(VacancyTransitionView):
    action = "close"
