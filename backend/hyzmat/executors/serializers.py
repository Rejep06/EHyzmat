import re

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from hyzmat.access_control.access_reason import PURPOSES
from hyzmat.catalog.models import CategoryRequirement, PricingModel

from .models import (
    AvailabilitySession,
    ExecutorProfile,
    ExecutorService,
    ServiceSchedule,
    Vehicle,
    VerificationCase,
    VerificationDocument,
    VerificationState,
    VerificationTransition,
)


class ProfileInput(serializers.Serializer):
    display_name = serializers.CharField(max_length=100)
    biography = serializers.CharField(max_length=800, allow_blank=True, default="")
    home_city_id = serializers.UUIDField()

    def validate_display_name(self, value):
        if not any(character.isalpha() for character in value) or re.search(
            r"\d{6,}", re.sub(r"[^\w]", "", value)
        ):
            raise serializers.ValidationError("Введите отображаемое имя без номера телефона.")
        return value


class ProfileOutput(serializers.ModelSerializer):
    home_city_id = serializers.UUIDField()
    identity_verified = serializers.BooleanField()
    first_service_activated_at = serializers.DateTimeField(allow_null=True)

    class Meta:
        model = ExecutorProfile
        fields = (
            "id",
            "display_name",
            "biography",
            "home_city_id",
            "identity_verified",
            "first_service_activated_at",
        )


class PublicServiceOutput(serializers.ModelSerializer):
    category_id = serializers.UUIDField()
    city_id = serializers.UUIDField()
    region_id = serializers.UUIDField(source="city.region_id")
    service_area_id = serializers.UUIDField(allow_null=True)
    available = serializers.BooleanField()
    rating = serializers.FloatField(allow_null=True, default=None)
    review_count = serializers.IntegerField(allow_null=True, default=None)

    class Meta:
        model = ExecutorService
        fields = (
            "id",
            "category_id",
            "region_id",
            "city_id",
            "service_area_id",
            "pricing_model",
            "available",
            "rating",
            "review_count",
        )


class PublicProfileOutput(serializers.ModelSerializer):
    services = PublicServiceOutput(source="public_services", many=True)

    class Meta:
        model = ExecutorProfile
        fields = ("id", "display_name", "services")


class PageInput(serializers.Serializer):
    cursor = serializers.CharField(required=False, max_length=512)
    page_size = serializers.IntegerField(min_value=1, max_value=50, default=20)


class PublicFilters(PageInput):
    category_id = serializers.UUIDField(required=False)
    region_id = serializers.UUIDField(required=False)
    city_id = serializers.UUIDField(required=False)
    service_area_id = serializers.UUIDField(required=False)
    pricing_model = serializers.ChoiceField(choices=PricingModel.choices, required=False)
    available = serializers.BooleanField(required=False)
    min_rating = serializers.FloatField(min_value=1, max_value=5, required=False)
    min_reviews = serializers.IntegerField(min_value=1, required=False)


class PublicProfilesPage(serializers.Serializer):
    results = PublicProfileOutput(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class VehicleCapacityInput(serializers.Serializer):
    passenger_capacity = serializers.IntegerField(min_value=1, max_value=8)
    luggage_capacity = serializers.IntegerField(min_value=0, max_value=20)


class VehicleInput(serializers.Serializer):
    make = serializers.CharField(max_length=60)
    model = serializers.CharField(max_length=60)
    color = serializers.CharField(max_length=40)
    passenger_capacity = serializers.IntegerField(min_value=1, max_value=8, required=False)
    luggage_capacity = serializers.IntegerField(min_value=0, max_value=20, required=False)

    def validate(self, attrs):
        if ("passenger_capacity" in attrs) != ("luggage_capacity" in attrs):
            raise serializers.ValidationError("Укажите вместимость по пассажирам и багажу.")
        return attrs


class VehicleOutput(serializers.ModelSerializer):
    class Meta:
        model = Vehicle
        fields = ("id", "make", "model", "color", "passenger_capacity", "luggage_capacity")


class VehiclesPage(serializers.Serializer):
    results = VehicleOutput(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class ServiceInput(serializers.Serializer):
    category_id = serializers.UUIDField()
    city_id = serializers.UUIDField()
    service_area_id = serializers.UUIDField(allow_null=True, default=None)
    vehicle_id = serializers.UUIDField(allow_null=True, default=None)
    pricing_model = serializers.ChoiceField(choices=PricingModel.choices)


class ServiceOutput(serializers.ModelSerializer):
    category_id = serializers.UUIDField()
    city_id = serializers.UUIDField()
    service_area_id = serializers.UUIDField(allow_null=True)
    vehicle_id = serializers.UUIDField(allow_null=True)
    approved_case_id = serializers.UUIDField(allow_null=True)
    eligible = serializers.BooleanField()

    class Meta:
        model = ExecutorService
        fields = (
            "id",
            "category_id",
            "city_id",
            "service_area_id",
            "vehicle_id",
            "pricing_model",
            "approved_case_id",
            "is_active",
            "eligible",
        )


class ServicesPage(serializers.Serializer):
    results = ServiceOutput(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class ActivationInput(serializers.Serializer):
    is_active = serializers.BooleanField()


class ExecutorAvailabilityInput(serializers.Serializer):
    service_id = serializers.UUIDField()
    available = serializers.BooleanField()


class AvailabilityOutput(serializers.ModelSerializer):
    service_id = serializers.UUIDField()

    class Meta:
        model = AvailabilitySession
        fields = ("id", "service_id", "starts_at", "expires_at")


class AvailabilityPage(serializers.Serializer):
    results = AvailabilityOutput(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class ScheduleWindow(serializers.ModelSerializer):
    weekday = serializers.IntegerField(min_value=0, max_value=6)

    class Meta:
        model = ServiceSchedule
        fields = ("weekday", "starts_at", "ends_at")

    def validate(self, attrs):
        if attrs["starts_at"] >= attrs["ends_at"]:
            raise serializers.ValidationError("Укажите начало раньше окончания.")
        return attrs


class ScheduleInput(serializers.Serializer):
    windows = ScheduleWindow(many=True, max_length=28)


class ScheduleOutput(serializers.Serializer):
    time_zone = serializers.CharField()
    windows = ScheduleWindow(many=True)


class VerificationCreateInput(serializers.Serializer):
    service_id = serializers.UUIDField(allow_null=True, default=None)


class VerificationOutput(serializers.ModelSerializer):
    service_id = serializers.UUIDField(allow_null=True)
    region_id = serializers.UUIDField()
    category_id = serializers.UUIDField(allow_null=True)
    profile_id = serializers.UUIDField()

    class Meta:
        model = VerificationCase
        fields = (
            "id",
            "profile_id",
            "service_id",
            "region_id",
            "category_id",
            "kind",
            "state",
            "version",
            "reason",
            "identity_valid_until",
            "created_at",
            "updated_at",
        )


class VerificationPage(serializers.Serializer):
    results = VerificationOutput(many=True)
    next_cursor = serializers.CharField(allow_null=True)


@extend_schema_field(OpenApiTypes.BINARY)
class DocumentUploadField(serializers.FileField):
    pass


class DocumentInput(serializers.Serializer):
    requirement_id = serializers.UUIDField(allow_null=True, default=None)
    file = DocumentUploadField()


class DocumentOutput(serializers.ModelSerializer):
    requirement_id = serializers.UUIDField(allow_null=True)

    class Meta:
        model = VerificationDocument
        fields = ("id", "requirement_id", "content_type", "size_bytes", "created_at")


class RequirementOutput(serializers.ModelSerializer):
    class Meta:
        model = CategoryRequirement
        fields = ("id", "code", "kind", "name_ru", "name_tk", "is_required")


class VerificationDetails(VerificationOutput):
    documents = DocumentOutput(many=True)
    requirements = RequirementOutput(source="active_requirements", many=True)
    vehicle = VehicleOutput(source="service.vehicle", read_only=True, allow_null=True)

    class Meta(VerificationOutput.Meta):
        fields = (*VerificationOutput.Meta.fields, "documents", "requirements", "vehicle")


class TransitionOutput(serializers.ModelSerializer):
    class Meta:
        model = VerificationTransition
        fields = ("version", "state", "reason", "command", "occurred_at")


class TransitionPage(serializers.Serializer):
    results = TransitionOutput(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class CaseCommandOutput(serializers.Serializer):
    id = serializers.UUIDField()
    state = serializers.ChoiceField(choices=VerificationState.choices)
    version = serializers.IntegerField(min_value=1)


class ProofInput(serializers.Serializer):
    document_id = serializers.UUIDField()
    valid_until = serializers.DateTimeField(allow_null=True)


class DecisionInput(serializers.Serializer):
    decision = serializers.ChoiceField(
        choices=(
            VerificationState.APPROVED,
            VerificationState.REJECTED,
            VerificationState.NEEDS_INFORMATION,
        )
    )
    reason = serializers.CharField(max_length=800)
    proofs = ProofInput(many=True, default=list, max_length=10)

    def validate(self, attrs):
        if attrs["proofs"] and attrs["decision"] != VerificationState.APPROVED:
            raise serializers.ValidationError("Подтверждения указываются только при одобрении.")
        return attrs


class AdminVerificationFilters(PageInput):
    state = serializers.ChoiceField(choices=VerificationState.choices, required=False)
    region_id = serializers.UUIDField(required=False)
    category_id = serializers.UUIDField(required=False)
    submitted_since = serializers.DateTimeField(required=False)
    submitted_before = serializers.DateTimeField(required=False)
    overdue = serializers.BooleanField(
        required=False, help_text="Cases without an approved review deadline are never overdue."
    )
    sort = serializers.ChoiceField(choices=("id", "submitted_at"), required=False)

    def validate(self, attrs):
        if (
            "submitted_since" in attrs
            and "submitted_before" in attrs
            and attrs["submitted_since"] >= attrs["submitted_before"]
        ):
            raise serializers.ValidationError({"submitted_before": "Укажите более позднюю дату."})
        return attrs


class AdminVerificationOutput(VerificationOutput):
    submitted_at = serializers.DateTimeField(allow_null=True, read_only=True)
    review_due_at = serializers.DateTimeField(allow_null=True, read_only=True)
    assigned_to_me = serializers.BooleanField(read_only=True)

    class Meta(VerificationOutput.Meta):
        fields = (
            *VerificationOutput.Meta.fields,
            "submitted_at",
            "review_due_at",
            "assigned_to_me",
        )


class AdminVerificationPage(serializers.Serializer):
    results = AdminVerificationOutput(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class ReviewAction(serializers.Serializer):
    command = serializers.ChoiceField(choices=("START", "DECIDE", "REASSIGN"))
    allowed = serializers.BooleanField()
    unavailable_reason = serializers.ChoiceField(
        choices=("WRONG_STATE", "NOT_ASSIGNED", "REVIEWER_ACTIVE"), allow_null=True
    )
    requires_recent_mfa = serializers.BooleanField()


class AdminVerificationDetails(VerificationDetails):
    documents = serializers.SerializerMethodField()
    submitted_at = serializers.DateTimeField(allow_null=True, read_only=True)
    review_due_at = serializers.DateTimeField(allow_null=True, read_only=True)
    assigned_to_me = serializers.BooleanField(read_only=True)
    available_actions = ReviewAction(many=True, read_only=True)
    admission_verified = serializers.BooleanField(
        read_only=True, help_text="Current identity or qualification independently of this case."
    )

    class Meta(VerificationDetails.Meta):
        fields = (
            *VerificationDetails.Meta.fields,
            "submitted_at",
            "review_due_at",
            "assigned_to_me",
            "available_actions",
            "admission_verified",
        )

    @extend_schema_field(DocumentOutput(many=True))
    def get_documents(self, obj):
        if not self.context["disclose_documents"]:
            return []
        return DocumentOutput(obj.documents.all(), many=True).data


class AdminVerificationTransition(serializers.ModelSerializer):
    staff_actor_id = serializers.UUIDField(allow_null=True, read_only=True)

    class Meta:
        model = VerificationTransition
        fields = ("version", "state", "command", "occurred_at", "staff_actor_id")


class AdminVerificationHistoryPage(serializers.Serializer):
    results = AdminVerificationTransition(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class VerificationReceiptInput(serializers.Serializer):
    idempotency_key = serializers.RegexField(r"^[A-Za-z0-9._~-]{1,128}\Z")


class VerificationReceiptOutput(CaseCommandOutput):
    command = serializers.ChoiceField(choices=("start", "decide", "reassign"))
    outcome = serializers.ChoiceField(choices=("ACCEPTED",))
    accepted_at = serializers.DateTimeField()
    expires_at = serializers.DateTimeField()


class AccessReasonInput(serializers.Serializer):
    reason = serializers.CharField(max_length=400)


class KycDocumentAccessInput(AccessReasonInput):
    purpose = serializers.ChoiceField(choices=PURPOSES, required=False)
