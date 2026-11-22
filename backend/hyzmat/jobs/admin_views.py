import csv
from time import time

from django.core.cache import cache
from django.db import transaction
from django.db.models import OuterRef, Subquery
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from redis.exceptions import RedisError
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.access_control.access_reason import AccessPurposeSerializer, get_access_reason
from hyzmat.access_control.admin_scope import (
    ADMIN_PAGE_PARAMETERS,
    paginate_admin,
    require_scoped_action,
)
from hyzmat.access_control.authentication import AdminSessionAuthentication, require_recent_mfa
from hyzmat.access_control.authorization import require_permission
from hyzmat.access_control.models import Action
from hyzmat.audit.services import record_admin_action, record_sensitive_access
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

from . import admin_serializers as dto
from . import moderation
from .http import JobCommandReceiptSerializer, job_receipt, job_version
from .moderation_models import ApplicationExportStatus, JobModerationDecision, VacancyModerationCase
from .resume_views import RESUME_FILE_RESPONSES, ResumeFileDownloadView, resume_file_response
from .vacancy_models import EmployerProfile, Vacancy, VacancyRevision

ADMIN_TAGS = ["admin-jobs"]
JOB_TAGS = ["jobs-moderation"]
READ_ERRORS = {status: ErrorEnvelopeSerializer for status in (400, 401, 403, 404)}
WRITE_ERRORS = {**READ_ERRORS, **dict.fromkeys((409, 412, 428, 429), ErrorEnvelopeSerializer)}
ETAG = OpenApiParameter(
    "ETag", str, OpenApiParameter.HEADER, response=[200, 201, 202], required=True
)
ACCESS_REASON = OpenApiParameter(
    "X-Access-Reason",
    str,
    OpenApiParameter.HEADER,
    required=True,
    description="Operational reason for viewing scoped application metadata, max 500 characters.",
)


def _validated(serializer_class, data):
    serializer = serializer_class(data=data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def _filters(request, filter_class, action, *, region_field="region_id"):
    criteria = dict(_validated(filter_class, request.query_params))
    region_id = criteria.pop("region_id", None)
    if region_id is not None:
        require_permission(request.user, action, region_id=region_id)
        criteria[region_field] = region_id
    return criteria, region_id


def _vacancy_history(vacancy):
    return JobModerationDecision.objects.filter(
        vacancy_case__vacancy_revision__vacancy=vacancy
    ).select_related("vacancy_case__vacancy_revision")


class JobsAdminView(APIView):
    authentication_classes = (AdminSessionAuthentication,)


class JobsEmployerQueue(JobsAdminView):
    @extend_schema(
        operation_id="listAdminJobEmployers",
        tags=ADMIN_TAGS,
        parameters=[*PAGE_PARAMS, dto.EmployerReviewFilter],
        responses={200: dto.JobEmployerReviewPage, **READ_ERRORS},
    )
    def get(self, request):
        filters, _ = _filters(request, dto.EmployerReviewFilter, moderation.MODERATE)
        queryset = moderation.admin_employers(request.user).filter(**filters)
        return collection_response(request, queryset, dto.JobEmployerReviewCard)


class JobsEmployerDetail(JobsAdminView):
    @extend_schema(
        operation_id="getAdminJobEmployer",
        tags=ADMIN_TAGS,
        parameters=[ETAG],
        responses={200: dto.JobEmployerReviewCard, **READ_ERRORS},
    )
    def get(self, request, object_id):
        require_scoped_action(request.user, moderation.MODERATE)
        employer = get_object_or_404(moderation.admin_employers(request.user), pk=object_id)
        return versioned_response(dto.JobEmployerReviewCard(employer).data, employer.version)


class AdminEmployerModerationHistory(JobsAdminView):
    @extend_schema(
        operation_id="listAdminJobEmployerModeration",
        tags=ADMIN_TAGS,
        parameters=ADMIN_PAGE_PARAMETERS,
        responses={200: dto.JobModerationHistoryPage, **READ_ERRORS},
    )
    def get(self, request, object_id):
        require_scoped_action(request.user, moderation.MODERATE)
        employer = get_object_or_404(moderation.admin_employers(request.user), pk=object_id)
        rows, cursor = paginate_admin(request, employer.review_decisions.all())
        body = {"results": rows, "next_cursor": cursor}
        return Response(dto.JobModerationHistoryPage(body).data)


class JobsVacancyQueue(JobsAdminView):
    @extend_schema(
        operation_id="listAdminJobVacancies",
        tags=ADMIN_TAGS,
        parameters=[*PAGE_PARAMS, dto.VacancyReviewFilter],
        responses={200: dto.JobVacancyReviewPage, **READ_ERRORS},
    )
    def get(self, request):
        filters, _ = _filters(request, dto.VacancyReviewFilter, moderation.MODERATE)
        state = VacancyModerationCase.objects.filter(
            vacancy_revision__vacancy_id=OuterRef("pk"),
            vacancy_revision__revision=OuterRef("revision"),
        ).values("state")[:1]
        queryset = (
            moderation.admin_vacancies(request.user)
            .annotate(review_state=Subquery(state))
            .filter(**filters)
        )
        return collection_response(request, queryset, dto.JobVacancyReviewCard)


def _review_vacancy(request, object_id):
    require_scoped_action(request.user, moderation.MODERATE)
    return get_object_or_404(
        moderation.admin_vacancies(request.user).select_related("employer"), pk=object_id
    )


class JobsVacancyDetail(JobsAdminView):
    @extend_schema(
        operation_id="getAdminJobVacancy",
        tags=ADMIN_TAGS,
        parameters=[ETAG],
        responses={200: dto.JobVacancyReviewDetail, **READ_ERRORS},
    )
    def get(self, request, object_id):
        vacancy = _review_vacancy(request, object_id)
        current = (
            VacancyRevision.objects.select_related("moderation_case")
            .filter(vacancy=vacancy, revision=vacancy.revision)
            .first()
        )
        case = getattr(current, "moderation_case", None)
        vacancy.current_revision = current
        vacancy.review_state = case.state if case is not None else None
        vacancy.available_interventions = ()
        if moderation.vacancies_for_intervention(request.user).filter(pk=object_id).exists():
            vacancy.available_interventions = moderation.vacancy_intervention_actions(
                vacancy, case, request.user
            )
        return versioned_response(dto.JobVacancyReviewDetail(vacancy).data, vacancy.version)


class JobsVacancyRevisions(JobsAdminView):
    @extend_schema(
        operation_id="listAdminJobVacancyRevisions",
        tags=ADMIN_TAGS,
        parameters=ADMIN_PAGE_PARAMETERS,
        responses={200: dto.JobVacancyRevisionPage, **READ_ERRORS},
    )
    def get(self, request, object_id):
        vacancy = _review_vacancy(request, object_id)
        rows, cursor = paginate_admin(
            request,
            vacancy.revisions.select_related("moderation_case"),
            ordering=("-revision", "-id"),
        )
        body = {"results": rows, "next_cursor": cursor}
        return Response(dto.JobVacancyRevisionPage(body).data)


class JobsVacancyReportQueue(JobsAdminView):
    @extend_schema(
        operation_id="listAdminJobVacancyReports",
        tags=ADMIN_TAGS,
        parameters=[*PAGE_PARAMS, dto.VacancyReportFilter],
        responses={200: dto.JobVacancyReportPage, **READ_ERRORS},
    )
    def get(self, request):
        filters, _ = _filters(
            request,
            dto.VacancyReportFilter,
            moderation.MODERATE,
            region_field="vacancy_revision__vacancy__region_id",
        )
        queryset = moderation.admin_reports(request.user).filter(**filters)
        return collection_response(request, queryset, dto.JobVacancyReportCard)


class JobsVacancyReportDetail(JobsAdminView):
    @extend_schema(
        operation_id="getAdminJobVacancyReport",
        tags=ADMIN_TAGS,
        parameters=[ETAG],
        responses={200: dto.JobVacancyReportReviewCard, **READ_ERRORS},
    )
    def get(self, request, object_id):
        report = get_object_or_404(moderation.admin_reports(request.user), pk=object_id)
        return versioned_response(dto.JobVacancyReportReviewCard(report).data, report.version)


class JobsDecisionView(JobsAdminView):
    input_serializer = None
    decision_service = None

    def post(self, request, object_id):
        require_recent_mfa(request)
        payload = _validated(self.input_serializer, request.data)
        result = self.decision_service(
            request,
            object_id,
            key=command_key(request),
            expected_version=job_version(request),
            **payload,
        )
        return job_receipt(result)


@extend_schema_view(
    post=extend_schema(
        operation_id="decideAdminJobEmployer",
        tags=ADMIN_TAGS,
        parameters=[IF_MATCH, IDEMPOTENCY_KEY, ETAG],
        request=dto.EmployerReviewInput,
        responses={200: JobCommandReceiptSerializer, **WRITE_ERRORS},
    )
)
class JobsEmployerDecision(JobsDecisionView):
    input_serializer = dto.EmployerReviewInput
    decision_service = staticmethod(moderation.decide_employer)


@extend_schema_view(
    post=extend_schema(
        operation_id="decideAdminJobVacancy",
        tags=ADMIN_TAGS,
        parameters=[IF_MATCH, IDEMPOTENCY_KEY, ETAG],
        request=dto.VacancyReviewInput,
        responses={200: JobCommandReceiptSerializer, **WRITE_ERRORS},
    )
)
class JobsVacancyDecision(JobsDecisionView):
    input_serializer = dto.VacancyReviewInput
    decision_service = staticmethod(moderation.decide_vacancy)


@extend_schema_view(
    post=extend_schema(
        operation_id="interveneAdminJobVacancy",
        tags=ADMIN_TAGS,
        parameters=[IF_MATCH, IDEMPOTENCY_KEY, ETAG],
        request=dto.VacancyInterventionInput,
        responses={200: JobCommandReceiptSerializer, **WRITE_ERRORS},
    )
)
class JobsVacancyIntervention(JobsDecisionView):
    input_serializer = dto.VacancyInterventionInput
    decision_service = staticmethod(moderation.intervene_vacancy)

    def post(self, request, object_id):
        require_scoped_action(request.user, moderation.MODERATE)
        require_scoped_action(request.user, Action.JOB_VACANCIES_INTERVENE)
        return super().post(request, object_id)


@extend_schema_view(
    post=extend_schema(
        operation_id="decideAdminJobVacancyReport",
        tags=ADMIN_TAGS,
        parameters=[IF_MATCH, IDEMPOTENCY_KEY, ETAG],
        request=dto.VacancyReportDecisionInput,
        responses={200: JobCommandReceiptSerializer, **WRITE_ERRORS},
    )
)
class JobsVacancyReportDecision(JobsDecisionView):
    input_serializer = dto.VacancyReportDecisionInput
    decision_service = staticmethod(moderation.decide_report)


class JobsVacancyReportCreate(APIView):
    @extend_schema(
        operation_id="reportJobVacancy",
        tags=JOB_TAGS,
        parameters=[IDEMPOTENCY_KEY, ETAG],
        request=dto.VacancyReportInput,
        responses={201: JobCommandReceiptSerializer, **WRITE_ERRORS},
    )
    def post(self, request, object_id):
        payload = _validated(dto.VacancyReportInput, request.data)
        result = moderation.file_report(request, object_id, key=command_key(request), **payload)
        return job_receipt(result, status=201)


class MyEmployerModerationHistory(APIView):
    @extend_schema(
        operation_id="listMyJobEmployerModeration",
        tags=JOB_TAGS,
        parameters=PAGE_PARAMS,
        responses={200: dto.JobModerationHistoryPage, **READ_ERRORS},
    )
    def get(self, request):
        employer = get_object_or_404(EmployerProfile, owner=request.user)
        queryset = JobModerationDecision.objects.filter(employer=employer).select_related(
            "vacancy_case__vacancy_revision"
        )
        return collection_response(request, queryset, dto.JobModerationHistoryItem)


class MyVacancyModerationHistory(APIView):
    @extend_schema(
        operation_id="listMyJobVacancyModeration",
        tags=JOB_TAGS,
        parameters=PAGE_PARAMS,
        responses={200: dto.JobModerationHistoryPage, **READ_ERRORS},
    )
    def get(self, request, object_id):
        vacancy = get_object_or_404(Vacancy, pk=object_id, employer__owner=request.user)
        return collection_response(request, _vacancy_history(vacancy), dto.JobModerationHistoryItem)


class AdminVacancyModerationHistory(JobsAdminView):
    @extend_schema(
        operation_id="listAdminJobVacancyModeration",
        tags=ADMIN_TAGS,
        parameters=PAGE_PARAMS,
        responses={200: dto.JobModerationHistoryPage, **READ_ERRORS},
    )
    def get(self, request, object_id):
        vacancy = get_object_or_404(moderation.admin_vacancies(request.user), pk=object_id)
        return collection_response(request, _vacancy_history(vacancy), dto.JobModerationHistoryItem)


class JobsApplicationReviewQueue(JobsAdminView):
    @extend_schema(
        operation_id="listAdminJobApplications",
        tags=ADMIN_TAGS,
        parameters=[*PAGE_PARAMS, ACCESS_REASON, dto.ApplicationReviewFilter],
        responses={200: dto.JobApplicationReviewPage, **READ_ERRORS},
    )
    def get(self, request):
        require_recent_mfa(request)
        reason = request.headers.get("X-Access-Reason", "").strip()
        if not 1 <= len(reason) <= 500:
            raise DomainError("BAD_REQUEST", "Передайте основание в X-Access-Reason.")
        filters, region_id = _filters(
            request,
            dto.ApplicationReviewFilter,
            Action.JOB_APPLICATIONS_READ,
            region_field="vacancy__region_id",
        )
        queryset = moderation.admin_applications(request.user).filter(**filters)
        response = collection_response(request, queryset, dto.JobApplicationReviewCard)
        record_admin_action(request, "jobs.applications.read", "Region", region_id, reason)
        return response


class JobsApplicationScopedQuery(JobsAdminView):
    @extend_schema(
        operation_id="queryAdminJobApplications",
        tags=ADMIN_TAGS,
        parameters=[*ADMIN_PAGE_PARAMETERS, dto.ApplicationReviewFilter],
        request=AccessPurposeSerializer,
        responses={200: dto.JobApplicationReviewPage, **READ_ERRORS},
    )
    def post(self, request):
        require_scoped_action(request.user, Action.JOB_APPLICATIONS_READ)
        require_recent_mfa(request)
        reason = get_access_reason(request)
        filters, region_id = _filters(
            request,
            dto.ApplicationReviewFilter,
            Action.JOB_APPLICATIONS_READ,
            region_field="vacancy__region_id",
        )
        rows, cursor = paginate_admin(
            request, moderation.admin_applications(request.user).filter(**filters)
        )
        data = dto.JobApplicationReviewPage({"results": rows, "next_cursor": cursor}).data
        record_admin_action(request, "jobs.applications.read", "Region", region_id, reason)
        return Response(data, headers={"Cache-Control": "no-store"})


def _limit_resume_access(user):
    key = f"job-admin-resume:{user.pk}:{int(time()) // 60}"
    try:
        count = 1 if cache.add(key, 1, timeout=120) else cache.incr(key)
    except (OSError, RedisError, ValueError) as exc:
        raise DomainError(
            "PROVIDER_UNAVAILABLE",
            "Чтение резюме временно недоступно.",
            status_code=503,
            retryable=True,
        ) from exc
    if count > 20:
        raise DomainError(
            "RATE_LIMITED", "Превышен лимит чтения резюме.", status_code=429, retryable=True
        )


def _resume_read(request, object_id):
    require_scoped_action(request.user, Action.JOB_APPLICATIONS_READ)
    require_scoped_action(request.user, Action.JOB_APPLICATIONS_RESUME_READ)
    require_recent_mfa(request)
    reason = get_access_reason(request)
    _limit_resume_access(request.user)
    return moderation.admin_application_resume(request.user, object_id, locked=True), reason


def _record_resume_read(request, application, reason, *, action):
    require_recent_mfa(request)
    moderation.admin_application_resume(request.user, application.pk)
    record_sensitive_access(
        request, action, "JobApplication", application.pk, reason=reason, case_id=application.pk
    )


class JobsApplicationResumeView(JobsAdminView):
    @extend_schema(
        operation_id="readAdminJobApplicationResume",
        tags=ADMIN_TAGS,
        description="Reads the submitted CV revision for a still active scoped application.",
        request=AccessPurposeSerializer,
        responses={
            200: dto.JobApplicationResumeReview,
            **READ_ERRORS,
            **dict.fromkeys((429, 503), ErrorEnvelopeSerializer),
        },
    )
    @transaction.atomic
    def post(self, request, object_id):
        application, reason = _resume_read(request, object_id)
        file = application.resume_version.file
        application.file_available = (
            file is not None and file.candidate_id == application.candidate_id
        )
        _record_resume_read(
            request, application, reason, action=Action.JOB_APPLICATIONS_RESUME_READ
        )
        return Response(
            dto.JobApplicationResumeReview(application).data,
            headers={"Cache-Control": "no-store"},
        )


class JobsApplicationResumeFileView(ResumeFileDownloadView, JobsAdminView):
    @extend_schema(
        operation_id="downloadAdminJobApplicationResumeFile",
        tags=ADMIN_TAGS,
        request=AccessPurposeSerializer,
        responses={
            **RESUME_FILE_RESPONSES,
            400: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    @transaction.atomic
    def post(self, request, object_id):
        application, reason = _resume_read(request, object_id)
        file = application.resume_version.file
        if file is not None and file.candidate_id != application.candidate_id:
            file = None
        response = resume_file_response(file, rescan=True)
        try:
            _record_resume_read(
                request, application, reason, action="jobs.applications.resume.file.read"
            )
        except Exception:
            response.close()
            raise
        return response


class JobsApplicationExportRequest(JobsAdminView):
    @extend_schema(
        operation_id="requestAdminJobApplicationsExport",
        tags=ADMIN_TAGS,
        parameters=[IDEMPOTENCY_KEY, ETAG],
        request=dto.JobApplicationExportInput,
        responses={202: JobCommandReceiptSerializer, **WRITE_ERRORS},
    )
    def post(self, request):
        require_recent_mfa(request)
        payload = _validated(dto.JobApplicationExportInput, request.data)
        result = moderation.request_application_export(request, key=command_key(request), **payload)
        return job_receipt(result, status=202)


class JobsApplicationExportDetail(JobsAdminView):
    @extend_schema(
        operation_id="getAdminJobApplicationsExport",
        tags=ADMIN_TAGS,
        parameters=[ETAG],
        responses={200: dto.JobApplicationExportOutput, **READ_ERRORS},
    )
    def get(self, request, object_id):
        require_recent_mfa(request)
        export = moderation.get_application_export(request.user, object_id)
        return versioned_response(dto.JobApplicationExportOutput(export).data, export.version)


class JobsApplicationExportDownload(JobsAdminView):
    def perform_content_negotiation(self, request, force=False):
        return self.get_renderers()[0], "application/json"

    @extend_schema(
        operation_id="downloadAdminJobApplicationsExport",
        tags=ADMIN_TAGS,
        responses={
            (200, "text/csv"): OpenApiTypes.BINARY,
            **READ_ERRORS,
            409: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request, object_id):
        require_recent_mfa(request)
        export = moderation.get_application_export(request.user, object_id)
        if export.status != ApplicationExportStatus.READY:
            raise DomainError(
                "INVALID_TRANSITION", "Экспорт не готов к скачиванию.", status_code=409
            )
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="job-applications.csv"'
        response["Cache-Control"] = "no-store"
        response["X-Content-Type-Options"] = "nosniff"
        writer = csv.writer(response)
        writer.writerow(("application_id", *moderation.EXPORT_FIELDS[1:]))
        writer.writerows(export.rows)
        record_admin_action(
            request,
            "jobs.applications.export.download",
            "ApplicationExport",
            export.pk,
            export.reason,
        )
        return response
