from django.urls import path

from . import views

urlpatterns = [
    path("conversations", views.ConversationsView.as_view(), name="conversations"),
    path(
        "conversations/<uuid:conversation_id>",
        views.ConversationView.as_view(),
        name="conversation",
    ),
    path(
        "conversations/<uuid:conversation_id>/messages",
        views.MessagesView.as_view(),
        name="conversation-messages",
    ),
    path(
        "conversations/<uuid:conversation_id>/receipts",
        views.ReceiptsView.as_view(),
        name="conversation-receipts",
    ),
    path("uploads", views.UploadsView.as_view(), name="private-uploads"),
    path(
        "uploads/<uuid:attachment_id>/content",
        views.UploadContentView.as_view(),
        name="private-upload-content",
    ),
]
