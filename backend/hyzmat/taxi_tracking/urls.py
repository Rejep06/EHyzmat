from django.urls import path

from .views import TaxiOrderTracking, TaxiPointCollection, TaxiTrackingMe

urlpatterns = [
    path("executor/me/taxi-tracking", TaxiTrackingMe.as_view(), name="taxi-tracking-me"),
    path(
        "executor/me/taxi-tracking/points",
        TaxiPointCollection.as_view(),
        name="taxi-tracking-points",
    ),
    path("taxi-orders/<uuid:order_id>/tracking", TaxiOrderTracking.as_view(), name="taxi-tracking"),
]
