from django.urls import path

from hyzmat.audit.admin_views import (
    AuditCollectionView,
    AuditExportCreateView,
    AuditExportDownloadView,
)

from .admin_operations import AdminOperationsView, AdminQueueSummaryView

urlpatterns = [
    path("operations/queues", AdminQueueSummaryView.as_view(), name="admin-queue-summary"),
    path("operations", AdminOperationsView.as_view(), name="admin-operations"),
    path("audit", AuditCollectionView.as_view(), name="admin-audit"),
    path("audit/exports", AuditExportCreateView.as_view(), name="admin-audit-export-create"),
    path(
        "audit/exports/download",
        AuditExportDownloadView.as_view(),
        name="admin-audit-export-download",
    ),
]
