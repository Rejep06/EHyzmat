import csv
import hashlib
import json
from datetime import timedelta
from uuid import UUID

from django.contrib.auth import get_user_model
from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from hyzmat.access_control.admin_scope import access_revision, paginate_admin, require_scoped_action
from hyzmat.access_control.authentication import require_recent_mfa
from hyzmat.access_control.authorization import scoped_queryset
from hyzmat.access_control.models import Action
from hyzmat.access_control.views import CSRF, ERROR, AdminView
from hyzmat.core.errors import DomainError

from .models import AuditEvent, AuditExport
from .scopes import AUDIT_TARGETS
from .services import record_admin_action

LIST_MAX_DAYS = 31
EXPORT_MAX_DAYS = 7
EXPORT_MAX_ROWS = 500
EXPORT_TTL = timedelta(minutes=10)
EXPORT_REQUESTS_PER_MINUTE = 3
TAGS = ["admin-audit"]
NO_STORE = {"Cache-Control": "private, no-store"}


class AuditFilterSerializer(serializers.Serializer):
    resource_kind = serializers.ChoiceField(choices=AUDIT_TARGETS, required=False)
    resource_id = serializers.UUIDField(required=False)
    action = serializers.RegexField(r"^[a-zA-Z0-9_.-]+\Z", max_length=100, required=False)
    domain = serializers.RegexField(r"^[a-zA-Z0-9_-]+\Z", max_length=30, required=False)
    region_id = serializers.UUIDField(required=False)
    category_id = serializers.UUIDField(required=False)
    from_at = serializers.DateTimeField(required=False)
    before_at = serializers.DateTimeField(required=False)

    def validate(self, values):
        interval_days = self.context["interval_days"]
        now = self.context["now"]
        end = values.get("before_at", now)
        start = values.get("from_at", end - timedelta(days=interval_days))
        if not timedelta() < end - start <= timedelta(days=interval_days) or end > now:
            raise serializers.ValidationError("Некорректный период журнала.")
        return {**values, "from_at": start, "before_at": end}


class AuditExportInputSerializer(AuditFilterSerializer):
    from_at = serializers.DateTimeField()
    before_at = serializers.DateTimeField()
    purpose = serializers.ChoiceField(choices=("INCIDENT_REVIEW", "COMPLIANCE_REVIEW"))
    reason = serializers.CharField(max_length=500)


class AuditExportReceiptSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    expires_at = serializers.DateTimeField()
    row_count = serializers.IntegerField(min_value=0, max_value=EXPORT_MAX_ROWS)


class AuditExportDownloadSerializer(serializers.Serializer):
    export_id = serializers.UUIDField()


class AuditScopeSerializer(serializers.Serializer):
    region_id = serializers.UUIDField(allow_null=True)
    category_id = serializers.UUIDField(allow_null=True)


class AdminAuditEventSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    time = serializers.DateTimeField(source="created_at")
    action = serializers.CharField()
    resource_kind = serializers.ChoiceField(source="target_type", choices=AUDIT_TARGETS)
    resource_id = serializers.UUIDField(source="target_id", allow_null=True)
    request_id = serializers.UUIDField(allow_null=True)
    scope = AuditScopeSerializer(source="*")


class AdminAuditPageSerializer(serializers.Serializer):
    items = AdminAuditEventSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


def _visible_audit(user, *, export=False):
    queryset = AuditEvent.objects.filter(
        target_type__in=AUDIT_TARGETS, sensitive_access__isnull=True
    )
    for action in (
        (Action.ADMIN_AUDIT_READ, Action.ADMIN_AUDIT_EXPORT)
        if export
        else (Action.ADMIN_AUDIT_READ,)
    ):
        queryset = scoped_queryset(
            queryset, user, action, region_field="region_id", category_field="category_id"
        )
    return queryset


def _filter(queryset, values):
    criteria = {"created_at__gte": values["from_at"], "created_at__lt": values["before_at"]}
    for name, orm_name in (
        ("resource_kind", "target_type"),
        ("resource_id", "target_id"),
        ("action", "action"),
        ("region_id", "region_id"),
        ("category_id", "category_id"),
    ):
        if name in values:
            criteria[orm_name] = values[name]
    if "domain" in values:
        criteria["action__startswith"] = f"{values['domain']}."
    return queryset.filter(**criteria)


def _ensure_export(request):
    get_user_model().objects.select_for_update().only("pk").get(pk=request.user.pk)
    require_scoped_action(request.user, Action.ADMIN_AUDIT_READ)
    require_scoped_action(request.user, Action.ADMIN_AUDIT_EXPORT)
    require_recent_mfa(request)


class AuditCollectionView(AdminView):
    @extend_schema(
        operation_id="adminListAuditEvents",
        tags=TAGS,
        parameters=[
            AuditFilterSerializer,
            OpenApiParameter("cursor", str),
            OpenApiParameter("limit", int),
        ],
        responses={200: AdminAuditPageSerializer, 400: ERROR, 401: ERROR, 403: ERROR},
        summary="List minimized auditable resources under the operator's exact scope",
    )
    def get(self, request):
        require_scoped_action(request.user, Action.ADMIN_AUDIT_READ)
        serializer = AuditFilterSerializer(
            data=request.query_params,
            context={"now": timezone.now(), "interval_days": LIST_MAX_DAYS},
        )
        serializer.is_valid(raise_exception=True)
        items, cursor = paginate_admin(
            request, _filter(_visible_audit(request.user), serializer.validated_data)
        )
        return Response(
            AdminAuditPageSerializer({"items": items, "next_cursor": cursor}).data,
            headers=NO_STORE,
        )


class AuditExportCreateView(AdminView):
    @extend_schema(
        operation_id="adminPrepareAuditExport",
        tags=TAGS,
        parameters=[
            CSRF,
            OpenApiParameter("Idempotency-Key", UUID, OpenApiParameter.HEADER, required=True),
        ],
        request=AuditExportInputSerializer,
        responses={
            200: AuditExportReceiptSerializer,
            201: AuditExportReceiptSerializer,
            400: ERROR,
            401: ERROR,
            403: ERROR,
            404: ERROR,
            409: ERROR,
            429: ERROR,
        },
        summary="Prepare a short-lived audit snapshot for the authenticated operator",
    )
    @transaction.atomic
    def post(self, request):
        _ensure_export(request)
        now = timezone.now()
        serializer = AuditExportInputSerializer(
            data=request.data, context={"now": now, "interval_days": EXPORT_MAX_DAYS}
        )
        serializer.is_valid(raise_exception=True)
        revision = access_revision(request.user)
        try:
            key = UUID(request.headers.get("Idempotency-Key", ""))
        except ValueError as exc:
            raise DomainError("BAD_REQUEST", "Укажите корректный Idempotency-Key.") from exc
        values = serializer.validated_data
        digest = hashlib.sha256(
            json.dumps(values, sort_keys=True, default=str).encode()
        ).hexdigest()
        prior = AuditExport.objects.filter(actor=request.user, command_key=key).first()
        if prior is not None:
            if prior.expires_at <= now or prior.access_revision != revision:
                raise NotFound()
            if prior.request_hash != digest:
                raise DomainError(
                    "IDEMPOTENCY_CONFLICT",
                    "Ключ уже использован с другими данными.",
                    status_code=409,
                )
            return self._receipt(prior, 200)
        self._check_rate(request.user, now)
        queryset = _filter(_visible_audit(request.user, export=True), values)
        keys = list(
            queryset.order_by("-created_at", "-id").values_list("pk", flat=True)[
                : EXPORT_MAX_ROWS + 1
            ]
        )
        if len(keys) > EXPORT_MAX_ROWS:
            raise DomainError(
                "EXPORT_TOO_LARGE", "Сузьте период или фильтры экспорта.", status_code=409
            )
        if revision != access_revision(request.user):
            raise DomainError(
                "ACCESS_CHANGED", "Полномочия изменились. Повторите запрос.", status_code=409
            )
        export = AuditExport.objects.create(
            actor=request.user,
            access_revision=revision,
            command_key=key,
            request_hash=digest,
            event_ids=keys,
            expires_at=now + EXPORT_TTL,
        )
        record_admin_action(
            request,
            f"admin.audit.export.prepare.{values['purpose']}",
            "AuditExport",
            export.pk,
            values["reason"],
        )
        return self._receipt(export, 201)

    @staticmethod
    def _receipt(export, status_code):
        return Response(
            AuditExportReceiptSerializer(
                {
                    "id": export.pk,
                    "row_count": len(export.event_ids),
                    "expires_at": export.expires_at,
                }
            ).data,
            status=status_code,
            headers=NO_STORE,
        )

    @staticmethod
    def _check_rate(user, now):
        recent = AuditExport.objects.filter(actor=user, created_at__gte=now - timedelta(minutes=1))
        if recent.count() >= EXPORT_REQUESTS_PER_MINUTE:
            raise DomainError(
                "RATE_LIMITED", "Слишком много запросов.", status_code=429, retryable=True
            )


class AuditExportDownloadView(AdminView):
    @extend_schema(
        operation_id="adminDownloadAuditExport",
        tags=TAGS,
        parameters=[CSRF],
        request=AuditExportDownloadSerializer,
        responses={
            (200, "text/csv"): OpenApiResponse(
                response=str, description="UTF-8 CSV, private and no-store."
            ),
            400: ERROR,
            401: ERROR,
            403: ERROR,
            404: ERROR,
        },
        summary="Recheck current scope, MFA, owner, and expiry before releasing audit CSV",
    )
    @transaction.atomic
    def post(self, request):
        _ensure_export(request)
        serializer = AuditExportDownloadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        revision = access_revision(request.user)
        export = AuditExport.objects.filter(
            pk=serializer.validated_data["export_id"],
            actor=request.user,
            expires_at__gt=timezone.now(),
            access_revision=revision,
        ).first()
        if export is None:
            raise NotFound()
        items = list(
            _visible_audit(request.user, export=True)
            .filter(pk__in=export.event_ids)
            .order_by("-created_at", "-id")
        )
        if len(items) != len(export.event_ids) or revision != access_revision(request.user):
            raise NotFound()
        require_recent_mfa(request)
        record_admin_action(request, "admin.audit.export.download", "AuditExport", export.pk)
        result = HttpResponse(content_type="text/csv; charset=utf-8", headers=NO_STORE)
        result["Content-Disposition"] = 'attachment; filename="hyzmat-audit.csv"'
        writer = csv.writer(result)
        writer.writerow(
            (
                "id",
                "time",
                "action",
                "resource_kind",
                "resource_id",
                "region_id",
                "category_id",
                "request_id",
            )
        )
        for event in AdminAuditEventSerializer(items, many=True).data:
            writer.writerow(
                (
                    event["id"],
                    event["time"],
                    _spreadsheet_cell(event["action"]),
                    event["resource_kind"],
                    event["resource_id"],
                    event["scope"]["region_id"],
                    event["scope"]["category_id"],
                    event["request_id"],
                )
            )
        return result


def _spreadsheet_cell(value):
    if value and value.lstrip()[:1] in ("=", "+", "-", "@"):
        return f"'{value}"
    return value
