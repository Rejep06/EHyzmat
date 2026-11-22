from django.urls import path

from .checkout_api import AdminCheckoutView, AdminTariffView, BookingView, CheckoutContractView, CheckoutView, QuoteView

urlpatterns = [
    path("taxi/quotes", QuoteView.as_view(), name="taxi-quote"),
    path("taxi/bookings", BookingView.as_view(), name="taxi-booking"),
    path("taxi/checkout-openapi", CheckoutContractView.as_view(), name="taxi-checkout-schema"),
    path("orders/<uuid:order_id>/taxi-checkout", CheckoutView.as_view(), name="taxi-checkout"),
    path("admin/orders/<uuid:order_id>/taxi-checkout", AdminCheckoutView.as_view(), name="admin-taxi-checkout"),
    path("admin/taxi/cities/<uuid:city_id>/categories/<uuid:category_id>/tariff", AdminTariffView.as_view(), name="admin-taxi-tariff"),
]
