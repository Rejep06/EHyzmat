from django.urls import path

from . import admin_history, views

urlpatterns = [
    path("plans", views.PublicPlans.as_view()),
    path("subscriptions", views.OwnSubscriptions.as_view()),
    path("subscriptions/overview", views.OwnSubscriptionOverview.as_view()),
    path("subscriptions/manual-grants", views.OwnManualGrants.as_view()),
]

admin_urlpatterns = [
    path("billing/job-board-policy/history", admin_history.AdminJobBoardPolicyHistory.as_view()),
    path(
        "billing/policies/<uuid:policy_id>/commercial-readiness",
        admin_history.AdminBillingCommercialReadiness.as_view(),
    ),
    path(
        "billing/users/<uuid:user_id>/access-periods",
        admin_history.AdminBillingAccessHistory.as_view(),
    ),
    path(
        "billing/users/<uuid:user_id>/transition-notices",
        admin_history.AdminBillingTransitionNotices.as_view(),
    ),
    path("billing/configuration", views.AdminBillingConfiguration.as_view()),
    path("billing/free-mode", views.ActivateFreeMode.as_view()),
    path("billing/job-board-policy", views.AdminJobBoardPolicy.as_view()),
    path("billing/plans", views.AdminPlanVersions.as_view()),
    path("billing/plans/<uuid:version_id>", views.AdminPlanVersionDetail.as_view()),
    path("billing/plans/<uuid:version_id>/approve", views.ApprovePlanVersion.as_view()),
    path("billing/policies", views.AdminBillingPolicies.as_view()),
    path("billing/policies/<uuid:policy_id>", views.AdminBillingPolicyDetail.as_view()),
    path("billing/policies/<uuid:policy_id>/preview", views.PreviewBillingPolicy.as_view()),
    path("billing/policies/<uuid:policy_id>/schedule", views.ScheduleBillingPolicy.as_view()),
    path("billing/manual-grants", views.AdminManualGrants.as_view()),
    path("billing/manual-grants/<uuid:grant_id>", views.AdminManualGrantDetail.as_view()),
    path("billing/manual-grants/<uuid:grant_id>/revoke", views.RevokeManualGrant.as_view()),
]
