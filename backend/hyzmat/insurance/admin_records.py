"""Read-only documentary insurance records. These operations cannot sell cover."""

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from hyzmat.access_control.access_reason import AccessPurposeSerializer, get_access_reason
from hyzmat.access_control.admin_scope import (
    ADMIN_PAGE_PARAMETERS,
    paginate_admin,
    require_scoped_action,
)
from hyzmat.access_control.authentication import require_recent_mfa
from hyzmat.access_control.authorization import has_permission, scoped_queryset
from hyzmat.access_control.models import Action
from hyzmat.audit.services import record_sensitive_access
from hyzmat.core.errors import DomainError
from hyzmat.geo.http import versioned_response
from hyzmat.orders.models import Order

from . import providers, services
from .models import (
    InsurancePartner,
    InsuranceProductVersion,
    OrderCoverageSnapshot,
    PolicyReference,
)
from .serializers import COVERAGE_STATES
from .views import (
    ADMIN_TAG,
    ETAG,
    READ_ERRORS,
    AdminInsurancePartners,
    AdminInsuranceProductVersions,
    AdminOrderCoverage,
    InsuranceAdmin,
)

READ = Action.INSURANCE_RECORDS_READ
SYNTHETIC = OpenApiParameter(
    "synthetic",
    bool,
    description="Defaults to false. Synthetic records are visible only in dev/test.",
)
REASON = OpenApiParameter(
    "X-Access-Reason",
    str,
    OpenApiParameter.HEADER,
    required=True,
    description="Audited purpose, ASCII, 1–500 characters. Never include document or policy data.",
)
READ_PARAMS = [REASON, SYNTHETIC]
ORDERING = ("-recorded_at", "-id")
DISTINCT_RECORD_STATES = ("DOCUMENTED_CONFIRMATION", "UNCONFIRMED", "SYNTHETIC_RECORD")


class PartnerRecord(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    display_name = serializers.CharField()
    synthetic = serializers.BooleanField()
    version = serializers.IntegerField()
    recorded_at = serializers.DateTimeField()


class ProductRecord(serializers.Serializer):
    id = serializers.UUIDField()
    partner_id = serializers.UUIDField()
    synthetic = serializers.BooleanField(source="partner.synthetic")
    category_id = serializers.UUIDField()
    code = serializers.CharField()
    display_name = serializers.CharField()
    version = serializers.IntegerField()
    recorded_at = serializers.DateTimeField()
    valid_from = serializers.DateTimeField()
    valid_until = serializers.DateTimeField()
    limit_minor = serializers.DecimalField(max_digits=19, decimal_places=0, allow_null=True)
    currency = serializers.CharField(default="TMT")


def _documentary_state(*, synthetic, confirmed, evidence):
    if synthetic:
        return "SYNTHETIC_RECORD"
    return "DOCUMENTED_CONFIRMATION" if confirmed and evidence else "UNCONFIRMED"


class PolicyRecord(serializers.Serializer):
    id = serializers.UUIDField()
    product_id = serializers.UUIDField()
    product_version = serializers.IntegerField(source="product.version")
    partner_id = serializers.UUIDField()
    synthetic = serializers.BooleanField(source="partner.synthetic")
    external_reference_masked = serializers.CharField(read_only=True)
    version = serializers.IntegerField()
    recorded_at = serializers.DateTimeField()
    issued_at = serializers.DateTimeField()
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    confirmation_state = serializers.ChoiceField(choices=DISTINCT_RECORD_STATES, read_only=True)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["external_reference_masked"] = "••••" if instance.external_reference else ""
        data["confirmation_state"] = _documentary_state(
            synthetic=instance.partner.synthetic,
            confirmed=instance.confirmed_by_id,
            evidence=instance.evidence_id,
        )
        return data


class CoverageRecord(serializers.Serializer):
    id = serializers.UUIDField()
    policy_id = serializers.UUIDField()
    order_id = serializers.UUIDField()
    partner_id = serializers.UUIDField(source="policy.partner_id")
    product_id = serializers.UUIDField(source="policy.product_id")
    synthetic = serializers.BooleanField(source="policy.partner.synthetic")
    version = serializers.IntegerField()
    recorded_at = serializers.DateTimeField()
    terms_version = serializers.IntegerField()
    workflow = serializers.CharField()
    risk_starts_at = serializers.DateTimeField()
    risk_ends_at = serializers.DateTimeField()
    confirmation_state = serializers.ChoiceField(choices=DISTINCT_RECORD_STATES, read_only=True)
    within_recorded_risk_interval = serializers.BooleanField(read_only=True)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        policy = instance.policy
        data["confirmation_state"] = _documentary_state(
            synthetic=policy.partner.synthetic,
            confirmed=instance.confirmed_by_id and policy.confirmed_by_id,
            evidence=instance.evidence_id and policy.evidence_id,
        )
        data["within_recorded_risk_interval"] = (
            instance.risk_starts_at <= timezone.now() < instance.risk_ends_at
        )
        return data


class RecordPage(serializers.Serializer):
    next_cursor = serializers.CharField(allow_null=True)


class PartnerRecordPage(RecordPage):
    results = PartnerRecord(many=True)


class ProductRecordPage(RecordPage):
    results = ProductRecord(many=True)


class PolicyRecordPage(RecordPage):
    results = PolicyRecord(many=True)


class CoverageRecordPage(RecordPage):
    results = CoverageRecord(many=True)


class OrderCoverageRecords(CoverageRecordPage):
    order_id = serializers.UUIDField()
    order_version = serializers.IntegerField()
    terms_version = serializers.IntegerField(allow_null=True)
    has_manage_permission = serializers.BooleanField()
    coverage_state = serializers.ChoiceField(choices=COVERAGE_STATES)
    prerequisites = serializers.ListField(
        child=serializers.ChoiceField(
            choices=(
                "DOCUMENTARY_ONLY",
                "MANAGE_PERMISSION_REQUIRED",
                "CURRENT_TERMS_UNAVAILABLE",
                "DOCUMENT_AND_PARTY_CHECK_REQUIRED",
            )
        )
    )
    ready_for_new_insurance = serializers.BooleanField()


def _mode(request):
    mode = request.query_params.get("synthetic", "false")
    if mode not in {"true", "false"}:
        raise DomainError("BAD_REQUEST", "Параметр synthetic должен быть true или false.")
    return mode == "true"


def _authorize(request):
    require_scoped_action(request.user, READ, roles=services.INSURANCE_ROLES)
    require_recent_mfa(request)
    reason = get_access_reason(request)
    if request.method == "GET" and (not reason.isascii() or not reason.isprintable()):
        raise DomainError("BAD_REQUEST", "Укажите основание доступа до 500 символов ASCII.")
    return reason, _mode(request)


def _scope(queryset, request, *, region=None, category=None):
    return scoped_queryset(
        queryset,
        request.user,
        READ,
        roles=services.INSURANCE_ROLES,
        region_field=region,
        category_field=category,
    )


def _coverages(request, synthetic):
    allowed = _scope(
        OrderCoverageSnapshot.objects.exclude(
            Q(policy__insured=request.user) | Q(policy__beneficiary=request.user)
        ).filter(policy__partner__synthetic=synthetic),
        request,
        region="order__city__region_id",
        category="order__category_id",
    )
    if synthetic and not providers.test_mode():
        return allowed.none()
    return allowed


def _products(request, synthetic):
    products = InsuranceProductVersion.objects.filter(partner__synthetic=synthetic)
    if synthetic and not providers.test_mode():
        return products.none()
    countrywide = _scope(products, request, category="category_id").values("pk")
    covered = _coverages(request, synthetic).filter(policy__product_id=OuterRef("pk"))
    originated = _originating_policies(request, synthetic).filter(product_id=OuterRef("pk"))
    return products.filter(Q(pk__in=countrywide) | Q(Exists(covered)) | Q(Exists(originated)))


def _partners(request, synthetic):
    return InsurancePartner.objects.filter(
        pk__in=_products(request, synthetic).values("partner_id")
    ) | (
        _scope(InsurancePartner.objects.all(), request).filter(synthetic=synthetic)
        if not synthetic or providers.test_mode()
        else InsurancePartner.objects.none()
    )


def _policy_base(request, synthetic):
    policies = PolicyReference.objects.filter(partner__synthetic=synthetic).exclude(
        Q(insured=request.user) | Q(beneficiary=request.user)
    )
    return policies.none() if synthetic and not providers.test_mode() else policies


def _originating_policies(request, synthetic):
    return _scope(
        _policy_base(request, synthetic).filter(source_order__isnull=False),
        request,
        region="source_order__city__region_id",
        category="source_order__category_id",
    )


def _policies(request, synthetic):
    policies = _policy_base(request, synthetic)
    covered = _coverages(request, synthetic).filter(policy_id=OuterRef("pk"))
    originated = _originating_policies(request, synthetic).values("pk")
    visible = Q(pk__in=originated) | Q(Exists(covered))
    # Stage 9 recorded no origin. Legacy unattached records require global read authority.
    legacy = _scope(policies.filter(source_order__isnull=True), request).values("pk")
    attached = OrderCoverageSnapshot.objects.filter(policy_id=OuterRef("pk"))
    return policies.filter(visible | (Q(pk__in=legacy) & ~Q(Exists(attached))))


def _audit(request, reason, resource, resource_id):
    record_sensitive_access(
        request,
        "insurance.records.read",
        resource,
        resource_id,
        reason=reason,
        case_id=resource_id,
    )


def _list(request, factory, serializer):
    reason, synthetic = _authorize(request)
    rows, cursor = paginate_admin(request, factory(request, synthetic), ordering=ORDERING)
    result = serializer(rows, many=True).data
    _audit(request, reason, "InsuranceRecordsQuery", request.user.pk)
    return Response(
        {"results": result, "next_cursor": cursor}, headers={"Cache-Control": "private, no-store"}
    )


def _detail(request, factory, serializer, record_id):
    reason, synthetic = _authorize(request)
    row = get_object_or_404(factory(request, synthetic), pk=record_id)
    data = serializer(row).data
    _audit(request, reason, type(row).__name__, row.pk)
    response = versioned_response(data, row.version)
    response["Cache-Control"] = "private, no-store"
    return response


def _product_rows(request, synthetic):
    return _products(request, synthetic).select_related("partner")


def _policy_rows(request, synthetic):
    return _policies(request, synthetic).select_related("partner", "product")


def _coverage_rows(request, synthetic):
    return _coverages(request, synthetic).select_related("policy__partner")


class StaffInsurancePartners(AdminInsurancePartners):
    @extend_schema(
        operation_id="listAdminInsurancePartners",
        tags=ADMIN_TAG,
        parameters=[*ADMIN_PAGE_PARAMETERS, *READ_PARAMS],
        responses={200: PartnerRecordPage, **READ_ERRORS},
    )
    @transaction.atomic
    def get(self, request):
        return _list(request, _partners, PartnerRecord)


class StaffInsurancePartner(InsuranceAdmin):
    @extend_schema(
        operation_id="getAdminInsurancePartner",
        tags=ADMIN_TAG,
        parameters=[*READ_PARAMS, ETAG],
        responses={200: PartnerRecord, **READ_ERRORS},
    )
    @transaction.atomic
    def get(self, request, partner_id):
        return _detail(request, _partners, PartnerRecord, partner_id)


class StaffInsuranceProducts(AdminInsuranceProductVersions):
    @extend_schema(
        operation_id="listAdminInsuranceProductVersions",
        tags=ADMIN_TAG,
        parameters=[*ADMIN_PAGE_PARAMETERS, *READ_PARAMS],
        responses={200: ProductRecordPage, **READ_ERRORS},
    )
    @transaction.atomic
    def get(self, request):
        return _list(request, _product_rows, ProductRecord)


class StaffInsuranceProduct(InsuranceAdmin):
    @extend_schema(
        operation_id="getAdminInsuranceProductVersion",
        tags=ADMIN_TAG,
        parameters=[*READ_PARAMS, ETAG],
        responses={200: ProductRecord, **READ_ERRORS},
    )
    @transaction.atomic
    def get(self, request, product_id):
        return _detail(request, _product_rows, ProductRecord, product_id)


class StaffInsurancePolicies(InsuranceAdmin):
    @extend_schema(
        operation_id="listAdminInsurancePolicies",
        tags=ADMIN_TAG,
        parameters=[*ADMIN_PAGE_PARAMETERS, *READ_PARAMS],
        responses={200: PolicyRecordPage, **READ_ERRORS},
    )
    @transaction.atomic
    def get(self, request):
        return _list(request, _policy_rows, PolicyRecord)


class StaffInsurancePolicy(InsuranceAdmin):
    @extend_schema(
        operation_id="getAdminInsurancePolicy",
        tags=ADMIN_TAG,
        parameters=[*READ_PARAMS, ETAG],
        responses={200: PolicyRecord, **READ_ERRORS},
    )
    @transaction.atomic
    def get(self, request, policy_id):
        return _detail(request, _policy_rows, PolicyRecord, policy_id)

    @extend_schema(
        operation_id="readAdminInsurancePolicyWithPurpose",
        tags=ADMIN_TAG,
        parameters=[SYNTHETIC, ETAG],
        request=AccessPurposeSerializer,
        responses={200: PolicyRecord, **READ_ERRORS},
    )
    @transaction.atomic
    def post(self, request, policy_id):
        return _detail(request, _policy_rows, PolicyRecord, policy_id)


class StaffInsuranceCoverages(InsuranceAdmin):
    @extend_schema(
        operation_id="listAdminInsuranceCoverages",
        tags=ADMIN_TAG,
        parameters=[*ADMIN_PAGE_PARAMETERS, *READ_PARAMS],
        responses={200: CoverageRecordPage, **READ_ERRORS},
    )
    @transaction.atomic
    def get(self, request):
        return _list(request, _coverage_rows, CoverageRecord)


class StaffInsuranceCoverage(InsuranceAdmin):
    @extend_schema(
        operation_id="getAdminInsuranceCoverage",
        tags=ADMIN_TAG,
        parameters=[*READ_PARAMS, ETAG],
        responses={200: CoverageRecord, **READ_ERRORS},
    )
    @transaction.atomic
    def get(self, request, coverage_id):
        return _detail(request, _coverage_rows, CoverageRecord, coverage_id)


class StaffOrderCoverage(AdminOrderCoverage):
    @extend_schema(
        operation_id="getAdminInsuranceOrderCoverage",
        tags=ADMIN_TAG,
        parameters=[*ADMIN_PAGE_PARAMETERS, *READ_PARAMS, ETAG],
        responses={200: OrderCoverageRecords, **READ_ERRORS},
        description="Returns the current order ETag for the existing documentary command.",
    )
    @transaction.atomic
    def get(self, request, order_id):
        reason, synthetic = _authorize(request)
        orders = _scope(
            Order.objects.filter(workflow__in=services.ORDER_WORKFLOWS).exclude(
                client=request.user
            ),
            request,
            region="city__region_id",
            category="category_id",
        ).select_related("city")
        order = get_object_or_404(orders, pk=order_id)
        terms_version = services._terms_version(order)
        manage = has_permission(
            request.user, services.MANAGE, roles=services.INSURANCE_ROLES, **services.scope(order)
        )
        prerequisites = ["DOCUMENTARY_ONLY", "DOCUMENT_AND_PARTY_CHECK_REQUIRED"]
        if not manage:
            prerequisites.append("MANAGE_PERMISSION_REQUIRED")
        if not terms_version:
            prerequisites.append("CURRENT_TERMS_UNAVAILABLE")
        coverage = _coverage_rows(request, synthetic).filter(order=order)
        rows, cursor = paginate_admin(request, coverage, ordering=ORDERING)
        _audit(request, reason, "Order", order.pk)
        response = versioned_response(
            {
                "order_id": str(order.pk),
                "order_version": order.status_version,
                "terms_version": terms_version,
                "has_manage_permission": manage,
                "coverage_state": services.coverage_overview(
                    coverage, order, services.coverage_context(order)
                ),
                "prerequisites": prerequisites,
                "ready_for_new_insurance": False,
                "results": CoverageRecord(rows, many=True).data,
                "next_cursor": cursor,
            },
            order.status_version,
        )
        response["Cache-Control"] = "private, no-store"
        return response
