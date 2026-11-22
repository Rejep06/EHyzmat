from django.urls import path

from . import views

urlpatterns = [
    path("category-groups", views.CategoryGroupListView.as_view()),
    path("categories", views.CategoryListView.as_view()),
    path("category-proposals", views.ProposalListView.as_view()),
    path("category-proposals/<uuid:pk>", views.ProposalDetailView.as_view()),
    path("category-proposals/<uuid:pk>/submit", views.ProposalSubmitView.as_view()),
    path("admin/category-proposals", views.AdminProposalListView.as_view()),
    path("admin/category-proposals/<uuid:pk>", views.AdminProposalDetailView.as_view()),
    path("admin/category-proposals/<uuid:pk>/review", views.AdminProposalReviewView.as_view()),
    path(
        "admin/category-proposals/<uuid:pk>/transition", views.AdminProposalTransitionView.as_view()
    ),
    path("admin/category-groups", views.AdminGroupListView.as_view()),
    path("admin/category-groups/<uuid:pk>", views.AdminGroupDetailView.as_view()),
    path("admin/categories", views.AdminCategoryListView.as_view()),
    path("admin/categories/<uuid:pk>", views.AdminCategoryDetailView.as_view()),
    path("admin/categories/<uuid:pk>/policies", views.AdminCategoryConfigView.as_view()),
    path("admin/categories/<uuid:pk>/publication", views.AdminCategoryPublicationView.as_view()),
    path(
        "admin/categories/<uuid:pk>/publication/preview",
        views.AdminCategoryPublicationPreviewView.as_view(),
    ),
    path("admin/categories/<uuid:pk>/availability", views.AdminCategoryAvailabilityView.as_view()),
    path("admin/categories/<uuid:pk>/requirements", views.AdminCategoryRequirementView.as_view()),
]
