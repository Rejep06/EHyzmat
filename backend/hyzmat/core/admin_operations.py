from django.conf import settings
from django.db.models import Count, Min, Q
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from redis.exceptions import RedisError
from rest_framework import serializers
from rest_framework.response import Response

from hyzmat.access_control.admin_scope import access_revision, require_scoped_action
from hyzmat.access_control.authorization import has_permission, scoped_queryset
from hyzmat.access_control.models import Action
from hyzmat.access_control.views import ERROR, AdminView
from hyzmat.appointments.booking_models import AppointmentBooking, BookingStatus
from hyzmat.cases.models import CaseStatus
from hyzmat.cases.services import staff_complaints
from hyzmat.catalog.models import CategoryProposal, ProposalStatus
from hyzmat.core.errors import DomainError
from hyzmat.executors.models import VerificationState
from hyzmat.executors.services import staff_verification_cases
from hyzmat.jobs.moderation import admin_employers, admin_reports, admin_vacancies
from hyzmat.jobs.moderation_models import VacancyReportStatus
from hyzmat.jobs.vacancy_models import EmployerStatus, Vacancy, VacancyStatus
from hyzmat.notifications.heartbeat import observed_worker_heartbeat
from hyzmat.notifications.models import OutboxEvent
from hyzmat.orders.models import Order, OrderStatus


class AdminQueueCounterSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(
        choices=(
            "orders",
            "appointments",
            "executor_verification",
            "category_proposals",
            "complaints",
            "jobs_reports",
            "jobs_employers",
            "jobs_vacancies",
        )
    )
    count = serializers.IntegerField(allow_null=True, min_value=0)
    scope = serializers.ChoiceField(choices=("effective_access",))
    reason_code = serializers.ChoiceField(choices=("FORBIDDEN_SCOPE",), allow_null=True)


class AdminQueueSummarySerializer(serializers.Serializer):
    as_of = serializers.DateTimeField()
    access_revision = serializers.CharField()
    queues = AdminQueueCounterSerializer(many=True)


def _queue_definitions(user):
    return (
        (
            "orders",
            (Action.ORDERS_ADMIN_READ,),
            scoped_queryset(
                Order.objects.exclude(
                    status__in=(
                        OrderStatus.DRAFT,
                        OrderStatus.COMPLETED,
                        OrderStatus.CANCELLED,
                        OrderStatus.EXPIRED,
                    )
                ),
                user,
                Action.ORDERS_ADMIN_READ,
                region_field="city__region_id",
                category_field="category_id",
            ),
        ),
        (
            "appointments",
            (Action.APPOINTMENTS_ADMIN_READ,),
            scoped_queryset(
                AppointmentBooking.objects.filter(
                    status__in=(
                        BookingStatus.CONFIRMED,
                        BookingStatus.CHECKED_IN,
                        BookingStatus.IN_SERVICE,
                    )
                ),
                user,
                Action.APPOINTMENTS_ADMIN_READ,
                region_field="order__city__region_id",
                category_field="order__category_id",
            ),
        ),
        (
            "executor_verification",
            (Action.EXECUTOR_IDENTITY_REVIEW, Action.EXECUTOR_SERVICE_REVIEW),
            staff_verification_cases(user).filter(
                state__in=(VerificationState.SUBMITTED, VerificationState.UNDER_REVIEW)
            ),
        ),
        (
            "category_proposals",
            (Action.CATALOG_PROPOSALS_REVIEW,),
            scoped_queryset(
                CategoryProposal.objects.exclude(owner=user).filter(
                    status__in=(ProposalStatus.SUBMITTED, ProposalStatus.IN_REVIEW)
                ),
                user,
                Action.CATALOG_PROPOSALS_REVIEW,
                region_field="region_id",
                category_field="parent_category_id",
            ),
        ),
        (
            "complaints",
            (Action.COMPLAINTS_REVIEW,),
            staff_complaints(user).exclude(
                dispute__status__in=(CaseStatus.RESOLVED, CaseStatus.REJECTED)
            ),
        ),
        (
            "jobs_reports",
            (Action.JOB_VACANCIES_MODERATE,),
            admin_reports(user).filter(status=VacancyReportStatus.OPEN),
        ),
        (
            "jobs_employers",
            (Action.JOB_VACANCIES_MODERATE,),
            admin_employers(user).exclude(owner=user).filter(status=EmployerStatus.PENDING_REVIEW),
        ),
        (
            "jobs_vacancies",
            (Action.JOB_VACANCIES_MODERATE,),
            admin_vacancies(user)
            .exclude(employer__owner=user)
            .filter(status=VacancyStatus.PENDING_REVIEW),
        ),
    )


def _may_count(user, actions):
    for action in actions:
        try:
            require_scoped_action(user, action)
        except DomainError as error:
            if error.status_code != 403:
                raise
        else:
            return True
    return False


class AdminQueueSummaryView(AdminView):
    @extend_schema(
        operation_id="adminGetQueueSummary",
        tags=["admin-operations"],
        responses={200: AdminQueueSummarySerializer, 401: ERROR, 409: ERROR},
        summary="Count active work separately under the access granted for each queue",
    )
    def get(self, request):
        revision = access_revision(request.user)
        as_of = timezone.now()
        queues = []
        for kind, actions, queryset in _queue_definitions(request.user):
            allowed = _may_count(request.user, actions)
            queues.append(
                {
                    "kind": kind,
                    "count": queryset.count() if allowed else None,
                    "scope": "effective_access",
                    "reason_code": None if allowed else "FORBIDDEN_SCOPE",
                }
            )
        if revision != access_revision(request.user):
            raise DomainError(
                "ACCESS_CHANGED", "Полномочия изменились. Повторите запрос.", status_code=409
            )
        return Response(
            AdminQueueSummarySerializer(
                {"as_of": as_of, "queues": queues, "access_revision": revision}
            ).data,
            headers={"Cache-Control": "private, no-store"},
        )


OPERATIONS_STATUSES = ("ready", "degraded", "unknown", "test_only", "not_configured")


class WorkerObservationSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=OPERATIONS_STATUSES)
    last_heartbeat_at = serializers.DateTimeField(allow_null=True)


class OutboxObservationSerializer(serializers.Serializer):
    scope = serializers.ChoiceField(choices=("visible_orders_and_jobs",))
    pending = serializers.IntegerField(min_value=0)
    oldest_age_seconds = serializers.IntegerField(min_value=0, allow_null=True)


class IntegrationObservationSerializer(serializers.Serializer):
    key = serializers.ChoiceField(
        choices=(
            "sms",
            "push",
            "payments",
            "insurance",
            "turn",
            "routing",
            "private_files",
            "scanner",
        )
    )
    mode = serializers.ChoiceField(choices=("disabled", "test", "configured"))
    status = serializers.ChoiceField(choices=OPERATIONS_STATUSES)
    checked_at = serializers.DateTimeField(allow_null=True)


class AdminOperationsSerializer(serializers.Serializer):
    observed_at = serializers.DateTimeField()
    worker = WorkerObservationSerializer(allow_null=True)
    outbox = OutboxObservationSerializer()
    integrations = IntegrationObservationSerializer(many=True)
    incident_summary = serializers.CharField(allow_null=True)


def _integration(key, *, enabled, as_of, test=False):
    return {
        "key": key,
        "mode": ("test" if test else "configured") if enabled else "disabled",
        "status": ("test_only" if test else "unknown") if enabled else "not_configured",
        "checked_at": None if enabled and not test else as_of,
    }


def _integrations(as_of):
    local_files = any(
        getattr(settings, f"HYZMAT_{component}_LOCAL_STORAGE")
        for component in ("KYC", "JOBS_CV", "COMMUNICATIONS", "CASE_EVIDENCE")
    )
    has_scanner = any(
        getattr(settings, f"HYZMAT_{key}")
        for key in (
            "PRIVATE_FILES_CLAMD_SOCKET",
            "PRIVATE_FILES_CLAMD_LOOPBACK_PORT",
            "CASE_EVIDENCE_CLAMD_SOCKET",
            "PRIVATE_FILES_CLAMD_HOST",
        )
    )
    return [
        *(
            _integration(
                key,
                enabled=getattr(
                    settings, f"HYZMAT_{('PAYMENT' if key == 'payments' else key.upper())}_BACKEND"
                )
                != "disabled",
                as_of=as_of,
                test=getattr(settings, f"HYZMAT_{('PAYMENT' if key == 'payments' else key.upper())}_BACKEND") in {"file", "test", "manual"},
            )
            for key in ("sms", "push", "payments", "insurance")
        ),
        _integration(
            "turn",
            enabled=bool(settings.HYZMAT_CALL_TURN_URLS and settings.HYZMAT_CALL_TURN_SECRET),
            as_of=as_of,
        ),
        _integration("routing", enabled=settings.HYZMAT_ROUTING_BACKEND == "osrm", as_of=as_of),
        _integration("private_files", enabled=local_files or settings.HYZMAT_PRIVATE_FILES_BACKEND == "private_volume"
                     or settings.HYZMAT_PRIVATE_IMAGES_BACKEND == "postgres", as_of=as_of,
                     test=local_files),
        _integration("scanner", enabled=has_scanner, as_of=as_of),
    ]


def _outbox(user, now):
    orders = scoped_queryset(
        Order.objects.all(),
        user,
        Action.ADMIN_OPERATIONS_READ,
        region_field="city__region_id",
        category_field="category_id",
    )
    jobs = scoped_queryset(
        Vacancy.objects.all(), user, Action.ADMIN_OPERATIONS_READ, region_field="region_id"
    )
    result = (
        OutboxEvent.objects.filter(published_at__isnull=True)
        .filter(Q(order_id__in=orders.values("pk")) | Q(vacancy_id__in=jobs.values("pk")))
        .aggregate(pending=Count("pk"), oldest=Min("occurred_at"))
    )
    return {
        "scope": "visible_orders_and_jobs",
        "pending": result["pending"],
        "oldest_age_seconds": max(0, int((now - result["oldest"]).total_seconds()))
        if result["oldest"]
        else None,
    }


class AdminOperationsView(AdminView):
    @extend_schema(
        operation_id="adminGetOperations",
        tags=["admin-operations"],
        responses={200: AdminOperationsSerializer, 401: ERROR, 403: ERROR, 409: ERROR},
        summary="Read scoped outbox counters and authorized infrastructure observations",
    )
    def get(self, request):
        require_scoped_action(request.user, Action.ADMIN_OPERATIONS_READ)
        revision = access_revision(request.user)
        now = timezone.now()
        worker, integrations = None, []
        if has_permission(request.user, Action.ADMIN_OPERATIONS_READ):
            try:
                state, last = observed_worker_heartbeat(now)
            except (RedisError, OSError):
                state, last = "degraded", None
            worker = {"status": state, "last_heartbeat_at": last}
            integrations = _integrations(now)
        outbox = _outbox(request.user, now)
        if revision != access_revision(request.user):
            raise DomainError(
                "ACCESS_CHANGED", "Полномочия изменились. Повторите запрос.", status_code=409
            )
        return Response(
            AdminOperationsSerializer(
                {
                    "observed_at": now,
                    "worker": worker,
                    "outbox": outbox,
                    "integrations": integrations,
                    "incident_summary": None,
                }
            ).data,
            headers={"Cache-Control": "private, no-store"},
        )
