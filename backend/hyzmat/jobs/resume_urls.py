from django.urls import path

from .resume_views import MyResumeFileDownloadView, MyResumeFileUploadView, MyResumeView

urlpatterns = [
    path("jobs/resumes/me", MyResumeView.as_view(), name="job-resume-me"),
    path("jobs/resumes/me/files", MyResumeFileUploadView.as_view(), name="job-resume-file-upload"),
    path(
        "jobs/resumes/me/files/<uuid:file_id>",
        MyResumeFileDownloadView.as_view(),
        name="job-resume-file-download",
    ),
]
