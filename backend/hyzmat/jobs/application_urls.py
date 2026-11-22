from django.urls import path

from . import application_views as views

urlpatterns = [
    path(
        "jobs/vacancies/<uuid:vacancy_id>/applications",
        views.VacancyApplicationsView.as_view(),
        name="job-vacancy-applications",
    ),
    path("jobs/applications/me", views.MyJobApplicationsView.as_view(), name="job-applications-me"),
    path(
        "jobs/applications/<uuid:application_id>",
        views.JobApplicationView.as_view(),
        name="job-application",
    ),
    path(
        "jobs/applications/<uuid:application_id>/history",
        views.JobApplicationHistoryView.as_view(),
        name="job-application-history",
    ),
    path(
        "jobs/applications/<uuid:application_id>/resume/file",
        views.JobApplicationResumeFileView.as_view(),
        name="job-application-resume-file",
    ),
    path(
        "jobs/applications/<uuid:application_id>/withdraw",
        views.JobApplicationWithdrawalView.as_view(),
        name="job-application-withdrawal",
    ),
    path(
        "jobs/applications/<uuid:application_id>/status",
        views.JobApplicationStatusView.as_view(),
        name="job-application-status",
    ),
]
