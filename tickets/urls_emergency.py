"""No-login emergency ticket routes exposed on the master/admin domain."""

from django.urls import path

from . import views

app_name = "tickets"

urlpatterns = [
    path("report-issue/", views.emergency_report, name="emergency_report"),
    path(
        "report-issue/thanks/<str:ticket_number>/",
        views.emergency_thanks,
        name="emergency_thanks",
    ),
]
