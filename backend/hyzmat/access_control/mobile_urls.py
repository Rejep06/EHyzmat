from django.urls import path

from . import sanction_views as views

urlpatterns = [
    path("restrictions", views.RestrictionsView.as_view(), name="restrictions-list"),
    path("restrictions/<uuid:restriction_id>", views.RestrictionView.as_view(), name="restriction"),
    path(
        "appeals/restrictions", views.RestrictionAppealsView.as_view(), name="restriction-appeals"
    ),
    path(
        "appeals/restrictions/<uuid:appeal_id>",
        views.RestrictionAppealView.as_view(),
        name="restriction-appeal",
    ),
]
