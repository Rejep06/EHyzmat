from django.urls import path

from . import views

urlpatterns = [
    path("calls", views.CallsView.as_view(), name="audio-calls"),
    path("calls/<uuid:call_id>", views.CallView.as_view(), name="audio-call"),
    path(
        "calls/<uuid:call_id>/actions", views.CallActionsView.as_view(), name="audio-call-actions"
    ),
    path("calls/<uuid:call_id>/relay", views.CallRelayView.as_view(), name="audio-call-relay"),
]
