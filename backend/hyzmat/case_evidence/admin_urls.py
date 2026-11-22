from django.urls import path

from . import views

urlpatterns = [
    path(
        "admin/complaints/<uuid:complaint_id>/evidence",
        views.AdminEvidenceListView.as_view(),
        name="admin-complaint-evidence",
    ),
    path(
        "admin/complaints/<uuid:complaint_id>/evidence/<uuid:evidence_id>/content",
        views.AdminEvidenceContentView.as_view(),
        name="admin-complaint-evidence-content",
    ),
    path(
        "admin/complaints/<uuid:complaint_id>/evidence/<uuid:evidence_id>/hold",
        views.AdminEvidenceHoldView.as_view(),
        name="admin-complaint-evidence-hold",
    ),
]
