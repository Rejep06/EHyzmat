from rest_framework import serializers

from .application_models import JobApplicationStatus
from .http import JobInputSerializer
from .moderation import (
    EMPLOYER_DECISIONS,
    REPORT_DECISIONS,
    VACANCY_DECISIONS,
    VACANCY_INTERVENTIONS,
)
from .moderation_models import (
    ApplicationExportStatus,
    ModerationAction,
    VacancyModerationState,
    VacancyReportCategory,
    VacancyReportStatus,
)
from .vacancy_models import (
    EmployerKind,
    EmployerStatus,
    EmploymentType,
    VacancyStatus,
    WorkplaceMode,
)


class EmployerReviewInput(JobInputSerializer):
    decision = serializers.ChoiceField(choices=EMPLOYER_DECISIONS)
    reason = serializers.CharField(max_length=500)


class VacancyReviewInput(JobInputSerializer):
    decision = serializers.ChoiceField(choices=VACANCY_DECISIONS)
    reason = serializers.CharField(max_length=500)


class VacancyInterventionInput(JobInputSerializer):
    decision = serializers.ChoiceField(choices=VACANCY_INTERVENTIONS)
    reason = serializers.CharField(max_length=500)


class VacancyReportDecisionInput(JobInputSerializer):
    decision = serializers.ChoiceField(choices=REPORT_DECISIONS)
    reason = serializers.CharField(max_length=500)


class VacancyReportInput(JobInputSerializer):
    category = serializers.ChoiceField(choices=VacancyReportCategory.choices)
    reason = serializers.CharField(max_length=500)


class JobsRegionFilter(serializers.Serializer):
    region_id = serializers.UUIDField(required=False)


class EmployerReviewFilter(JobsRegionFilter):
    status = serializers.ChoiceField(choices=EmployerStatus.choices, required=False)


class VacancyReviewFilter(JobsRegionFilter):
    status = serializers.ChoiceField(choices=VacancyStatus.choices, required=False)
    review_state = serializers.ChoiceField(choices=VacancyModerationState.choices, required=False)


class VacancyReportFilter(JobsRegionFilter):
    status = serializers.ChoiceField(choices=VacancyReportStatus.choices, required=False)
    category = serializers.ChoiceField(choices=VacancyReportCategory.choices, required=False)


class ApplicationReviewFilter(JobsRegionFilter):
    vacancy_id = serializers.UUIDField(required=False)
    status = serializers.ChoiceField(choices=JobApplicationStatus.choices, required=False)


class JobEmployerReviewCard(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    kind = serializers.ChoiceField(choices=EmployerKind.choices, read_only=True)
    display_name = serializers.CharField(read_only=True)
    region_id = serializers.UUIDField(read_only=True)
    city_id = serializers.UUIDField(read_only=True, allow_null=True)
    contact_method = serializers.CharField(read_only=True)
    status = serializers.ChoiceField(choices=EmployerStatus.choices, read_only=True)
    version = serializers.IntegerField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class JobVacancyReviewSalary(serializers.Serializer):
    amount_min_minor = serializers.IntegerField(read_only=True)
    amount_max_minor = serializers.IntegerField(read_only=True)
    currency = serializers.CharField(read_only=True)
    pay_period = serializers.CharField(read_only=True)


class JobVacancyReviewCard(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    employer_id = serializers.UUIDField(read_only=True)
    region_id = serializers.UUIDField(read_only=True)
    city_id = serializers.UUIDField(read_only=True, allow_null=True)
    title = serializers.CharField(read_only=True)
    responsibilities = serializers.CharField(read_only=True)
    required_skills = serializers.ListField(child=serializers.CharField(), read_only=True)
    preferred_skills = serializers.ListField(child=serializers.CharField(), read_only=True)
    workplace_mode = serializers.ChoiceField(choices=WorkplaceMode.choices, read_only=True)
    employment_type = serializers.ChoiceField(choices=EmploymentType.choices, read_only=True)
    schedule = serializers.CharField(read_only=True)
    experience = serializers.CharField(read_only=True)
    conditions = serializers.CharField(read_only=True)
    salary = JobVacancyReviewSalary(read_only=True, allow_null=True)
    openings = serializers.IntegerField(read_only=True, allow_null=True)
    expires_at = serializers.DateTimeField(read_only=True)
    published_at = serializers.DateTimeField(read_only=True, allow_null=True)
    status = serializers.ChoiceField(choices=VacancyStatus.choices, read_only=True)
    review_state = serializers.ChoiceField(
        choices=VacancyModerationState.choices, read_only=True, allow_null=True
    )
    version = serializers.IntegerField(read_only=True)
    revision = serializers.IntegerField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class JobVacancyRevisionContent(serializers.Serializer):
    title = serializers.CharField(read_only=True)
    responsibilities = serializers.CharField(read_only=True)
    required_skills = serializers.ListField(child=serializers.CharField(), read_only=True)
    preferred_skills = serializers.ListField(child=serializers.CharField(), read_only=True)
    workplace_mode = serializers.ChoiceField(choices=WorkplaceMode.choices, read_only=True)
    employment_type = serializers.ChoiceField(choices=EmploymentType.choices, read_only=True)
    schedule = serializers.CharField(read_only=True)
    experience = serializers.CharField(read_only=True)
    conditions = serializers.CharField(read_only=True)
    salary = JobVacancyReviewSalary(read_only=True, allow_null=True)
    openings = serializers.IntegerField(read_only=True, allow_null=True)
    expires_at = serializers.DateTimeField(read_only=True)
    region_id = serializers.UUIDField(read_only=True)
    city_id = serializers.UUIDField(read_only=True, allow_null=True)


class JobVacancyRevisionReviewCard(serializers.Serializer):
    revision = serializers.IntegerField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    review_state = serializers.ChoiceField(
        source="moderation_case.state",
        choices=VacancyModerationState.choices,
        read_only=True,
        allow_null=True,
    )
    content = JobVacancyRevisionContent(source="snapshot", read_only=True)


class JobVacancyRevisionPage(serializers.Serializer):
    results = JobVacancyRevisionReviewCard(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class JobVacancyReviewDetail(JobVacancyReviewCard):
    current_revision = JobVacancyRevisionReviewCard(read_only=True, allow_null=True)
    available_interventions = serializers.ListField(
        child=serializers.ChoiceField(choices=VACANCY_INTERVENTIONS), read_only=True
    )


class JobApplicationResumeReview(serializers.Serializer):
    application_id = serializers.UUIDField(source="id", read_only=True)
    vacancy_revision = serializers.IntegerField(source="vacancy_revision.revision", read_only=True)
    revision = serializers.IntegerField(source="resume_version.version", read_only=True)
    created_at = serializers.DateTimeField(source="resume_version.created_at", read_only=True)
    summary = serializers.CharField(source="resume_version.summary", read_only=True)
    experience = serializers.CharField(source="resume_version.experience", read_only=True)
    skills = serializers.ListField(
        source="resume_version.skills", child=serializers.CharField(), read_only=True
    )
    file_available = serializers.BooleanField(read_only=True)


class JobVacancyReportCard(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    vacancy_id = serializers.UUIDField(source="vacancy_revision.vacancy_id", read_only=True)
    revision = serializers.IntegerField(source="vacancy_revision.revision", read_only=True)
    category = serializers.ChoiceField(choices=VacancyReportCategory.choices, read_only=True)
    reason = serializers.CharField(read_only=True)
    status = serializers.ChoiceField(choices=VacancyReportStatus.choices, read_only=True)
    version = serializers.IntegerField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class JobVacancyReportReviewCard(JobVacancyReportCard):
    reported_snapshot = serializers.DictField(source="vacancy_revision.snapshot", read_only=True)


class JobModerationHistoryItem(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    action = serializers.ChoiceField(choices=ModerationAction.choices, read_only=True)
    reason = serializers.CharField(read_only=True)
    entity_version = serializers.IntegerField(read_only=True)
    vacancy_revision = serializers.IntegerField(
        source="vacancy_case.vacancy_revision.revision", read_only=True, allow_null=True
    )
    created_at = serializers.DateTimeField(read_only=True)


class JobApplicationReviewCard(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    vacancy_id = serializers.UUIDField(read_only=True)
    status = serializers.ChoiceField(choices=JobApplicationStatus.choices, read_only=True)
    version = serializers.IntegerField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class JobEmployerReviewPage(serializers.Serializer):
    results = JobEmployerReviewCard(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class JobVacancyReviewPage(serializers.Serializer):
    results = JobVacancyReviewCard(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class JobVacancyReportPage(serializers.Serializer):
    results = JobVacancyReportCard(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class JobModerationHistoryPage(serializers.Serializer):
    results = JobModerationHistoryItem(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class JobApplicationReviewPage(serializers.Serializer):
    results = JobApplicationReviewCard(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class JobApplicationExportInput(JobInputSerializer):
    region_id = serializers.UUIDField()
    created_from = serializers.DateTimeField()
    created_before = serializers.DateTimeField()
    reason = serializers.CharField(max_length=500)


class JobApplicationExportOutput(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    region_id = serializers.UUIDField(read_only=True)
    status = serializers.ChoiceField(choices=ApplicationExportStatus.choices, read_only=True)
    version = serializers.IntegerField(read_only=True)
    row_count = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField(read_only=True)
    expires_at = serializers.DateTimeField(read_only=True)

    def get_row_count(self, export) -> int:
        return len(export.rows)
