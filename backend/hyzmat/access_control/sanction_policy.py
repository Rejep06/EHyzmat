from django.db.models import Q

from .models import ACCOUNT_SANCTIONS, RestrictionKind, Role, Sanction

MAX_APPEAL_DAYS = 30
NEW_ORDERS_ACTIONS = frozenset(
    {"orders.create", "executor.orders.accept", "executor.standard.access"}
)
CATEGORY_ACTIONS = NEW_ORDERS_ACTIONS | {
    "executor.service.apply",
    "executor.service.activate",
    "executor.verify.submit",
    "appointments.manage",
}
JOBS_NEW_ACTIVITY = frozenset(
    {"jobs.vacancies.manage", "jobs.vacancies.publish", "jobs.applications.apply"}
)
JOBS_CATEGORY_ACTIONS = JOBS_NEW_ACTIVITY | {
    "jobs.employers.manage",
    "jobs.applications.status",
    "jobs.applications.resume.read",
    "jobs.chat.use",
}
ACCOUNT_SAFETY_ACTIONS = frozenset(
    {
        "auth.login",
        "auth.session.use",
        "appointments.cancel",
        "appointments.check-in",
        "appointments.start",
        "appointments.complete",
        "appointments.no-show",
        "appointments.read",
        "delivery.contact",
        "delivery.incident",
        "delivery.proofs.read",
        "delivery.proofs.submit",
        "delivery.transit",
        "jobs.vacancies.report",
        "jobs.applications.read",
        "jobs.applications.withdraw",
        "taxi.location.read",
        "taxi.location.write",
    }
)
ADMIN_RESTRICTION_ROLES = frozenset(
    {Role.SUPER_ADMIN, Role.REGIONAL_MANAGER, Role.CATEGORY_MANAGER, Role.MODERATOR}
)
APPEAL_REVIEW_ROLES = frozenset({Role.SUPER_ADMIN, Role.MODERATOR})


def blocked_by_sanction(sanction, jobs_scope, action):
    if sanction in ACCOUNT_SANCTIONS:
        return action not in ACCOUNT_SAFETY_ACTIONS
    if sanction == Sanction.CATEGORY_PAUSE:
        return action in (JOBS_CATEGORY_ACTIONS if jobs_scope else CATEGORY_ACTIONS)
    if sanction == Sanction.NEW_ORDERS_PAUSE:
        return action in (JOBS_NEW_ACTIVITY if jobs_scope else NEW_ORDERS_ACTIONS)
    return False


def sanction_action_filter(actions):
    rules = Q(pk__in=[])
    for sanction in (Sanction.CATEGORY_PAUSE, Sanction.NEW_ORDERS_PAUSE):
        for jobs_scope in (False, True):
            if any(blocked_by_sanction(sanction, jobs_scope, action) for action in actions):
                rules |= Q(sanction=sanction, jobs_scope=jobs_scope)
    if set(actions) - ACCOUNT_SAFETY_ACTIONS:
        rules |= Q(sanction__in=ACCOUNT_SANCTIONS)
    return Q(kind=RestrictionKind.SANCTION) & rules
