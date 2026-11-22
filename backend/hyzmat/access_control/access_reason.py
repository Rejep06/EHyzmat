from rest_framework import serializers

from hyzmat.core.errors import DomainError

PURPOSES = ("CASE_REVIEW", "APPEAL_REVIEW", "SAFETY_REVIEW", "COMPLIANCE_REVIEW")


class AccessPurposeSerializer(serializers.Serializer):
    purpose = serializers.ChoiceField(choices=PURPOSES)
    reason = serializers.CharField(max_length=500)


def get_access_reason(request):
    """Accept a Unicode reason in a read-only POST or the legacy GET header."""
    if request.method == "POST":
        return parse_access_purpose(request)["reason"]
    reason = request.headers.get("X-Access-Reason", "").strip()
    if not reason or len(reason) > 500 or "\x00" in reason:
        raise DomainError("BAD_REQUEST", "Укажите основание доступа до 500 символов.")
    return reason


def parse_access_purpose(request, serializer_class=AccessPurposeSerializer):
    serializer = serializer_class(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    request.access_purpose = data["purpose"]
    return data
