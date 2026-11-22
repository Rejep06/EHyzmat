from django.urls import path

from . import admin_records, views

urlpatterns = [
    path("admin/payment-intents", admin_records.AdminPaymentIntentList.as_view()),
    path(
        "admin/payment-intents/<uuid:intent_id>", admin_records.AdminPaymentIntentDetail.as_view()
    ),
    path(
        "admin/payment-transactions/<uuid:payment_id>/intent",
        admin_records.AdminPaymentTransactionIntent.as_view(),
    ),
    path(
        "admin/payment-transactions/<uuid:payment_id>/refunds",
        admin_records.AdminPaymentRefundList.as_view(),
    ),
    path(
        "admin/payment-transactions/<uuid:payment_id>/refunds/<uuid:refund_id>",
        admin_records.AdminPaymentRefundDetail.as_view(),
    ),
    path("payment-intents", views.PaymentIntentListView.as_view(), name="payment-intent-list"),
    path(
        "payment-intents/<uuid:intent_id>",
        views.PaymentIntentView.as_view(),
        name="payment-intent",
    ),
    path(
        "payment-intents/<uuid:intent_id>/receipt",
        views.PaymentIntentReceiptView.as_view(),
        name="payment-intent-receipt",
    ),
    path(
        "payment-intents/<uuid:intent_id>/refunds",
        views.PaymentIntentRefundsView.as_view(),
        name="payment-intent-refunds",
    ),
    path(
        "payment-webhooks/test", views.PaymentTestWebhookView.as_view(), name="test-payment-webhook"
    ),
    path(
        "admin/payment-transactions",
        views.PaymentLedgerView.as_view(),
        name="admin-payment-transactions",
    ),
    path(
        "admin/payment-transactions/<uuid:payment_id>",
        views.PaymentLedgerDetailView.as_view(),
        name="admin-payment-transaction",
    ),
    path(
        "admin/payment-reconciliation",
        views.PaymentReconciliationView.as_view(),
        name="admin-payment-reconciliation",
    ),
    path(
        "admin/payment-reconciliation/<uuid:event_id>",
        views.PaymentReconciliationDetailView.as_view(),
        name="admin-payment-reconciliation-event",
    ),
]
