from django.urls import path

from . import views

urlpatterns = [
    path("finance/reports", views.FinancialReportView.as_view(), name="finance-report"),
    path("finance/rewards/rules", views.RewardRulesView.as_view(), name="reward-rules"),
    path(
        "finance/rewards/rules/<uuid:rule_id>", views.RewardRuleView.as_view(), name="reward-rule"
    ),
    path(
        "finance/rewards/rules/<uuid:rule_id>/approve",
        views.RewardRuleApprovalView.as_view(),
        name="reward-rule-approve",
    ),
    path(
        "finance/rewards/calculations/preview",
        views.RewardCalculationPreviewView.as_view(),
        name="reward-calculation-preview",
    ),
    path(
        "finance/rewards/calculations",
        views.RewardCalculationsView.as_view(),
        name="reward-calculations",
    ),
    path("finance/rewards/accruals", views.RewardAccrualsView.as_view(), name="reward-accruals"),
    path(
        "finance/rewards/settlements",
        views.RewardSettlementsView.as_view(),
        name="reward-settlements",
    ),
]

mobile_urlpatterns = [
    path(
        "orders/<uuid:order_id>/reported-service-payment",
        views.ServicePaymentReportView.as_view(),
        name="order-reported-service-payment",
    ),
]
