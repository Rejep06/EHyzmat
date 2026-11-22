from django.urls import path

from . import chat_views as views

urlpatterns = [
    path("jobs/conversations", views.JobConversationsView.as_view(), name="job-conversations"),
    path(
        "jobs/conversations/<uuid:conversation_id>",
        views.JobConversationView.as_view(),
        name="job-conversation",
    ),
    path(
        "jobs/conversations/<uuid:conversation_id>/messages",
        views.JobMessagesView.as_view(),
        name="job-conversation-messages",
    ),
    path(
        "jobs/conversations/<uuid:conversation_id>/receipts",
        views.JobReceiptsView.as_view(),
        name="job-conversation-receipts",
    ),
]
