from django.urls import path

from . import views

urlpatterns = [
    path(
        "executor-verification",
        views.AdminVerifications.as_view(),
        name="admin-executor-verifications",
    ),
    path(
        "executor-verification/<uuid:case_id>",
        views.AdminVerification.as_view(),
        name="admin-executor-verification",
    ),
    path(
        "executor-verification/<uuid:case_id>/start",
        views.AdminVerificationStart.as_view(),
        name="admin-executor-verification-start",
    ),
    path(
        "executor-verification/<uuid:case_id>/decision",
        views.AdminVerificationDecision.as_view(),
        name="admin-executor-verification-decision",
    ),
    path(
        "executor-verification/<uuid:case_id>/reassign",
        views.AdminVerificationReassign.as_view(),
        name="admin-executor-verification-reassign",
    ),
    path(
        "executor-verification/<uuid:case_id>/history",
        views.AdminVerificationHistory.as_view(),
        name="admin-executor-verification-history",
    ),
    path(
        "executor-verification/<uuid:case_id>/receipt",
        views.AdminVerificationReceipt.as_view(),
        name="admin-executor-verification-receipt",
    ),
    path(
        "executor-verification/<uuid:case_id>/documents/<uuid:document_id>/content",
        views.AdminVerificationDocumentContent.as_view(),
        name="admin-executor-verification-document-content",
    ),
]
