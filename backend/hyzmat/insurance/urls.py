from django.urls import path

from . import admin_records, views

urlpatterns = [
    path("insurance-products", views.InsuranceProducts.as_view()),
    path("insurance-policies", views.InsurancePolicies.as_view()),
    path("insurance-policies/<uuid:policy_id>", views.InsurancePolicy.as_view()),
    path("orders/<uuid:order_id>/coverage", views.OrderCoverage.as_view()),
    path("protection-claims", views.ProtectionClaims.as_view()),
    path("protection-claims/<uuid:claim_id>", views.ProtectionClaimDetail.as_view()),
    path("protection-claims/<uuid:claim_id>/appeal", views.ProtectionClaimAppeal.as_view()),
]

admin_urlpatterns = [
    path("insurance/partners", admin_records.StaffInsurancePartners.as_view()),
    path("insurance/partners/<uuid:partner_id>", admin_records.StaffInsurancePartner.as_view()),
    path("insurance/product-versions", admin_records.StaffInsuranceProducts.as_view()),
    path(
        "insurance/product-versions/<uuid:product_id>",
        admin_records.StaffInsuranceProduct.as_view(),
    ),
    path("insurance/policies", admin_records.StaffInsurancePolicies.as_view()),
    path("insurance/policies/<uuid:policy_id>", admin_records.StaffInsurancePolicy.as_view()),
    path("insurance/coverages", admin_records.StaffInsuranceCoverages.as_view()),
    path("insurance/coverages/<uuid:coverage_id>", admin_records.StaffInsuranceCoverage.as_view()),
    path("insurance/policy-confirmations", views.AdminPolicyConfirmations.as_view()),
    path("insurance/orders/<uuid:order_id>/coverage", admin_records.StaffOrderCoverage.as_view()),
    path("insurance/claims", views.AdminInsuranceClaims.as_view()),
    path("insurance/claims/<uuid:claim_id>", views.AdminInsuranceClaimDetail.as_view()),
    path("insurance/claims/<uuid:claim_id>/referral", views.AdminInsuranceClaimReferral.as_view()),
    path("insurance/claims/<uuid:claim_id>/decision", views.AdminInsuranceClaimDecision.as_view()),
    path("insurance/claims/<uuid:claim_id>/payout", views.AdminInsuranceClaimPayout.as_view()),
]
