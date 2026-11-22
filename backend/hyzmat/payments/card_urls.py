from django.urls import path

from .card_views import SavedCardCollectionView, SavedCardDetailView

urlpatterns = [
    path("me/saved-cards", SavedCardCollectionView.as_view(), name="saved-card-list"),
    path("me/saved-cards/<uuid:card_id>", SavedCardDetailView.as_view(), name="saved-card-detail"),
]
