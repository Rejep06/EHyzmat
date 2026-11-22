from django.urls import path

from . import admin_views as views

urlpatterns = [
    path("admin/jobs/employers", views.JobsEmployerQueue.as_view()),
    path("admin/jobs/employers/<uuid:object_id>", views.JobsEmployerDetail.as_view()),
    path(
        "admin/jobs/employers/<uuid:object_id>/moderation",
        views.AdminEmployerModerationHistory.as_view(),
    ),
    path("admin/jobs/employers/<uuid:object_id>/decision", views.JobsEmployerDecision.as_view()),
    path("admin/jobs/vacancies", views.JobsVacancyQueue.as_view()),
    path("admin/jobs/vacancies/<uuid:object_id>", views.JobsVacancyDetail.as_view()),
    path("admin/jobs/vacancies/<uuid:object_id>/revisions", views.JobsVacancyRevisions.as_view()),
    path(
        "admin/jobs/vacancies/<uuid:object_id>/intervention",
        views.JobsVacancyIntervention.as_view(),
    ),
    path("admin/jobs/vacancies/<uuid:object_id>/decision", views.JobsVacancyDecision.as_view()),
    path(
        "admin/jobs/vacancies/<uuid:object_id>/moderation",
        views.AdminVacancyModerationHistory.as_view(),
    ),
    path("admin/jobs/vacancy-reports", views.JobsVacancyReportQueue.as_view()),
    path("admin/jobs/vacancy-reports/<uuid:object_id>", views.JobsVacancyReportDetail.as_view()),
    path(
        "admin/jobs/vacancy-reports/<uuid:object_id>/decision",
        views.JobsVacancyReportDecision.as_view(),
    ),
    path("admin/jobs/applications", views.JobsApplicationReviewQueue.as_view()),
    path("admin/jobs/applications/query", views.JobsApplicationScopedQuery.as_view()),
    path(
        "admin/jobs/applications/<uuid:object_id>/resume",
        views.JobsApplicationResumeView.as_view(),
    ),
    path(
        "admin/jobs/applications/<uuid:object_id>/resume/file",
        views.JobsApplicationResumeFileView.as_view(),
    ),
    path("admin/jobs/applications/export", views.JobsApplicationExportRequest.as_view()),
    path(
        "admin/jobs/applications/export/<uuid:object_id>",
        views.JobsApplicationExportDetail.as_view(),
    ),
    path(
        "admin/jobs/applications/export/<uuid:object_id>/download",
        views.JobsApplicationExportDownload.as_view(),
    ),
    path("jobs/vacancies/<uuid:object_id>/reports", views.JobsVacancyReportCreate.as_view()),
    path("jobs/vacancies/<uuid:object_id>/moderation", views.MyVacancyModerationHistory.as_view()),
    path("jobs/employers/me/moderation", views.MyEmployerModerationHistory.as_view()),
]
