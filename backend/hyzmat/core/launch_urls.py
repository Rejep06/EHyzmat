from hyzmat.payments.http_bridge import HostedCheckoutView, HttpPaymentWebhookView
from django.urls import path
from .launch_views import PublicLaunchConfig, AdminLaunchConfig
from hyzmat.accounts.operator_sms_views import OperatorSmsQueueView, OperatorSmsRevealView, OperatorSmsSentView

urlpatterns = [
    path("payments/checkout", HostedCheckoutView.as_view()),
    path("payment-webhooks/http", HttpPaymentWebhookView.as_view()),
    path("launch-config", PublicLaunchConfig.as_view()),
    path("admin/launch-config", AdminLaunchConfig.as_view()),
    path("admin/operations/sms", OperatorSmsQueueView.as_view()),
    path("admin/operations/sms/<uuid:challenge_id>/reveal", OperatorSmsRevealView.as_view()),
    path("admin/operations/sms/<uuid:challenge_id>/sent", OperatorSmsSentView.as_view()),
]
