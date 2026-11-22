from rest_framework import serializers

from hyzmat.accounts.phones import normalize_phone

from .models import Action, Role, RoleGrant

TOTP_PATTERN = r"^[0-9]{6}$"


class VerifyMfaSerializer(serializers.Serializer):
    password = serializers.CharField(max_length=256, trim_whitespace=False, write_only=True)
    totp = serializers.RegexField(
        TOTP_PATTERN, min_length=6, max_length=6, trim_whitespace=False, write_only=True
    )


class AdminLoginSerializer(VerifyMfaSerializer):
    phone = serializers.CharField(max_length=40)

    def validate_phone(self, value):
        try:
            return normalize_phone(value)
        except ValueError as exc:
            raise serializers.ValidationError("Некорректный номер телефона.") from exc


class CsrfSerializer(serializers.Serializer):
    csrf_token = serializers.CharField(read_only=True)


class AdminUserSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    locale = serializers.CharField(read_only=True)
    roles = serializers.ListField(child=serializers.ChoiceField(choices=Role), read_only=True)


class AdminLoginResponseSerializer(AdminUserSerializer):
    csrf_token = serializers.CharField(read_only=True)


class GrantCreateSerializer(serializers.Serializer):
    user_id = serializers.UUIDField()
    role = serializers.ChoiceField(choices=[role for role in Role if role != Role.SUPER_ADMIN])
    permissions = serializers.ListField(
        child=serializers.ChoiceField(choices=Action), allow_empty=False, max_length=len(Action)
    )
    region_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    category_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    expires_at = serializers.DateTimeField(required=False, allow_null=True, default=None)
    reason = serializers.CharField(max_length=500)

    def validate_permissions(self, values):
        if len(set(values)) != len(values):
            raise serializers.ValidationError("Полномочия должны быть уникальными.")
        return values


class GrantRevokeSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class GrantSerializer(serializers.ModelSerializer):
    user_id = serializers.UUIDField(read_only=True)
    region_id = serializers.UUIDField(source="scope.region_id", allow_null=True, read_only=True)
    category_id = serializers.UUIDField(source="scope.category_id", allow_null=True, read_only=True)
    permissions = serializers.SerializerMethodField()

    class Meta:
        model = RoleGrant
        fields = (
            "id",
            "user_id",
            "role",
            "permissions",
            "region_id",
            "category_id",
            "reason",
            "starts_at",
            "expires_at",
            "revoked_at",
        )
        read_only_fields = fields

    def get_permissions(self, obj) -> list[str]:
        return sorted(permission.code for permission in obj.permissions.all())


class GrantPageSerializer(serializers.Serializer):
    results = GrantSerializer(many=True, read_only=True)
    next_cursor = serializers.CharField(allow_null=True, read_only=True)
