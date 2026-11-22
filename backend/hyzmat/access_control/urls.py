from django.urls import path

from . import admin_access_views, admin_registry, sanction_views, views

urlpatterns = [
    path("auth/csrf", views.CsrfView.as_view(), name="admin-auth-csrf"),
    path("auth/login", views.LoginView.as_view(), name="admin-auth-login"),
    path("auth/logout", views.LogoutView.as_view(), name="admin-auth-logout"),
    path("auth/me", views.AdminMeView.as_view(), name="admin-auth-me"),
    path(
        "me/effective-access",
        admin_access_views.EffectiveAccessView.as_view(),
        name="admin-effective-access",
    ),
    path(
        "me/effective-access/check",
        admin_access_views.AccessCheckView.as_view(),
        name="admin-check-effective-access",
    ),
    path("users", admin_registry.UsersRegistryView.as_view(), name="admin-list-users"),
    path(
        "users/<uuid:user_id>",
        admin_registry.UserRegistryDetailView.as_view(),
        name="admin-get-user",
    ),
    path("executors", admin_registry.ExecutorsRegistryView.as_view(), name="admin-list-executors"),
    path(
        "executors/<uuid:profile_id>",
        admin_registry.ExecutorRegistryDetailView.as_view(),
        name="admin-get-executor",
    ),
    path(
        "executors/<uuid:profile_id>/services",
        admin_registry.ExecutorRegistryServicesView.as_view(),
        name="admin-list-executor-services",
    ),
    path(
        "auth/reauthenticate", views.ReauthenticateView.as_view(), name="admin-auth-reauthenticate"
    ),
    path("grants", views.GrantsView.as_view(), name="admin-grants"),
    path(
        "grants/<uuid:grant_id>/revoke", views.RevokeGrantView.as_view(), name="admin-grant-revoke"
    ),
    path("restrictions", sanction_views.AdminRestrictionsView.as_view(), name="admin-restrictions"),
    path(
        "restrictions/<uuid:restriction_id>",
        sanction_views.AdminRestrictionView.as_view(),
        name="admin-restriction",
    ),
    path(
        "restrictions/<uuid:restriction_id>/revoke",
        sanction_views.AdminRestrictionRevokeView.as_view(),
        name="admin-restriction-revoke",
    ),
    path(
        "restriction-appeals",
        sanction_views.AdminRestrictionAppealsView.as_view(),
        name="admin-restriction-appeals",
    ),
    path(
        "restriction-appeals/<uuid:appeal_id>",
        sanction_views.AdminRestrictionAppealView.as_view(),
        name="admin-restriction-appeal",
    ),
    path(
        "restriction-appeals/<uuid:appeal_id>/read",
        sanction_views.AdminRestrictionAppealReadView.as_view(),
        name="admin-restriction-appeal-read",
    ),
]
