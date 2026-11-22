from django.urls import path

from .views import DevicePushPreferenceView, NotificationListView

urlpatterns = [
    path("notifications", NotificationListView.as_view(), name="notifications-list"),
    path(
        "me/devices/current/push-preference",
        DevicePushPreferenceView.as_view(),
        name="device-push-preference",
    ),
]
