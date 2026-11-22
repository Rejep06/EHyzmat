import re
from collections.abc import Mapping

from rest_framework import serializers

from hyzmat.core.errors import DomainError
from hyzmat.geo.http import versioned_response

VERSION_PATTERN = re.compile(r'"(?:0|[1-9][0-9]{0,9})"')


class JobInputSerializer(serializers.Serializer):
    def to_internal_value(self, data):
        if isinstance(data, Mapping) and data.keys() - self.fields.keys():
            raise serializers.ValidationError(
                {"non_field_errors": ["Запрос содержит неизвестные поля."]}
            )
        return super().to_internal_value(data)


class JobCommandReceiptSerializer(serializers.Serializer):
    object_id = serializers.UUIDField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    replayed = serializers.BooleanField(read_only=True)


def job_version(request):
    value = request.headers.get("If-Match")
    if value is None:
        raise DomainError("PRECONDITION_REQUIRED", "Передайте версию в If-Match.", status_code=428)
    if VERSION_PATTERN.fullmatch(value) is None:
        raise DomainError("BAD_REQUEST", "Укажите одну версию в кавычках.")
    return int(value[1:-1])


def job_receipt(result, *, status=200):
    return versioned_response(
        JobCommandReceiptSerializer(result).data, result.version, status=status
    )
