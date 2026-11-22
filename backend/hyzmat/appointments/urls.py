from django.urls import path

from . import views

urlpatterns = [
    path(
        "appointment-providers",
        views.AppointmentProviderCollectionView.as_view(),
        name="appointment-providers",
    ),
    path(
        "appointment-services",
        views.AppointmentServiceCollectionView.as_view(),
        name="appointment-services",
    ),
    path(
        "appointment-staff",
        views.AppointmentStaffCollectionView.as_view(),
        name="appointment-staff",
    ),
    path(
        "appointment-availability",
        views.AppointmentAvailabilityView.as_view(),
        name="appointment-availability",
    ),
    path("appointments", views.AppointmentCollectionView.as_view(), name="appointments"),
    path(
        "appointments/<uuid:booking_id>",
        views.AppointmentDetailView.as_view(),
        name="appointment-detail",
    ),
    path(
        "appointments/<uuid:booking_id>/revisions",
        views.AppointmentRevisionCollectionView.as_view(),
        name="appointment-revisions",
    ),
    path(
        "appointments/<uuid:booking_id>/reschedule",
        views.AppointmentRescheduleView.as_view(),
        name="appointment-reschedule",
    ),
    path(
        "appointments/<uuid:booking_id>/cancel",
        views.AppointmentCancelView.as_view(),
        name="appointment-cancel",
    ),
    path(
        "appointments/<uuid:booking_id>/check-in",
        views.AppointmentCheckInView.as_view(),
        name="appointment-check-in",
    ),
    path(
        "appointments/<uuid:booking_id>/start",
        views.AppointmentStartView.as_view(),
        name="appointment-start",
    ),
    path(
        "appointments/<uuid:booking_id>/complete",
        views.AppointmentCompleteView.as_view(),
        name="appointment-complete",
    ),
    path(
        "appointments/<uuid:booking_id>/no-show",
        views.AppointmentNoShowView.as_view(),
        name="appointment-no-show",
    ),
]
