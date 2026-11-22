from django.urls import path

from .admin_views import (
    AdminOrderContactsView,
    AdminOrderDetailView,
    AdminOrderEscalateView,
    AdminOrderEventsView,
    AdminOrderListView,
    AdminOrderTermsView,
    AdminOrderTrackingView,
)

urlpatterns = [
    path("orders", AdminOrderListView.as_view(), name="admin-orders"),
    path("orders/<uuid:order_id>", AdminOrderDetailView.as_view(), name="admin-order"),
    path(
        "orders/<uuid:order_id>/events", AdminOrderEventsView.as_view(), name="admin-order-events"
    ),
    path("orders/<uuid:order_id>/terms", AdminOrderTermsView.as_view(), name="admin-order-terms"),
    path(
        "orders/<uuid:order_id>/escalate",
        AdminOrderEscalateView.as_view(),
        name="admin-order-escalate",
    ),
    path(
        "orders/<uuid:order_id>/contacts",
        AdminOrderContactsView.as_view(),
        name="admin-order-contacts",
    ),
    path(
        "orders/<uuid:order_id>/tracking",
        AdminOrderTrackingView.as_view(),
        name="admin-order-tracking",
    ),
]
