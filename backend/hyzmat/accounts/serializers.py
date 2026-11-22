from rest_framework import serializers

from .models import User
from .phones import normalize_phone


class PhoneField(serializers.CharField):
    def __init__(self, **kwargs):
        super().__init__(max_length=64, **kwargs)

    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        try:
            return normalize_phone(value)
        except ValueError:
            self.fail("invalid")


class OtpRequestSerializer(serializers.Serializer):
    phone = PhoneField()
    device_id = serializers.UUIDField()


class OtpVerifySerializer(serializers.Serializer):
    challenge_id = serializers.UUIDField()
    device_id = serializers.UUIDField()
    code = serializers.RegexField(
        r"^[0-9]{6}$", min_length=6, max_length=6, write_only=True, trim_whitespace=False
    )
    locale = serializers.ChoiceField(choices=User.Locale, default=User.Locale.RU)


class RefreshSerializer(serializers.Serializer):
    device_id = serializers.UUIDField()
    refresh_token = serializers.RegexField(
        r"^[A-Za-z0-9_-]{43}$",
        min_length=43,
        max_length=43,
        write_only=True,
        trim_whitespace=False,
    )


class IssuedChallengeSerializer(serializers.Serializer):
    challenge_id = serializers.UUIDField(read_only=True)
    expires_in = serializers.IntegerField(min_value=0, read_only=True)
    resend_after = serializers.IntegerField(min_value=0, read_only=True)


class SessionTokensSerializer(serializers.Serializer):
    session_id = serializers.UUIDField(read_only=True)
    access_token = serializers.CharField(read_only=True)
    refresh_token = serializers.CharField(read_only=True)
    access_expires_in = serializers.IntegerField(min_value=0, read_only=True)
    token_type = serializers.ChoiceField(choices=["Bearer"], read_only=True)


class MeSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    phone = serializers.CharField(read_only=True)
    phone_verified_at = serializers.DateTimeField(read_only=True, allow_null=True)
    locale = serializers.ChoiceField(choices=User.Locale, read_only=True)
    status = serializers.ChoiceField(choices=User.Status, read_only=True)


class MeUpdateSerializer(serializers.Serializer):
    locale = serializers.ChoiceField(choices=User.Locale)


class DeviceSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    installation_id = serializers.UUIDField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    last_seen_at = serializers.DateTimeField(read_only=True)
    revoked_at = serializers.DateTimeField(allow_null=True, read_only=True)


class DevicePageSerializer(serializers.Serializer):
    results = DeviceSerializer(many=True, read_only=True)
    next_cursor = serializers.CharField(read_only=True, allow_null=True)


class PhoneChangeRequestSerializer(serializers.Serializer):
    phone = PhoneField()


class PhoneChangeResponseSerializer(serializers.Serializer):
    change_id = serializers.UUIDField(read_only=True)
    current = IssuedChallengeSerializer(read_only=True)
    new = IssuedChallengeSerializer(read_only=True)


class PhoneChangeVerifySerializer(serializers.Serializer):
    change_id = serializers.UUIDField()
    current_code = serializers.RegexField(
        r"^[0-9]{6}$", min_length=6, max_length=6, write_only=True, trim_whitespace=False
    )
    new_code = serializers.RegexField(
        r"^[0-9]{6}$", min_length=6, max_length=6, write_only=True, trim_whitespace=False
    )
