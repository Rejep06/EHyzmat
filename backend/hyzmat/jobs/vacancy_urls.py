from django.urls import path

from . import vacancy_views as views

urlpatterns = [
    path("jobs/employers", views.EmployerProfileCreateView.as_view(), name="job-employer-create"),
    path("jobs/employers/me", views.EmployerProfileMeView.as_view(), name="job-employer-me"),
    path(
        "jobs/employers/me/submit",
        views.EmployerProfileSubmitView.as_view(),
        name="job-employer-submit",
    ),
    path("jobs/vacancies", views.VacancyCollectionView.as_view(), name="job-vacancies"),
    path("jobs/vacancies/me", views.OwnedVacancyCollectionView.as_view(), name="job-vacancies-me"),
    path(
        "jobs/vacancies/me/<uuid:vacancy_id>",
        views.OwnedVacancyDetailView.as_view(),
        name="job-vacancy-me",
    ),
    path(
        "jobs/vacancies/<uuid:vacancy_id>/revisions",
        views.OwnedVacancyRevisionsView.as_view(),
        name="job-vacancy-revisions",
    ),
    path(
        "jobs/vacancies/<uuid:vacancy_id>",
        views.PublicVacancyDetailView.as_view(),
        name="job-vacancy-public",
    ),
    path(
        "jobs/vacancies/<uuid:vacancy_id>/submit",
        views.VacancySubmitView.as_view(),
        name="job-vacancy-submit",
    ),
    path(
        "jobs/vacancies/<uuid:vacancy_id>/pause",
        views.VacancyPauseView.as_view(),
        name="job-vacancy-pause",
    ),
    path(
        "jobs/vacancies/<uuid:vacancy_id>/resume",
        views.VacancyResumeView.as_view(),
        name="job-vacancy-resume",
    ),
    path(
        "jobs/vacancies/<uuid:vacancy_id>/close",
        views.VacancyCloseView.as_view(),
        name="job-vacancy-close",
    ),
]
