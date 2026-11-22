from datetime import datetime, timedelta

from rest_framework import serializers

from .models import Appeal, Restriction, Sanction
from .sanction_policy import MAX_APPEAL_DAYS


class RestrictionIssueSerializer(serializers.Serializer):
    case_id = serializers.UUIDField()
    evidence_id = serializers.UUIDField()
    sanction = serializers.ChoiceField(choices=Sanction)
    expires_at = serializers.DateTimeField(required=False, allow_null=True, default=None)
    reason = serializers.CharField(
        max_length=500, help_text="Reason shown to the affected user. Keep personal evidence out."
    )


class RestrictionRevokeSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class RestrictionSerializer(serializers.ModelSerializer):
    region_id = serializers.UUIDField(source="scope.region_id", allow_null=True, read_only=True)
    category_id = serializers.UUIDField(source="scope.category_id", allow_null=True, read_only=True)
    appeal_deadline_at = serializers.SerializerMethodField()

    def get_appeal_deadline_at(self, restriction) -> datetime:
        return restriction.starts_at + timedelta(days=MAX_APPEAL_DAYS)

    class Meta:
        model = Restriction
        fields = (
            "id",
            "sanction",
            "region_id",
            "category_id",
            "jobs_scope",
            "reason",
            "starts_at",
            "expires_at",
            "revoked_at",
            "appeal_deadline_at",
            "version",
        )
        read_only_fields = fields


class AdminRestrictionSerializer(RestrictionSerializer):
    user_id = serializers.UUIDField(read_only=True)
    issued_by_id = serializers.UUIDField(read_only=True)
    revoked_by_id = serializers.UUIDField(allow_null=True, read_only=True)
    case_id = serializers.UUIDField(read_only=True)

    class Meta(RestrictionSerializer.Meta):
        fields = (
            *RestrictionSerializer.Meta.fields,
            "user_id",
            "issued_by_id",
            "revoked_by_id",
            "case_id",
        )
        read_only_fields = fields


class RestrictionPageSerializer(serializers.Serializer):
    results = RestrictionSerializer(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class AdminRestrictionPageSerializer(RestrictionPageSerializer):
    results = AdminRestrictionSerializer(many=True, read_only=True)


class RestrictionAppealSubmitSerializer(serializers.Serializer):
    statement = serializers.CharField(max_length=3000)


class RestrictionAppealDecisionSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(choices=Appeal.Decision)
    reason = serializers.CharField(
        max_length=500,
        help_text="Audited reason. On a final decision it is shown to the appellant.",
    )


class RestrictionAppealSerializer(serializers.ModelSerializer):
    restriction_id = serializers.UUIDField(read_only=True)

    class Meta:
        model = Appeal
        fields = (
            "id",
            "restriction_id",
            "statement",
            "status",
            "decision_reason",
            "decided_at",
            "created_at",
            "version",
        )
        read_only_fields = fields


class AdminRestrictionAppealItemSerializer(RestrictionAppealSerializer):
    reviewer_id = serializers.UUIDField(read_only=True, allow_null=True)
    submitted_by_id = serializers.UUIDField(read_only=True)

    class Meta(RestrictionAppealSerializer.Meta):
        fields = (
            "id",
            "restriction_id",
            "status",
            "decided_at",
            "created_at",
            "version",
            "reviewer_id",
            "submitted_by_id",
        )
        read_only_fields = fields


class AdminRestrictionAppealSerializer(AdminRestrictionAppealItemSerializer):
    case_id = serializers.UUIDField(source="restriction.case_id", read_only=True)
    evidence_id = serializers.UUIDField(source="restriction.evidence_id", read_only=True)

    class Meta(AdminRestrictionAppealItemSerializer.Meta):
        fields = (
            *AdminRestrictionAppealItemSerializer.Meta.fields,
            "statement",
            "decision_reason",
            "case_id",
            "evidence_id",
        )
        read_only_fields = fields


class RestrictionAppealPageSerializer(serializers.Serializer):
    results = RestrictionAppealSerializer(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class AdminRestrictionAppealPageSerializer(RestrictionAppealPageSerializer):
    results = AdminRestrictionAppealItemSerializer(many=True, read_only=True)
