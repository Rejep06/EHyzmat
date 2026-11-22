from collections.abc import Mapping

from django.utils import timezone
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from . import remedial
from .models import RemedialVisit, Review, ReviewTextState


class ReputationInput(serializers.Serializer):
    def to_internal_value(self, data):
        if isinstance(data, Mapping) and data.keys() - self.fields.keys():
            raise serializers.ValidationError(
                {"non_field_errors": ["Запрос содержит неизвестные поля."]}
            )
        return super().to_internal_value(data)


class ReputationReceipt(serializers.Serializer):
    object_id = serializers.UUIDField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    replayed = serializers.BooleanField(read_only=True)


class ReviewInput(ReputationInput):
    order_id = serializers.UUIDField()
    score = serializers.IntegerField(min_value=1, max_value=5)
    text = serializers.CharField(max_length=2000, allow_blank=True, default="")


class PrivateReview(serializers.ModelSerializer):
    order_id = serializers.UUIDField(read_only=True)
    category_id = serializers.UUIDField(read_only=True)

    class Meta:
        model = Review
        fields = (
            "id",
            "order_id",
            "category_id",
            "target_role",
            "score",
            "text",
            "text_state",
            "rating_included",
            "version",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class PrivateReviewPage(serializers.Serializer):
    results = PrivateReview(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class PublicReview(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    category_id = serializers.UUIDField(read_only=True)
    score = serializers.IntegerField(min_value=1, max_value=5, read_only=True)
    text = serializers.SerializerMethodField()
    created_on = serializers.SerializerMethodField()

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_text(self, obj):
        return obj.text if obj.text_state == ReviewTextState.PUBLISHED else None

    @extend_schema_field(serializers.DateField())
    def get_created_on(self, obj):
        return timezone.localdate(obj.created_at).isoformat()


class PublicReviewPage(serializers.Serializer):
    results = PublicReview(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class PublicReviewQuery(serializers.Serializer):
    category_id = serializers.UUIDField(required=False)


class ReviewModerationInput(ReputationInput):
    text_state = serializers.ChoiceField(
        choices=(ReviewTextState.NO_TEXT, ReviewTextState.PUBLISHED, ReviewTextState.HIDDEN)
    )
    rating_included = serializers.BooleanField()
    reason = serializers.CharField(max_length=500)


class StaffReview(PrivateReview):
    author_id = serializers.UUIDField(read_only=True)
    target_id = serializers.UUIDField(read_only=True)
    region_id = serializers.UUIDField(source="order.city.region_id", read_only=True)

    class Meta(PrivateReview.Meta):
        fields = (*PrivateReview.Meta.fields, "author_id", "target_id", "region_id")
        read_only_fields = fields


class StaffReviewPage(serializers.Serializer):
    results = StaffReview(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class StaffReviewQuery(serializers.Serializer):
    text_state = serializers.ChoiceField(choices=ReviewTextState.choices, required=False)
    category_id = serializers.UUIDField(required=False)


class RemedialProposalInput(ReputationInput):
    complaint_id = serializers.UUIDField()
    scope = serializers.CharField(max_length=1000)
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()


class RemedialTransitionInput(ReputationInput):
    action = serializers.ChoiceField(choices=tuple(remedial.TRANSITIONS))


class RemedialVisitDetail(serializers.ModelSerializer):
    order_id = serializers.UUIDField(read_only=True)
    complaint_id = serializers.UUIDField(read_only=True)
    additional_charge_minor = serializers.IntegerField(min_value=0, max_value=0, read_only=True)
    available_actions = serializers.SerializerMethodField()
    safety_hold = serializers.SerializerMethodField(
        help_text="A scheduled visit should not proceed while a safety hold is active."
    )

    @extend_schema_field(
        serializers.ListField(child=serializers.ChoiceField(choices=tuple(remedial.TRANSITIONS)))
    )
    def get_available_actions(self, obj):
        return remedial.advertised_actions(obj, self.context["request"].user)

    def get_safety_hold(self, obj) -> bool:
        return remedial.on_safety_hold(obj)

    class Meta:
        model = RemedialVisit
        fields = (
            "id",
            "order_id",
            "complaint_id",
            "scope",
            "starts_at",
            "ends_at",
            "status",
            "version",
            "additional_charge_minor",
            "accepted_at",
            "resolved_at",
            "available_actions",
            "safety_hold",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class RemedialVisitPage(serializers.Serializer):
    results = RemedialVisitDetail(many=True)
    next_cursor = serializers.CharField(allow_null=True)
