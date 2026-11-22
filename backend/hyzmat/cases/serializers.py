from collections.abc import Mapping

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from hyzmat.access_control.access_reason import AccessPurposeSerializer
from hyzmat.access_control.models import Sanction
from hyzmat.reputation.models import VisitState
from hyzmat.reputation.remedial import on_safety_hold

from . import services
from .models import (
    CaseAppealStatus,
    CaseCommandType,
    CasePriority,
    CaseReason,
    CaseStatus,
    CaseTarget,
    ResolutionStatus,
)


class CaseInputSerializer(serializers.Serializer):
    def to_internal_value(self, data):
        if isinstance(data, Mapping) and data.keys() - self.fields.keys():
            raise serializers.ValidationError(
                {"non_field_errors": ["Запрос содержит неизвестные поля."]}
            )
        return super().to_internal_value(data)


class ComplaintCreateSerializer(CaseInputSerializer):
    target_type = serializers.ChoiceField(choices=CaseTarget)
    target_id = serializers.UUIDField()
    region_id = serializers.UUIDField(required=False)
    reason = serializers.ChoiceField(choices=CaseReason)
    priority = serializers.ChoiceField(choices=CasePriority, default=CasePriority.STANDARD)
    description = serializers.CharField(max_length=4000)
    desired_resolution = serializers.CharField(max_length=1000)


class ComplaintReceiptSerializer(serializers.Serializer):
    complaint_id = serializers.UUIDField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    replayed = serializers.BooleanField(read_only=True)


class ComplaintSummarySerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    target_type = serializers.ChoiceField(choices=CaseTarget, read_only=True)
    region_id = serializers.UUIDField(allow_null=True, read_only=True)
    category_id = serializers.UUIDField(allow_null=True, read_only=True)
    order_id = serializers.UUIDField(allow_null=True, read_only=True)
    vacancy_id = serializers.UUIDField(allow_null=True, read_only=True)
    application_id = serializers.UUIDField(allow_null=True, read_only=True)
    reason = serializers.ChoiceField(choices=CaseReason, read_only=True)
    priority = serializers.ChoiceField(choices=CasePriority, read_only=True)
    status = serializers.ChoiceField(source="dispute.status", choices=CaseStatus, read_only=True)
    version = serializers.IntegerField(source="dispute.version", read_only=True)
    deadline_at = serializers.DateTimeField(source="dispute.deadline_at", read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(source="dispute.updated_at", read_only=True)


class ComplaintPageSerializer(serializers.Serializer):
    results = ComplaintSummarySerializer(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class CaseParticipantActionSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=CaseStatus, read_only=True)
    version = serializers.IntegerField(read_only=True)
    participant_note = serializers.CharField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)


class CasePrivateStatementSerializer(serializers.Serializer):
    body = serializers.CharField(read_only=True)
    created_at = serializers.DateTimeField(source="action.created_at", read_only=True)
    version = serializers.IntegerField(source="action.version", read_only=True)


class CaseResolutionOfferSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    status = serializers.ChoiceField(choices=ResolutionStatus, read_only=True)
    participant_note = serializers.CharField(source="action.participant_note", read_only=True)
    created_at = serializers.DateTimeField(source="action.created_at", read_only=True)
    responded_at = serializers.DateTimeField(allow_null=True, read_only=True)


class CaseAppealSummarySerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    status = serializers.ChoiceField(choices=CaseAppealStatus, read_only=True)
    created_at = serializers.DateTimeField(source="action.created_at", read_only=True)
    decided_at = serializers.DateTimeField(allow_null=True, read_only=True)


class CaseAppealSerializer(CaseAppealSummarySerializer):
    statement = serializers.CharField(read_only=True)


class ComplaintDetailSerializer(ComplaintSummarySerializer):
    description = serializers.SerializerMethodField()
    desired_resolution = serializers.SerializerMethodField()
    available_actions = serializers.SerializerMethodField()
    resolution_offer = serializers.SerializerMethodField()
    appeal = serializers.SerializerMethodField()

    def get_description(self, obj) -> str | None:
        return obj.description if obj.reporter_id == self.context["request"].user.pk else None

    def get_desired_resolution(self, obj) -> str | None:
        return (
            obj.desired_resolution if obj.reporter_id == self.context["request"].user.pk else None
        )

    @extend_schema_field(
        serializers.ListField(
            child=serializers.ChoiceField(choices=("statement", "respond-resolution", "appeal"))
        )
    )
    def get_available_actions(self, obj):
        dispute = obj.dispute
        actions = []
        if dispute.status in services.STATEMENT_STATUSES:
            actions.append("statement")
        if (
            dispute.status == CaseStatus.RESOLUTION_PROPOSED
            and obj.reporter_id == self.context["request"].user.pk
        ):
            actions.append("respond-resolution")
        if services.may_appeal(dispute):
            actions.append("appeal")
        return actions

    @extend_schema_field(CaseResolutionOfferSerializer(allow_null=True))
    def get_resolution_offer(self, obj):
        offer = services.latest_offer(obj.dispute)
        if offer is None or (
            obj.reporter_id != self.context["request"].user.pk
            and offer.action.created_at < obj.dispute.respondent_visible_at
        ):
            return None
        return CaseResolutionOfferSerializer(offer).data

    @extend_schema_field(CaseAppealSummarySerializer(allow_null=True))
    def get_appeal(self, obj):
        return (
            CaseAppealSummarySerializer(obj.dispute.appeal).data
            if hasattr(obj.dispute, "appeal")
            else None
        )


class CaseParticipantHistorySerializer(serializers.Serializer):
    results = CaseParticipantActionSerializer(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class CaseStatementPageSerializer(serializers.Serializer):
    results = CasePrivateStatementSerializer(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class CaseStatementInputSerializer(CaseInputSerializer):
    body = serializers.CharField(max_length=4000)


class CaseResolutionResponseSerializer(CaseInputSerializer):
    accept = serializers.BooleanField()


class CaseAppealInputSerializer(CaseInputSerializer):
    statement = serializers.CharField(max_length=4000)


class AdminComplaintSummarySerializer(ComplaintSummarySerializer):
    assigned_to_id = serializers.UUIDField(
        source="dispute.assigned_to_id", allow_null=True, read_only=True
    )


class AdminComplaintPageSerializer(serializers.Serializer):
    results = AdminComplaintSummarySerializer(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class SubmittedCaseHistoryItemSerializer(serializers.Serializer):
    type = serializers.CharField(read_only=True)
    status = serializers.CharField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    occurred_at = serializers.DateTimeField(read_only=True)


class SubmittedCaseContextSerializer(serializers.Serializer):
    captured_at = serializers.DateTimeField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    status = serializers.CharField(read_only=True)
    publication_revision = serializers.IntegerField(read_only=True)
    history = SubmittedCaseHistoryItemSerializer(many=True, read_only=True)


class AdminComplaintDetailSerializer(AdminComplaintSummarySerializer):
    reporter_id = serializers.UUIDField(read_only=True)
    reported_user_id = serializers.UUIDField(allow_null=True, read_only=True)
    description = serializers.CharField(read_only=True)
    desired_resolution = serializers.CharField(read_only=True)
    submitted_context = SubmittedCaseContextSerializer(source="dispute.context", read_only=True)
    respondent_visible_at = serializers.DateTimeField(
        source="dispute.respondent_visible_at", allow_null=True, read_only=True
    )
    resolution_offer = serializers.SerializerMethodField()
    appeal = CaseAppealSerializer(source="dispute.appeal", allow_null=True, read_only=True)

    @extend_schema_field(CaseResolutionOfferSerializer(allow_null=True))
    def get_resolution_offer(self, obj):
        offer = services.latest_offer(obj.dispute)
        return CaseResolutionOfferSerializer(offer).data if offer else None


class AdminCaseHistorySerializer(CaseParticipantActionSerializer):
    kind = serializers.CharField(read_only=True)
    actor_id = serializers.UUIDField(read_only=True)
    reason = serializers.CharField(read_only=True)
    statement = serializers.SerializerMethodField()

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_statement(self, obj):
        return (
            obj.statement.body
            if self.context.get("show_statements") and hasattr(obj, "statement")
            else None
        )


class AdminCaseHistoryPageSerializer(serializers.Serializer):
    results = AdminCaseHistorySerializer(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class AdminCaseFilterSerializer(serializers.Serializer):
    target_type = serializers.ChoiceField(choices=CaseTarget, required=False)
    priority = serializers.ChoiceField(choices=CasePriority, required=False)
    status = serializers.ChoiceField(choices=CaseStatus, required=False)
    region_id = serializers.UUIDField(required=False)
    category_id = serializers.UUIDField(required=False)
    due_before = serializers.DateTimeField(required=False)
    assigned_to_me = serializers.BooleanField(
        required=False,
        help_text=(
            "Omitted: all visible cases; true: assigned to me; "
            "false: unassigned or assigned to someone else."
        ),
    )


class ComplaintActionAvailabilitySerializer(serializers.Serializer):
    command = serializers.ChoiceField(choices=CaseCommandType)
    allowed = serializers.BooleanField()
    unavailable_reason = serializers.ChoiceField(
        choices=("WRONG_STATE", "NOT_ASSIGNED", "FORBIDDEN_SCOPE", "CONFLICT_OF_INTEREST"),
        allow_null=True,
    )
    requires_recent_mfa = serializers.BooleanField()


class AdminComplaintActionStateSerializer(serializers.Serializer):
    version = serializers.IntegerField()
    assigned_to_me = serializers.BooleanField()
    available_actions = ComplaintActionAvailabilitySerializer(many=True)


class AdminComplaintCandidateSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)


class AdminComplaintCandidatePageSerializer(serializers.Serializer):
    results = AdminComplaintCandidateSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class AdminComplaintStatementSerializer(CasePrivateStatementSerializer):
    side = serializers.ChoiceField(choices=("REPORTER", "RESPONDENT"), read_only=True)


class AdminComplaintStatementPageSerializer(serializers.Serializer):
    results = AdminComplaintStatementSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class AdminRemedialVisitSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    accepted_at = serializers.DateTimeField(read_only=True)
    starts_at = serializers.DateTimeField(read_only=True)
    ends_at = serializers.DateTimeField(read_only=True)
    status = serializers.ChoiceField(choices=VisitState, read_only=True)
    safety_hold = serializers.SerializerMethodField()

    def get_safety_hold(self, obj) -> bool:
        return on_safety_hold(obj)


class AdminRemedialVisitPageSerializer(serializers.Serializer):
    results = AdminRemedialVisitSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class AdminRestrictionPreviewInput(AccessPurposeSerializer):
    sanction = serializers.ChoiceField(choices=Sanction)
    expires_at = serializers.DateTimeField(required=False, allow_null=True)


class WorkflowImpactSerializer(serializers.Serializer):
    workflow = serializers.CharField()
    active_orders = serializers.IntegerField(allow_null=True)


class AdminRestrictionPreviewSerializer(serializers.Serializer):
    sanction = serializers.ChoiceField(choices=Sanction)
    as_of = serializers.DateTimeField()
    expires_at = serializers.DateTimeField(allow_null=True)
    appeal_deadline_at = serializers.DateTimeField()
    required_evidence = serializers.BooleanField()
    affected_workflows = WorkflowImpactSerializer(many=True)
    allowed_actions = serializers.ListField(child=serializers.CharField())
    blocked_actions = serializers.ListField(child=serializers.CharField())


class AdminCaseActionInputSerializer(CaseInputSerializer):
    command = serializers.ChoiceField(choices=CaseCommandType)
    reason = serializers.CharField(max_length=500)
    assignee_id = serializers.UUIDField(required=False)
    participant_note = serializers.CharField(max_length=1000, required=False)
    invite_respondent = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs):
        command = attrs["command"]
        participant_commands = {
            CaseCommandType.REQUEST_STATEMENTS,
            CaseCommandType.PROPOSE_RESOLUTION,
            CaseCommandType.RESOLVE,
            CaseCommandType.REJECT,
        }
        if "assignee_id" in attrs and command not in {
            CaseCommandType.ASSIGN,
            CaseCommandType.REASSIGN,
        }:
            raise serializers.ValidationError({"assignee_id": "Недопустимое назначение."})
        if ("participant_note" in attrs) != (command in participant_commands):
            raise serializers.ValidationError(
                {"participant_note": "Укажите сообщение для сторон только для этого действия."}
            )
        if attrs["invite_respondent"] and command not in {
            CaseCommandType.REQUEST_STATEMENTS,
            CaseCommandType.PROPOSE_RESOLUTION,
        }:
            raise serializers.ValidationError({"invite_respondent": "Недопустимое приглашение."})
        return attrs
