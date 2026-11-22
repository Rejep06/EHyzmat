from rest_framework import serializers

from .http import JobInputSerializer
from .vacancy_models import (
    MAX_OPENINGS,
    MAX_SALARY_MINOR,
    EmployerKind,
    EmployerStatus,
    EmploymentType,
    PayPeriod,
    VacancyStatus,
    WorkplaceMode,
)


class JobIntegerField(serializers.IntegerField):
    def to_internal_value(self, data):
        if type(data) is not int:
            raise serializers.ValidationError("Передайте целое число.")
        return super().to_internal_value(data)


class VacancyExpiryField(serializers.DateTimeField):
    def to_internal_value(self, data):
        if not isinstance(data, str) or not data.endswith(("Z", "+00:00")):
            raise serializers.ValidationError("Передайте дату и время в UTC.")
        return super().to_internal_value(data)


class EmployerProfileInputSerializer(JobInputSerializer):
    kind = serializers.ChoiceField(choices=EmployerKind.choices)
    display_name = serializers.CharField(min_length=3, max_length=120)
    region_id = serializers.UUIDField()
    city_id = serializers.UUIDField(required=False, allow_null=True)


class VacancySalarySerializer(JobInputSerializer):
    amount_min_minor = JobIntegerField(min_value=0, max_value=MAX_SALARY_MINOR)
    amount_max_minor = JobIntegerField(min_value=0, max_value=MAX_SALARY_MINOR)
    currency = serializers.ChoiceField(choices=("TMT",))
    pay_period = serializers.ChoiceField(choices=PayPeriod.choices)

    def validate(self, attrs):
        if {"amount_min_minor", "amount_max_minor", "currency", "pay_period"} - attrs.keys():
            raise serializers.ValidationError("Передайте все поля зарплаты или null.")
        if attrs["amount_min_minor"] > attrs["amount_max_minor"]:
            raise serializers.ValidationError("Минимальная зарплата выше максимальной.")
        return attrs


class VacancyInputSerializer(JobInputSerializer):
    title = serializers.CharField(min_length=3, max_length=160)
    responsibilities = serializers.CharField(min_length=10, max_length=4000)
    required_skills = serializers.ListField(
        child=serializers.CharField(max_length=100), max_length=30, required=False
    )
    preferred_skills = serializers.ListField(
        child=serializers.CharField(max_length=100), max_length=30, required=False
    )
    workplace_mode = serializers.ChoiceField(choices=WorkplaceMode.choices)
    employment_type = serializers.ChoiceField(choices=EmploymentType.choices)
    schedule = serializers.CharField(min_length=3, max_length=500)
    experience = serializers.CharField(max_length=500, required=False, allow_blank=True)
    conditions = serializers.CharField(min_length=10, max_length=4000)
    salary = VacancySalarySerializer(required=False, allow_null=True)
    openings = JobIntegerField(min_value=1, max_value=MAX_OPENINGS, required=False, allow_null=True)
    city_id = serializers.UUIDField(required=False, allow_null=True)
    expires_at = VacancyExpiryField(help_text="UTC deadline, no more than 180 days ahead.")

    @staticmethod
    def _unique_skills(skills):
        if len({skill.casefold() for skill in skills}) != len(skills):
            raise serializers.ValidationError("Передайте каждый навык один раз.")
        return skills

    def validate_required_skills(self, skills):
        return self._unique_skills(skills)

    def validate_preferred_skills(self, skills):
        return self._unique_skills(skills)


class PublicEmployerSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    kind = serializers.ChoiceField(choices=EmployerKind.choices, read_only=True)
    display_name = serializers.CharField(read_only=True)
    region_id = serializers.UUIDField(read_only=True)
    city_id = serializers.UUIDField(read_only=True, allow_null=True)
    contact_method = serializers.CharField(read_only=True)
    verified = serializers.SerializerMethodField()

    def get_verified(self, employer) -> bool:
        return employer.status == EmployerStatus.VERIFIED


class EmployerProfileSerializer(PublicEmployerSerializer):
    status = serializers.ChoiceField(choices=EmployerStatus.choices, read_only=True)
    version = serializers.IntegerField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class VacancyContentSerializer(serializers.Serializer):
    title = serializers.CharField(read_only=True)
    responsibilities = serializers.CharField(read_only=True)
    required_skills = serializers.ListField(child=serializers.CharField(), read_only=True)
    preferred_skills = serializers.ListField(child=serializers.CharField(), read_only=True)
    workplace_mode = serializers.ChoiceField(choices=WorkplaceMode.choices, read_only=True)
    employment_type = serializers.ChoiceField(choices=EmploymentType.choices, read_only=True)
    schedule = serializers.CharField(read_only=True)
    experience = serializers.CharField(read_only=True)
    conditions = serializers.CharField(read_only=True)
    salary = VacancySalarySerializer(read_only=True, allow_null=True)
    openings = serializers.IntegerField(read_only=True, allow_null=True)
    region_id = serializers.UUIDField(read_only=True)
    city_id = serializers.UUIDField(read_only=True, allow_null=True)
    expires_at = serializers.DateTimeField(read_only=True)


class PublicVacancySerializer(VacancyContentSerializer):
    id = serializers.UUIDField(read_only=True)
    employer = PublicEmployerSerializer(read_only=True)
    published_at = serializers.DateTimeField(read_only=True, allow_null=True)


class OwnedVacancySerializer(PublicVacancySerializer):
    status = serializers.ChoiceField(choices=VacancyStatus.choices, read_only=True)
    version = serializers.IntegerField(read_only=True)
    revision = serializers.IntegerField(read_only=True)
    view_count = serializers.IntegerField(read_only=True)
    application_count = serializers.IntegerField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class VacancySnapshotSerializer(VacancyContentSerializer):
    employer_id = serializers.UUIDField(read_only=True)
    employer_name = serializers.CharField(read_only=True)
    employer_kind = serializers.ChoiceField(choices=EmployerKind.choices, read_only=True)


class VacancyRevisionSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    revision = serializers.IntegerField(read_only=True)
    snapshot = VacancySnapshotSerializer(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)


class PublicVacancyPageSerializer(serializers.Serializer):
    results = PublicVacancySerializer(many=True, read_only=True)
    next_cursor = serializers.CharField(read_only=True, allow_null=True)


class OwnedVacancyPageSerializer(serializers.Serializer):
    results = OwnedVacancySerializer(many=True, read_only=True)
    next_cursor = serializers.CharField(read_only=True, allow_null=True)


class VacancyRevisionPageSerializer(serializers.Serializer):
    results = VacancyRevisionSerializer(many=True, read_only=True)
    next_cursor = serializers.CharField(read_only=True, allow_null=True)


class VacancyFiltersSerializer(serializers.Serializer):
    region_id = serializers.UUIDField(required=False)
    city_id = serializers.UUIDField(required=False)
    workplace_mode = serializers.ChoiceField(choices=WorkplaceMode.choices, required=False)
    employment_type = serializers.ChoiceField(choices=EmploymentType.choices, required=False)
    query = serializers.CharField(min_length=2, max_length=100, required=False)
    skill = serializers.CharField(max_length=100, required=False, help_text="Exact skill label.")


class OwnedVacancyFiltersSerializer(VacancyFiltersSerializer):
    status = serializers.ChoiceField(choices=VacancyStatus.choices, required=False)
