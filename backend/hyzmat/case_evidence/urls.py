from django.urls import path

from . import views

urlpatterns = [
    path(
        "complaints/<uuid:complaint_id>/evidence",
        views.CaseEvidenceListView.as_view(),
        name="complaint-evidence",
    ),
    path(
        "complaints/<uuid:complaint_id>/evidence/messages",
        views.CaseMessageCaptureView.as_view(),
        name="complaint-evidence-message",
    ),
    path(
        "complaints/<uuid:complaint_id>/evidence/<uuid:evidence_id>/content",
        views.MyEvidenceContentView.as_view(),
        name="complaint-evidence-content",
    ),
    path(
        "complaints/<uuid:complaint_id>/evidence/<uuid:evidence_id>/finalize",
        views.MyEvidenceFinalizeView.as_view(),
        name="complaint-evidence-finalize",
    ),
]
