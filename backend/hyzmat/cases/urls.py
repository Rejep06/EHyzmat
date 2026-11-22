from django.urls import path

from . import views

urlpatterns = [
    path("complaints", views.ComplaintCollection.as_view(), name="complaint-list"),
    path(
        "complaints/<uuid:complaint_id>", views.ComplaintDetail.as_view(), name="complaint-detail"
    ),
    path(
        "complaints/<uuid:complaint_id>/history",
        views.CaseParticipantHistory.as_view(),
        name="complaint-history",
    ),
    path(
        "complaints/<uuid:complaint_id>/statements",
        views.CaseStatements.as_view(),
        name="complaint-statements",
    ),
    path(
        "complaints/<uuid:complaint_id>/resolution-response",
        views.CaseResolutionResponse.as_view(),
        name="complaint-resolution-response",
    ),
    path(
        "complaints/<uuid:complaint_id>/appeal",
        views.CaseAppeals.as_view(),
        name="complaint-appeal",
    ),
]

admin_urlpatterns = [
    path("complaints", views.AdminComplaintCollection.as_view(), name="admin-complaint-list"),
    path(
        "complaints/<uuid:complaint_id>",
        views.AdminComplaintDetail.as_view(),
        name="admin-complaint-detail",
    ),
    path(
        "complaints/<uuid:complaint_id>/history",
        views.AdminCaseHistory.as_view(),
        name="admin-complaint-history",
    ),
    path(
        "complaints/<uuid:complaint_id>/actions",
        views.AdminComplaintActions.as_view(),
        name="admin-complaint-actions",
    ),
    path(
        "complaints/<uuid:complaint_id>/action-state",
        views.AdminComplaintActionState.as_view(),
        name="admin-complaint-action-state",
    ),
    path(
        "complaints/<uuid:complaint_id>/assignment-candidates",
        views.AdminComplaintCandidates.as_view(),
        name="admin-complaint-candidate-list",
    ),
    path(
        "complaints/<uuid:complaint_id>/statements",
        views.AdminComplaintStatements.as_view(),
        name="admin-complaint-statement-list",
    ),
    path(
        "complaints/<uuid:complaint_id>/remedial-visits",
        views.AdminComplaintRemedialVisits.as_view(),
        name="admin-complaint-remedial-list",
    ),
    path(
        "complaints/<uuid:complaint_id>/restriction-preview",
        views.AdminComplaintRestrictionPreview.as_view(),
        name="admin-complaint-restriction-preview",
    ),
]
