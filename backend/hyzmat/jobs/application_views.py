from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.access_control.authorization import is_restricted
from hyzmat.core.views import ErrorEnvelopeSerializer
from hyzmat.geo.http import (
    IDEMPOTENCY_KEY,
    IF_MATCH,
    PAGE_PARAMS,
    collection_response,
    command_key,
    versioned_response,
)

from . import application_serializers as dto
from . import applications
from .http import JobCommandReceiptSerializer, JobInputSerializer, job_receipt, job_version
from .resume_views import RESUME_FILE_RESPONSES, ResumeFileDownloadView, resume_file_response
from .vacancy_models import Vacancy

TAGS = ["job applications"]
ETAG = OpenApiParameter("ETag", str, OpenApiParameter.HEADER, response=[200, 201], required=True)
READ_ERRORS = {
    400: ErrorEnvelopeSerializer,
    401: ErrorEnvelopeSerializer,
    403: ErrorEnvelopeSerializer,
    404: ErrorEnvelopeSerializer,
}
WRITE_ERRORS = {
    **READ_ERRORS,
    409: ErrorEnvelopeSerializer,
    412: ErrorEnvelopeSerializer,
    428: ErrorEnvelopeSerializer,
    429: ErrorEnvelopeSerializer,
}


def _page(request, queryset):
    query = dto.JobApplicationFilterSerializer(data=request.query_params)
    query.is_valid(raise_exception=True)
    return collection_response(
        request,
        applications.application_details(queryset.filter(**query.validated_data), request.user),
        dto.JobApplicationSerializer,
    )


def _validated(serializer, data):
    form = serializer(data=data)
    form.is_valid(raise_exception=True)
    return form.validated_data


def _command_context(request, application_id):
    return {
        "actor": request.user,
        "application_id": application_id,
        "idempotency_key": command_key(request),
        "expected_version": job_version(request),
    }


class VacancyApplicationsView(APIView):
    @extend_schema(
        operation_id="listVacancyJobApplications",
        tags=TAGS,
        parameters=[*PAGE_PARAMS, dto.JobApplicationFilterSerializer],
        responses={200: dto.JobApplicationPageSerializer, **READ_ERRORS},
        description="Applications for a vacancy owned by the authenticated employer.",
    )
    def get(self, request, vacancy_id):
        vacancy = Vacancy.objects.filter(pk=vacancy_id, employer__owner=request.user).first()
        if vacancy is None or is_restricted(
            request.user, "jobs.applications.read", region_id=vacancy.region_id
        ):
            raise NotFound()
        return _page(
            request, applications.visible_applications(request.user).filter(vacancy_id=vacancy_id)
        )

    @extend_schema(
        operation_id="createJobApplication",
        tags=TAGS,
        parameters=[IDEMPOTENCY_KEY, ETAG],
        request=dto.JobApplicationCreateSerializer,
        responses={201: JobCommandReceiptSerializer, **WRITE_ERRORS},
        description="Submit a frozen revision of your own CV to a currently available vacancy.",
    )
    def post(self, request, vacancy_id):
        result = applications.create(
            actor=request.user,
            vacancy_id=vacancy_id,
            idempotency_key=command_key(request),
            **_validated(dto.JobApplicationCreateSerializer, request.data),
        )
        return job_receipt(result, status=201)


class MyJobApplicationsView(APIView):
    @extend_schema(
        operation_id="listMyJobApplications",
        tags=TAGS,
        parameters=[*PAGE_PARAMS, dto.JobApplicationFilterSerializer],
        responses={200: dto.JobApplicationPageSerializer, **READ_ERRORS},
        description="Applications submitted by the authenticated candidate, including history.",
    )
    def get(self, request):
        return _page(
            request, applications.visible_applications(request.user).filter(candidate=request.user)
        )


class JobApplicationView(APIView):
    @extend_schema(
        operation_id="getJobApplication",
        tags=TAGS,
        parameters=[ETAG],
        responses={200: dto.JobApplicationSerializer, **READ_ERRORS},
        description=(
            "The candidate or employer reads an application. Withdrawal closes employer CV access."
        ),
    )
    def get(self, request, application_id):
        application = applications.get_application(request.user, application_id)
        data = dto.JobApplicationSerializer(application, context={"request": request}).data
        return versioned_response(data, application.version)


class JobApplicationHistoryView(APIView):
    @extend_schema(
        operation_id="listJobApplicationHistory",
        tags=TAGS,
        responses={200: dto.JobApplicationHistorySerializer, **READ_ERRORS},
        description="The complete status history in ascending revision order.",
    )
    def get(self, request, application_id):
        application = applications.get_application(request.user, application_id)
        return Response(
            dto.JobApplicationHistorySerializer(
                {"results": application.status_events.order_by("version")}
            ).data
        )


class JobApplicationResumeFileView(ResumeFileDownloadView):
    @extend_schema(
        operation_id="downloadJobApplicationResumeFile",
        tags=TAGS,
        responses=RESUME_FILE_RESPONSES,
        description="Download the frozen file from a currently accessible application snapshot.",
    )
    def get(self, request, application_id):
        application = applications.get_application(request.user, application_id)
        if not applications.can_read_resume_snapshot(application, request.user):
            raise NotFound()
        return resume_file_response(application.resume_version.file)


class JobApplicationWithdrawalView(APIView):
    @extend_schema(
        operation_id="withdrawJobApplication",
        tags=TAGS,
        parameters=[IDEMPOTENCY_KEY, IF_MATCH, ETAG],
        request=JobInputSerializer,
        responses={200: JobCommandReceiptSerializer, **WRITE_ERRORS},
        description="The candidate withdraws an application and revokes employer CV access.",
    )
    def post(self, request, application_id):
        _validated(JobInputSerializer, request.data)
        return job_receipt(applications.withdraw(**_command_context(request, application_id)))


class JobApplicationStatusView(APIView):
    @extend_schema(
        operation_id="changeJobApplicationStatus",
        tags=TAGS,
        parameters=[IDEMPOTENCY_KEY, IF_MATCH, ETAG],
        request=dto.JobApplicationStatusInputSerializer,
        responses={200: JobCommandReceiptSerializer, **WRITE_ERRORS},
        description="The vacancy owner records an allowed application transition.",
    )
    def post(self, request, application_id):
        result = applications.transition(
            **_command_context(request, application_id),
            **_validated(dto.JobApplicationStatusInputSerializer, request.data),
        )
        return job_receipt(result)
