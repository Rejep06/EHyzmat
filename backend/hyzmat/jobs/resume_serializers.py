from rest_framework import serializers

from .http import JobInputSerializer
from .resume_models import (
    MAX_RESUME_EXPERIENCE,
    MAX_RESUME_SKILL,
    MAX_RESUME_SKILLS,
    MAX_RESUME_SUMMARY,
)


class ResumeFileSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    content_type = serializers.CharField(read_only=True)
    size_bytes = serializers.IntegerField(read_only=True)


class ResumeSnapshotSerializer(serializers.Serializer):
    version = serializers.IntegerField(read_only=True)
    summary = serializers.CharField(read_only=True)
    experience = serializers.CharField(read_only=True)
    skills = serializers.ListField(child=serializers.CharField(), read_only=True)
    file = ResumeFileSerializer(allow_null=True, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)


class ResumeReplaceSerializer(JobInputSerializer):
    summary = serializers.CharField(max_length=MAX_RESUME_SUMMARY)
    experience = serializers.CharField(
        max_length=MAX_RESUME_EXPERIENCE, allow_blank=True, default=""
    )
    skills = serializers.ListField(
        child=serializers.CharField(max_length=MAX_RESUME_SKILL), max_length=MAX_RESUME_SKILLS
    )
    file_id = serializers.UUIDField(allow_null=True, default=None)

    def validate_skills(self, skills):
        if len({skill.casefold() for skill in skills}) != len(skills):
            raise serializers.ValidationError("Укажите каждый навык один раз.")
        return skills


class ResumeFileUploadSerializer(JobInputSerializer):
    file = serializers.FileField(max_length=255, help_text="Private UTF-8 text, up to 512 KiB.")
