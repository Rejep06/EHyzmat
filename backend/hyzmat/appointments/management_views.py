from drf_spectacular.utils import (
    OpenApiParameter,
    extend_schema,
    extend_schema_view,
    inline_serializer,
)
from rest_framework import serializers
from rest_framework.views import APIView

from hyzmat.core.views import ErrorEnvelopeSerializer
from hyzmat.geo.http import (
    IDEMPOTENCY_KEY,
    IF_MATCH,
    PAGE_PARAMS,
    collection_response,
    command_key,
    versioned_response,
)
from hyzmat.orders.serializers import (
    AmountMinorField,
    OrderInputSerializer,
    StrictOrderIntegerField,
)

from . import resources
from .models import (
    MAX_BUFFER_MINUTES,
    MAX_DURATION_MINUTES,
    MAX_HORIZON_DAYS,
    MAX_NOTICE_MINUTES,
    MIN_DURATION_MINUTES,
    ProviderKind,
)

TAGS = ("appointment management",)
ETAG = OpenApiParameter("ETag", str, OpenApiParameter.HEADER, response=[200, 201], required=True)
ERRORS = dict.fromkeys((400, 401, 403, 404, 409, 412), ErrorEnvelopeSerializer)


class ProviderChanges(OrderInputSerializer):
    display_name = serializers.CharField(max_length=120)
    is_active = serializers.BooleanField(required=False)


class ProviderCreate(ProviderChanges):
    kind = serializers.ChoiceField(choices=ProviderKind.choices)


class BranchChanges(OrderInputSerializer):
    name = serializers.CharField(max_length=120)
    address = serializers.CharField(max_length=300)
    timezone = serializers.CharField(max_length=100, required=False, help_text="IANA time zone.")
    min_lead_minutes = StrictOrderIntegerField(
        min_value=0, max_value=MAX_NOTICE_MINUTES, required=False
    )
    horizon_days = StrictOrderIntegerField(min_value=1, max_value=MAX_HORIZON_DAYS, required=False)
    cancel_notice_minutes = StrictOrderIntegerField(
        min_value=0, max_value=MAX_NOTICE_MINUTES, required=False
    )
    is_active = serializers.BooleanField(required=False)


class BranchCreate(BranchChanges):
    city_id = serializers.UUIDField()


class StaffChanges(OrderInputSerializer):
    display_name = serializers.CharField(max_length=120)
    is_active = serializers.BooleanField(required=False)


class StaffCreate(StaffChanges):
    link_self = serializers.BooleanField(
        required=False,
        default=False,
        help_text=(
            "Link the authenticated provider owner to the resource. "
            "Individual providers always link their own account."
        ),
    )


class ServiceChanges(OrderInputSerializer):
    name = serializers.CharField(max_length=120)
    duration_minutes = StrictOrderIntegerField(
        min_value=MIN_DURATION_MINUTES, max_value=MAX_DURATION_MINUTES
    )
    buffer_minutes = StrictOrderIntegerField(
        min_value=0, max_value=MAX_BUFFER_MINUTES, required=False
    )
    amount_minor = AmountMinorField()
    is_active = serializers.BooleanField(required=False)


class ServiceCreate(ServiceChanges):
    category_id = serializers.UUIDField()


class ManagedRecordSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    is_active = serializers.BooleanField(read_only=True)


class ManagedAppointmentProviderSerializer(ManagedRecordSerializer):
    kind = serializers.ChoiceField(choices=ProviderKind.choices, read_only=True)
    display_name = serializers.CharField(read_only=True)


class ManagedAppointmentBranchSerializer(ManagedRecordSerializer):
    provider_id = serializers.UUIDField(read_only=True)
    city_id = serializers.UUIDField(read_only=True)
    name = serializers.CharField(read_only=True)
    address = serializers.CharField(read_only=True)
    timezone = serializers.CharField(read_only=True)
    min_lead_minutes = serializers.IntegerField(read_only=True)
    horizon_days = serializers.IntegerField(read_only=True)
    cancel_notice_minutes = serializers.IntegerField(read_only=True)


class ManagedAppointmentStaffSerializer(ManagedRecordSerializer):
    branch_id = serializers.UUIDField(read_only=True)
    display_name = serializers.CharField(read_only=True)
    account_linked = serializers.BooleanField(read_only=True)


class ManagedAppointmentServiceSerializer(ManagedRecordSerializer):
    branch_id = serializers.UUIDField(read_only=True)
    category_id = serializers.UUIDField(read_only=True)
    name = serializers.CharField(read_only=True)
    duration_minutes = serializers.IntegerField(read_only=True)
    buffer_minutes = serializers.IntegerField(read_only=True)
    amount_minor = AmountMinorField(read_only=True)
    currency = serializers.ChoiceField(choices=("TMT",), read_only=True)


class AppointmentServiceStaffInput(OrderInputSerializer):
    staff_ids = serializers.ListField(child=serializers.UUIDField(), max_length=500)

    def validate_staff_ids(self, staff_ids):
        if len(set(staff_ids)) != len(staff_ids):
            raise serializers.ValidationError("Передайте уникальные ресурсы филиала.")
        return staff_ids


class AppointmentServiceStaffOutput(serializers.Serializer):
    service_id = serializers.UUIDField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    staff_ids = serializers.ListField(child=serializers.UUIDField(), read_only=True)


class AppointmentManagementReceiptSerializer(serializers.Serializer):
    object_id = serializers.UUIDField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    replayed = serializers.BooleanField(read_only=True)


def _collection_schema(operation_id, output):
    name = output.__name__.removesuffix("Serializer") + "Page"
    page = inline_serializer(
        name,
        {
            "results": output(many=True, read_only=True),
            "next_cursor": serializers.CharField(allow_null=True, read_only=True),
        },
    )
    return extend_schema(
        operation_id=operation_id,
        tags=TAGS,
        parameters=PAGE_PARAMS,
        responses={200: page, **ERRORS},
    )


def _read_schema(operation_id, output):
    return extend_schema(
        operation_id=operation_id, tags=TAGS, parameters=[ETAG], responses={200: output, **ERRORS}
    )


def _write_schema(operation_id, input_dto, *, create=False):
    return extend_schema(
        operation_id=operation_id,
        tags=TAGS,
        parameters=[IDEMPOTENCY_KEY, ETAG] if create else [IF_MATCH, IDEMPOTENCY_KEY, ETAG],
        request=input_dto,
        responses={201 if create else 200: AppointmentManagementReceiptSerializer, **ERRORS},
    )


def _values(request, input_dto, *, partial=False):
    serializer = input_dto(data=request.data, partial=partial)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def _execute(request, command, operation, values, *, target=None, create=False):
    expected_version = None if create else request.headers.get("If-Match")
    kwargs = {**values}
    if not create:
        kwargs["expected_version"] = expected_version
    args = (request.user,) if target is None else (request.user, target)
    result = resources.execute_management(
        actor=request.user,
        command=command,
        key=command_key(request),
        payload={"target": target, "expected_version": expected_version, **values},
        operation=lambda: operation(*args, **kwargs),
    )
    return versioned_response(
        AppointmentManagementReceiptSerializer(result).data,
        result.version,
        status=201 if create else 200,
    )


class ManagementCollectionView(APIView):
    def get(self, request, parent_id=None):
        return collection_response(request, self.get_objects(request.user, parent_id), self.output)

    def post(self, request, parent_id=None):
        values = _values(request, self.input_dto)
        return _execute(
            request, self.command, self.create_record, values, target=parent_id, create=True
        )


class ManagementDetailView(APIView):
    def get(self, request, object_id):
        obj = self.get_object(request.user, object_id)
        return versioned_response(self.output(obj).data, obj.version)

    def patch(self, request, object_id):
        values = _values(request, self.input_dto, partial=True)
        return _execute(request, self.command, self.update_record, values, target=object_id)


@extend_schema_view(
    get=_collection_schema("listMyAppointmentProviders", ManagedAppointmentProviderSerializer),
    post=_write_schema("createMyAppointmentProvider", ProviderCreate, create=True),
)
class ProviderCollectionView(ManagementCollectionView):
    output = ManagedAppointmentProviderSerializer
    input_dto = ProviderCreate
    command = "provider.create"
    create_record = staticmethod(resources.create_provider)

    def get_objects(self, actor, parent_id):
        return resources.owned_providers(actor)


@extend_schema_view(
    get=_read_schema("getMyAppointmentProvider", ManagedAppointmentProviderSerializer),
    patch=_write_schema("updateMyAppointmentProvider", ProviderChanges),
)
class ProviderDetailView(ManagementDetailView):
    output = ManagedAppointmentProviderSerializer
    input_dto = ProviderChanges
    command = "provider.update"
    get_object = staticmethod(resources.require_provider_owner)
    update_record = staticmethod(resources.update_provider)


@extend_schema_view(
    get=_collection_schema("listMyAppointmentBranches", ManagedAppointmentBranchSerializer),
    post=_write_schema("createMyAppointmentBranch", BranchCreate, create=True),
)
class BranchCollectionView(ManagementCollectionView):
    output = ManagedAppointmentBranchSerializer
    input_dto = BranchCreate
    command = "branch.create"
    create_record = staticmethod(resources.create_branch)

    def get_objects(self, actor, parent_id):
        return resources.require_provider_owner(actor, parent_id).branches.all()


@extend_schema_view(
    get=_read_schema("getMyAppointmentBranch", ManagedAppointmentBranchSerializer),
    patch=_write_schema("updateMyAppointmentBranch", BranchChanges),
)
class BranchDetailView(ManagementDetailView):
    output = ManagedAppointmentBranchSerializer
    input_dto = BranchChanges
    command = "branch.update"
    get_object = staticmethod(resources.require_branch_owner)
    update_record = staticmethod(resources.update_branch)


@extend_schema_view(
    get=_collection_schema("listMyAppointmentStaff", ManagedAppointmentStaffSerializer),
    post=_write_schema("createMyAppointmentStaff", StaffCreate, create=True),
)
class StaffCollectionView(ManagementCollectionView):
    output = ManagedAppointmentStaffSerializer
    input_dto = StaffCreate
    command = "staff.create"
    create_record = staticmethod(resources.create_staff)

    def get_objects(self, actor, parent_id):
        return resources.require_branch_owner(actor, parent_id).resources.all()


@extend_schema_view(
    get=_read_schema("getMyAppointmentStaff", ManagedAppointmentStaffSerializer),
    patch=_write_schema("updateMyAppointmentStaff", StaffChanges),
)
class StaffDetailView(ManagementDetailView):
    output = ManagedAppointmentStaffSerializer
    input_dto = StaffChanges
    command = "staff.update"
    get_object = staticmethod(resources.require_staff_owner)
    update_record = staticmethod(resources.update_staff)


@extend_schema_view(
    get=_collection_schema("listMyAppointmentServices", ManagedAppointmentServiceSerializer),
    post=_write_schema("createMyAppointmentService", ServiceCreate, create=True),
)
class ServiceCollectionView(ManagementCollectionView):
    output = ManagedAppointmentServiceSerializer
    input_dto = ServiceCreate
    command = "service.create"
    create_record = staticmethod(resources.create_service)

    def get_objects(self, actor, parent_id):
        return resources.require_branch_owner(actor, parent_id).services.all()


@extend_schema_view(
    get=_read_schema("getMyAppointmentService", ManagedAppointmentServiceSerializer),
    patch=_write_schema("updateMyAppointmentService", ServiceChanges),
)
class ServiceDetailView(ManagementDetailView):
    output = ManagedAppointmentServiceSerializer
    input_dto = ServiceChanges
    command = "service.update"
    get_object = staticmethod(resources.require_service_owner)
    update_record = staticmethod(resources.update_service)


class ServiceStaffView(APIView):
    @_read_schema("listMyAppointmentServiceStaff", AppointmentServiceStaffOutput)
    def get(self, request, object_id):
        service = resources.require_service_owner(request.user, object_id)
        value = {
            "service_id": service.pk,
            "version": service.version,
            "staff_ids": list(
                service.staff_permissions.order_by("resource_id").values_list(
                    "resource_id", flat=True
                )
            ),
        }
        return versioned_response(AppointmentServiceStaffOutput(value).data, service.version)

    @_write_schema("replaceMyAppointmentServiceStaff", AppointmentServiceStaffInput)
    def put(self, request, object_id):
        values = _values(request, AppointmentServiceStaffInput)
        return _execute(
            request,
            "service.staff.replace",
            resources.replace_staff_permissions,
            values,
            target=object_id,
        )
