from django.urls import path

from .calendar_views import AppointmentStaffScheduleView

urlpatterns = [
    path(
        "executor/me/appointment-staff/<uuid:staff_id>/schedule",
        AppointmentStaffScheduleView.as_view(),
        name="appointment-staff-schedule",
    ),
]
