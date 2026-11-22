from django.urls import path

from . import views

urlpatterns = [
    path("orders", views.OrderCollectionView.as_view(), name="order-list"),
    path("orders/<uuid:order_id>", views.OrderDetailView.as_view(), name="order-detail"),
    path("orders/<uuid:order_id>/events", views.OrderHistoryView.as_view(), name="order-events"),
    path(
        "orders/<uuid:order_id>/agreements",
        views.OrderAgreementCollectionView.as_view(),
        name="order-agreements",
    ),
    path(
        "orders/<uuid:order_id>/offers",
        views.TaxiOfferCollectionView.as_view(),
        name="taxi-offers",
    ),
    path(
        "orders/<uuid:order_id>/select-offer",
        views.SelectTaxiOfferView.as_view(),
        name="taxi-select-offer",
    ),
    path("orders/<uuid:order_id>/publish", views.PublishOrderView.as_view(), name="order-publish"),
    path("orders/<uuid:order_id>/accept", views.AcceptOrderView.as_view(), name="order-accept"),
    path(
        "orders/<uuid:order_id>/decline",
        views.DeclineInvitationView.as_view(),
        name="order-decline",
    ),
    path("orders/<uuid:order_id>/cancel", views.CancelOrderView.as_view(), name="order-cancel"),
    path(
        "orders/<uuid:order_id>/reopen-search",
        views.ReopenOrderSearchView.as_view(),
        name="order-reopen-search",
    ),
    path(
        "orders/<uuid:order_id>/en-route", views.OrderEnRouteView.as_view(), name="order-en-route"
    ),
    path("orders/<uuid:order_id>/arrive", views.OrderArriveView.as_view(), name="order-arrive"),
    path("orders/<uuid:order_id>/start", views.OrderStartView.as_view(), name="order-start"),
    path(
        "orders/<uuid:order_id>/complete", views.OrderCompleteView.as_view(), name="order-complete"
    ),
    path(
        "orders/<uuid:order_id>/confirm-completion",
        views.ConfirmOrderCompletionView.as_view(),
        name="order-confirm-completion",
    ),
    path(
        "agreements/<uuid:agreement_id>/accept",
        views.AgreementAcceptView.as_view(),
        name="order-agreement-accept",
    ),
    path(
        "agreements/<uuid:agreement_id>/reject",
        views.AgreementRejectView.as_view(),
        name="order-agreement-reject",
    ),
]
