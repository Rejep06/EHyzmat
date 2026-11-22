from django.urls import path

from .views import (
    DevicesView,
    DeviceView,
    LogoutView,
    MeView,
    OtpRequestView,
    OtpVerifyView,
    PhoneChangeRequestView,
    PhoneChangeVerifyView,
    RefreshView,
)

urlpatterns = [
    path("auth/otp/request", OtpRequestView.as_view(), name="auth-otp-request"),
    path("auth/otp/verify", OtpVerifyView.as_view(), name="auth-otp-verify"),
    path("auth/token/refresh", RefreshView.as_view(), name="auth-token-refresh"),
    path("auth/logout", LogoutView.as_view(), name="auth-logout"),
    path(
        "auth/phone-change/request",
        PhoneChangeRequestView.as_view(),
        name="auth-phone-change-request",
    ),
    path(
        "auth/phone-change/verify", PhoneChangeVerifyView.as_view(), name="auth-phone-change-verify"
    ),
    path("me", MeView.as_view(), name="me"),
    path("me/devices", DevicesView.as_view(), name="me-devices"),
    path("me/devices/<uuid:device_id>", DeviceView.as_view(), name="me-device"),
]
