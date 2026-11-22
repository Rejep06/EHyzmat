from django.apps import apps
from django.db.models import UUIDField, Value

# Only explicit server-owned target kinds can reach the general activity feed.
# Capture the scope as of the action. Looking at current territory assignments when
# reading an older event could disclose records across a subsequent move.
SCOPED_TARGETS = {
    "verification_case": ("executors.VerificationCase", "region_id", "category_id"),
    "VerificationCase": ("executors.VerificationCase", "region_id", "category_id"),
    "Order": ("orders.Order", "city__region_id", "category_id"),
    "AppointmentBooking": (
        "appointments.AppointmentBooking",
        "order__city__region_id",
        "order__category_id",
    ),
    "Complaint": ("cases.Complaint", "region_id", "category_id"),
    "Restriction": ("access_control.Restriction", "scope__region_id", "scope__category_id"),
    "catalog.category": ("catalog.Category", None, "id"),
    "catalog.categoryproposal": ("catalog.CategoryProposal", "region_id", "parent_category_id"),
    "geo.region": ("geo.Region", "id", None),
    "geo.city": ("geo.City", "region_id", None),
    "geo.servicearea": ("geo.ServiceArea", "city__region_id", None),
    "Region": ("geo.Region", "id", None),
    "EmployerProfile": ("jobs.EmployerProfile", "region_id", None),
    "Vacancy": ("jobs.Vacancy", "region_id", None),
    "VacancyModerationCase": (
        "jobs.VacancyModerationCase",
        "vacancy_revision__vacancy__region_id",
        None,
    ),
    "VacancyReport": ("jobs.VacancyReport", "vacancy_revision__vacancy__region_id", None),
}

GLOBAL_TARGETS = {
    "AuditExport",
    "RoleGrant",
    "catalog.categorygroup",
    "CategoryProposal",
    "BillingPolicyVersion",
}
AUDIT_TARGETS = tuple(sorted(SCOPED_TARGETS.keys() | GLOBAL_TARGETS))


def capture_scope(target_type, target_id):
    if target_type not in SCOPED_TARGETS or target_id is None:
        return None, None
    model, region_field, category_field = SCOPED_TARGETS[target_type]
    return apps.get_model(model).objects.filter(pk=target_id).values_list(
        region_field or Value(None, output_field=UUIDField()),
        category_field or Value(None, output_field=UUIDField()),
    ).first() or (None, None)
