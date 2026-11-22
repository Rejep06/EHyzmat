from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from .application_models import JobApplicationActorRole, JobApplicationStatus
from .applications import can_read_resume_snapshot
from .http import JobInputSerializer
from .resume_serializers import ResumeSnapshotSerializer


class JobApplicationCreateSerializer(JobInputSerializer):
    resume_version = serializers.IntegerField(min_value=1, max_value=2**31 - 1)
    cover_letter = serializers.CharField(max_length=1000, allow_blank=True, default="")


class JobApplicationStatusInputSerializer(JobInputSerializer):
    status = serializers.ChoiceField(choices=JobApplicationStatus.choices)


class JobApplicationFilterSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=JobApplicationStatus.choices, required=False)


class JobApplicationSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    vacancy_id = serializers.UUIDField(read_only=True)
    vacancy_revision = serializers.IntegerField(source="vacancy_revision.revision", read_only=True)
    vacancy_title = serializers.CharField(source="vacancy_revision.snapshot.title", read_only=True)
    conversation_id = serializers.UUIDField(source="job_conversation.pk", read_only=True)
    status = serializers.ChoiceField(choices=JobApplicationStatus.choices, read_only=True)
    version = serializers.IntegerField(read_only=True)
    cover_letter = serializers.CharField(read_only=True, allow_blank=True, allow_null=True)
    resume = ResumeSnapshotSerializer(source="resume_version", read_only=True, allow_null=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)
    viewer_role = serializers.SerializerMethodField()

    @extend_schema_field(serializers.ChoiceField(choices=JobApplicationActorRole.choices))
    def get_viewer_role(self, obj):
        if obj.candidate_id == self.context["request"].user.pk:
            return JobApplicationActorRole.CANDIDATE
        return JobApplicationActorRole.EMPLOYER

    def to_representation(self, instance):
        result = super().to_representation(instance)
        if not can_read_resume_snapshot(instance, self.context["request"].user):
            result["cover_letter"] = None
            result["resume"] = None
        return result


class JobApplicationPageSerializer(serializers.Serializer):
    results = JobApplicationSerializer(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)


class JobApplicationStatusEventSerializer(serializers.Serializer):
    previous_status = serializers.ChoiceField(
        choices=JobApplicationStatus.choices, read_only=True, allow_null=True
    )
    status = serializers.ChoiceField(choices=JobApplicationStatus.choices, read_only=True)
    version = serializers.IntegerField(read_only=True)
    actor_role = serializers.ChoiceField(choices=JobApplicationActorRole.choices, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)


class JobApplicationHistorySerializer(serializers.Serializer):
    results = JobApplicationStatusEventSerializer(many=True, read_only=True)
