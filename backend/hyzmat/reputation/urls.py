from django.urls import path

from . import views

urlpatterns = [
    path("reviews", views.MyReviews.as_view()),
    path("reviews/<uuid:review_id>", views.MyReview.as_view()),
    path("executors/<uuid:profile_id>/reviews", views.ExecutorReviews.as_view()),
    path("admin/reviews", views.StaffReviews.as_view()),
    path("admin/reviews/<uuid:review_id>/moderation", views.StaffReviewModeration.as_view()),
    path("orders/<uuid:order_id>/remedial-visits", views.OrderRemedialVisits.as_view()),
    path("remedial-visits/<uuid:visit_id>", views.RemedialVisit.as_view()),
    path("remedial-visits/<uuid:visit_id>/transition", views.RemedialTransition.as_view()),
]
