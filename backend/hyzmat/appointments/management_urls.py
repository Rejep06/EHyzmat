from django.urls import path

from . import management_views as views

urlpatterns = [
    path(
        "executor/me/appointment-providers",
        views.ProviderCollectionView.as_view(),
        name="appointment-management-providers",
    ),
    path(
        "executor/me/appointment-providers/<uuid:object_id>",
        views.ProviderDetailView.as_view(),
        name="appointment-management-provider",
    ),
    path(
        "executor/me/appointment-providers/<uuid:parent_id>/branches",
        views.BranchCollectionView.as_view(),
        name="appointment-management-branches",
    ),
    path(
        "executor/me/appointment-branches/<uuid:object_id>",
        views.BranchDetailView.as_view(),
        name="appointment-management-branch",
    ),
    path(
        "executor/me/appointment-branches/<uuid:parent_id>/staff",
        views.StaffCollectionView.as_view(),
        name="appointment-management-staff-list",
    ),
    path(
        "executor/me/appointment-staff/<uuid:object_id>",
        views.StaffDetailView.as_view(),
        name="appointment-management-staff",
    ),
    path(
        "executor/me/appointment-branches/<uuid:parent_id>/services",
        views.ServiceCollectionView.as_view(),
        name="appointment-management-services",
    ),
    path(
        "executor/me/appointment-services/<uuid:object_id>",
        views.ServiceDetailView.as_view(),
        name="appointment-management-service",
    ),
    path(
        "executor/me/appointment-services/<uuid:object_id>/staff",
        views.ServiceStaffView.as_view(),
        name="appointment-management-service-staff",
    ),
]
