from django.urls import include, path

from .billing.urls import admin_urlpatterns as billing_admin_urls
from .cases.urls import admin_urlpatterns as case_admin_urls
from .core import errors
from .core.config_views import AppConfigView, CapabilitiesView
from .core.views import LivenessView, ReadinessView
from .insurance.urls import admin_urlpatterns as insurance_admin_urls
from .partner_rewards.urls import mobile_urlpatterns as reward_mobile_urls

urlpatterns = [
    path("api/v1/", include("hyzmat.core.launch_urls")),
    path("health/live", LivenessView.as_view(), name="health-live"),
    path("health/ready", ReadinessView.as_view(), name="health-ready"),
    path("api/v1/app-config", AppConfigView.as_view(), name="app-config"),
    path("api/v1/me/capabilities", CapabilitiesView.as_view(), name="account-capabilities"),
    path("api/v1/", include("hyzmat.accounts.urls")),
    path("api/v1/admin/", include("hyzmat.accounts.manual_urls")),
    path("api/v1/admin/", include("hyzmat.access_control.urls")),
    path("api/v1/admin/", include("hyzmat.core.admin_urls")),
    path("api/v1/", include("hyzmat.access_control.mobile_urls")),
    path("api/v1/", include("hyzmat.geo.urls")),
    path("api/v1/", include("hyzmat.catalog.urls")),
    path("api/v1/", include("hyzmat.executors.urls")),
    path("api/v1/admin/", include("hyzmat.executors.admin_urls")),
    path("api/v1/admin/", include("hyzmat.orders.admin_urls")),
    path("api/v1/admin/", include("hyzmat.appointments.admin_urls")),
    path("api/v1/", include("hyzmat.orders.urls")),
    path("api/v1/", include("hyzmat.taxi.checkout_urls")),
    path("api/v1/", include("hyzmat.communications.urls")),
    path("api/v1/", include("hyzmat.notifications.urls")),
    path("api/v1/", include("hyzmat.taxi_tracking.urls")),
    path("api/v1/", include("hyzmat.delivery.urls")),
    path("api/v1/", include("hyzmat.delivery.policy_urls")),
    path("api/v1/", include("hyzmat.appointments.urls")),
    path("api/v1/", include("hyzmat.appointments.management_urls")),
    path("api/v1/", include("hyzmat.appointments.calendar_urls")),
    path("api/v1/", include("hyzmat.jobs.vacancy_urls")),
    path("api/v1/", include("hyzmat.jobs.resume_urls")),
    path("api/v1/", include("hyzmat.jobs.application_urls")),
    path("api/v1/", include("hyzmat.jobs.chat_urls")),
    path("api/v1/", include("hyzmat.jobs.admin_urls")),
    path("api/v1/", include("hyzmat.calls.urls")),
    path("api/v1/", include("hyzmat.cases.urls")),
    path("api/v1/admin/", include(case_admin_urls)),
    path("api/v1/", include("hyzmat.case_evidence.urls")),
    path("api/v1/", include("hyzmat.case_evidence.admin_urls")),
    path("api/v1/", include("hyzmat.reputation.urls")),
    path("api/v1/", include("hyzmat.payments.urls")),
    path("api/v1/", include("hyzmat.payments.card_urls")),
    path("api/v1/", include(reward_mobile_urls)),
    path("api/v1/admin/", include("hyzmat.partner_rewards.urls")),
    path("api/v1/", include("hyzmat.billing.urls")),
    path("api/v1/admin/", include(billing_admin_urls)),
    path("api/v1/", include("hyzmat.insurance.urls")),
    path("api/v1/admin/", include(insurance_admin_urls)),
]

handler400 = errors.bad_request
handler404 = errors.not_found
handler500 = errors.server_error
