from django.urls import path

from . import views

urlpatterns = [
    path("executors", views.PublicExecutors.as_view(), name="public-executors"),
    path("executors/<uuid:profile_id>", views.PublicExecutor.as_view(), name="public-executor"),
    path("executor/me", views.MyProfile.as_view(), name="my-executor-profile"),
    path("executor/me/vehicles", views.MyVehicles.as_view(), name="my-executor-vehicles"),
    path(
        "executor/me/vehicles/<uuid:vehicle_id>/capacity",
        views.MyVehicleCapacity.as_view(),
        name="my-executor-vehicle-capacity",
    ),
    path("executor/me/services", views.MyServices.as_view(), name="my-executor-services"),
    path(
        "executor/me/services/<uuid:service_id>/activation",
        views.MyServiceActivation.as_view(),
        name="my-executor-service-activation",
    ),
    path(
        "executor/me/services/<uuid:service_id>/schedule",
        views.MyServiceSchedule.as_view(),
        name="my-executor-service-schedule",
    ),
    path(
        "executor/me/availability", views.MyAvailability.as_view(), name="my-executor-availability"
    ),
    path(
        "executor/me/verification",
        views.MyVerifications.as_view(),
        name="my-executor-verifications",
    ),
    path(
        "executor/me/verification/<uuid:case_id>",
        views.MyVerification.as_view(),
        name="my-executor-verification",
    ),
    path(
        "executor/me/verification/<uuid:case_id>/history",
        views.MyVerificationHistory.as_view(),
        name="my-executor-verification-history",
    ),
    path(
        "executor/me/verification/<uuid:case_id>/documents",
        views.MyVerificationDocuments.as_view(),
        name="my-executor-verification-documents",
    ),
    path(
        "executor/me/verification/<uuid:case_id>/documents/<uuid:document_id>/content",
        views.MyVerificationDocumentContent.as_view(),
        name="my-executor-verification-document-content",
    ),
    path(
        "executor/me/verification/<uuid:case_id>/submit",
        views.MyVerificationSubmit.as_view(),
        name="my-executor-verification-submit",
    ),
]
