from collections.abc import Mapping

from rest_framework import serializers

from hyzmat.access_control.access_reason import PURPOSES

from .models import (
    MAX_EVIDENCE_BYTES,
    EvidenceMediaType,
    EvidenceScan,
    EvidenceSource,
    EvidenceStatus,
)


class EvidenceInputSerializer(serializers.Serializer):
    def to_internal_value(self, data):
        if isinstance(data, Mapping) and data.keys() - self.fields.keys():
            raise serializers.ValidationError(
                {"non_field_errors": ["Запрос содержит неизвестные поля."]}
            )
        return super().to_internal_value(data)


class EvidenceInitiateSerializer(EvidenceInputSerializer):
    client_upload_id = serializers.UUIDField()
    content_type = serializers.ChoiceField(choices=EvidenceMediaType)
    size_bytes = serializers.IntegerField(min_value=1, max_value=MAX_EVIDENCE_BYTES)


class EvidenceUploadSerializer(EvidenceInputSerializer):
    file = serializers.FileField()


class EvidenceCaptureMessageSerializer(EvidenceInputSerializer):
    message_id = serializers.UUIDField()


class EvidenceHoldSerializer(EvidenceInputSerializer):
    hold_until = serializers.DateTimeField(allow_null=True)
    purpose = serializers.ChoiceField(choices=PURPOSES, required=False)
    reason = serializers.CharField(max_length=500, required=False)

    def validate(self, attrs):
        if ("purpose" in attrs) != ("reason" in attrs):
            raise serializers.ValidationError("Передайте цель и основание вместе.")
        return attrs


class EvidenceReceiptSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    source = serializers.ChoiceField(choices=EvidenceSource, read_only=True)
    source_message_id = serializers.UUIDField(read_only=True, allow_null=True)
    source_sender_id = serializers.UUIDField(read_only=True, allow_null=True)
    source_sent_at = serializers.DateTimeField(read_only=True, allow_null=True)
    status = serializers.ChoiceField(choices=EvidenceStatus, read_only=True)
    scan_result = serializers.ChoiceField(choices=EvidenceScan, read_only=True, allow_blank=True)
    content_type = serializers.CharField(read_only=True)
    size_bytes = serializers.IntegerField(read_only=True, min_value=1, max_value=MAX_EVIDENCE_BYTES)
    version = serializers.IntegerField(read_only=True)
    upload_expires_at = serializers.DateTimeField(read_only=True, allow_null=True)
    finalized_at = serializers.DateTimeField(read_only=True, allow_null=True)
    created_at = serializers.DateTimeField(read_only=True)


class AdminEvidenceReceiptSerializer(EvidenceReceiptSerializer):
    owner_id = serializers.UUIDField(read_only=True)
    hold_until = serializers.DateTimeField(read_only=True, allow_null=True)


class EvidencePageSerializer(serializers.Serializer):
    results = EvidenceReceiptSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class AdminEvidencePageSerializer(serializers.Serializer):
    results = AdminEvidenceReceiptSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)
