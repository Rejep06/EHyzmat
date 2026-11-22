from django.db.models import Avg, Count, OuterRef, Q, Subquery, Value
from django.db.models.functions import Coalesce
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.access_control.authorization import is_restricted, scoped_queryset
from hyzmat.access_control.models import Action, Role
from hyzmat.appointments.booking_models import AppointmentBooking, BookingStatus
from hyzmat.audit.services import record_admin_action
from hyzmat.catalog.models import Workflow
from hyzmat.core.errors import DomainError
from hyzmat.orders.commands import lock_order
from hyzmat.orders.models import OrderStatus

from .commands import execute, expect_version
from .models import Review, ReviewTargetRole, ReviewTextState

MODERATE_PERMISSION = Action.REVIEWS_MODERATE


def final_executor_id(order):
    if order.workflow == Workflow.APPOINTMENT:
        booking = (
            AppointmentBooking.objects.filter(order=order, status=BookingStatus.COMPLETED)
            .values("resource__executor_id", "service__branch__provider__owner_id")
            .first()
        )
        if booking is None:
            return None
        return booking["resource__executor_id"] or booking["service__branch__provider__owner_id"]
    return (
        order.assignments.filter(search_round__number=order.search_round)
        .order_by("-assigned_at", "-pk")
        .values_list("executor_id", flat=True)
        .first()
    )


def submit(*, actor, order_id, score, text, order_version, key):
    def apply():
        order = lock_order(order_id)
        if order.status != OrderStatus.COMPLETED:
            if actor.pk != order.client_id:
                raise NotFound()
            raise DomainError("INVALID_TRANSITION", "Заказ ещё не завершён.", status_code=409)
        executor_id = final_executor_id(order)
        if actor.pk not in (order.client_id, executor_id):
            raise NotFound()
        expect_version(order.status_version, order_version)
        if is_restricted(
            actor, "reviews.create", region_id=order.city.region_id, category_id=order.category_id
        ):
            raise DomainError("FORBIDDEN_SCOPE", "Действие ограничено.", status_code=403)
        if executor_id is None or executor_id == order.client_id:
            raise DomainError("INVALID_TRANSITION", "У заказа нет второй стороны.", status_code=409)
        if Review.objects.filter(order=order, author=actor).exists():
            raise DomainError("REVIEW_ALREADY_SUBMITTED", "Отзыв уже отправлен.", status_code=409)
        client_author = actor.pk == order.client_id
        return Review.objects.create(
            order=order,
            category_id=order.category_id,
            author=actor,
            target_id=executor_id if client_author else order.client_id,
            target_role=ReviewTargetRole.EXECUTOR if client_author else ReviewTargetRole.CLIENT,
            score=score,
            text=text,
            text_state=ReviewTextState.PENDING if text else ReviewTextState.NO_TEXT,
        )

    payload = {"order_id": order_id, "score": score, "text": text, "order_version": order_version}
    return execute(actor, "review.submit", key, payload, apply)


def counted_executor_reviews():
    return Review.objects.filter(target_role=ReviewTargetRole.EXECUTOR, rating_included=True)


def annotate_service_ratings(services):
    aggregates = (
        counted_executor_reviews()
        .filter(target_id=OuterRef("profile__user_id"), category_id=OuterRef("category_id"))
        .order_by()
        .values("target_id", "category_id")
        .annotate(average=Avg("score"), count=Count("pk"))
    )
    return services.annotate(
        rating=Subquery(aggregates.values("average")),
        review_count=Coalesce(Subquery(aggregates.values("count")), Value(0)),
    )


def staff_reviews(actor):
    return scoped_queryset(
        Review.objects.exclude(Q(author=actor) | Q(target=actor)),
        actor,
        MODERATE_PERMISSION,
        region_field="order__city__region_id",
        category_field="category_id",
        roles=(Role.SUPER_ADMIN, Role.MODERATOR),
    )


def moderate(request, review_id, *, key, version, text_state, rating_included, reason):
    actor = request.user
    if not staff_reviews(actor).filter(pk=review_id).exists():
        raise NotFound()

    def apply():
        review = staff_reviews(actor).select_for_update(of=("self",)).filter(pk=review_id).first()
        if review is None:
            raise NotFound()
        expect_version(review.version, version)
        if (text_state == ReviewTextState.NO_TEXT) != (review.text == ""):
            raise DomainError("BAD_REQUEST", "Статус текста не соответствует содержанию.")
        if (review.text_state, review.rating_included) == (text_state, rating_included):
            raise DomainError("INVALID_TRANSITION", "Решение совпадает с текущим.", status_code=409)
        review.text_state = text_state
        review.rating_included = rating_included
        review.version += 1
        review.updated_at = timezone.now()
        review.save(update_fields=("text_state", "rating_included", "version", "updated_at"))
        record_admin_action(request, MODERATE_PERMISSION, "Review", review.pk, reason)
        return review

    payload = {
        "review_id": review_id,
        "version": version,
        "text_state": text_state,
        "rating_included": rating_included,
        "reason": reason,
    }
    return execute(actor, "review.moderate", key, payload, apply)
