from django.urls import path

from . import views

app_name = "tickets"

urlpatterns = [
    path("", views.ticket_list, name="list"),
    path("export/", views.ticket_export, name="export"),
    path("new/", views.ticket_create, name="create"),
    path("report-issue/", views.emergency_report, name="emergency_report"),
    path("report-issue/thanks/<str:ticket_number>/", views.emergency_thanks, name="emergency_thanks"),
    path("support/", views.support_ticket_list, name="support_list"),
    path("<int:pk>/", views.ticket_detail, name="detail"),
    path("<int:pk>/reply/", views.ticket_reply, name="reply"),
    path("<int:pk>/status/<str:action>/", views.ticket_status_action, name="status_action"),
    path("<int:pk>/resolve/", views.ticket_resolve, name="resolve"),
    path("<int:pk>/escalate/", views.ticket_escalate, name="escalate"),
    path("<int:pk>/update/", views.ticket_update, name="update"),
    path(
        "<int:ticket_pk>/attachments/<int:attachment_pk>/download/",
        views.attachment_download,
        name="attachment_download",
    ),
]
