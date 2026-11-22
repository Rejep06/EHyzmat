from django.urls import path

from .policy_views import (
    AdminDeliveryPolicyApprovalView,
    AdminDeliveryPolicyCollectionView,
    PublicDeliveryPolicyView,
)

urlpatterns = [
    path(
        "categories/<uuid:category_id>/delivery-policy",
        PublicDeliveryPolicyView.as_view(),
        name="delivery-policy-public",
    ),
    path(
        "admin/categories/<uuid:category_id>/delivery-policies",
        AdminDeliveryPolicyCollectionView.as_view(),
        name="delivery-policy-admin-list",
    ),
    path(
        "admin/categories/<uuid:category_id>/delivery-policies/<uuid:policy_id>/approve",
        AdminDeliveryPolicyApprovalView.as_view(),
        name="delivery-policy-admin-approve",
    ),
]
