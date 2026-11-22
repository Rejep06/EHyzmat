from django.urls import path

from .manual_views import ManualOtpHandoffView

urlpatterns = [
    path(
        "otp/manual-requests/<uuid:challenge_id>/handoff",
        ManualOtpHandoffView.as_view(),
        name="admin-manual-otp-handoff",
    ),
]
