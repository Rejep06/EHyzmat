from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import NotFound
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

from hyzmat.access_control.authentication import AdminSessionAuthentication, require_recent_mfa
from hyzmat.catalog.models import Workflow
from hyzmat.core.views import ErrorEnvelopeSerializer
from hyzmat.executors.services import public_profiles
from hyzmat.geo.http import (
    IDEMPOTENCY_KEY,
    IF_MATCH,
    PAGE_PARAMS,
    collection_response,
    command_key,
    versioned_response,
)
from hyzmat.orders.api_http import order_version, validated
from hyzmat.orders.models import Order

from . import remedial, reviews
from . import serializers as dto
from .models import Review

REVIEW_TAGS = ("reviews",)
ADMIN_TAGS = ("admin reviews",)
VISIT_TAGS = ("remedial visits",)
READ_ERRORS = {code: ErrorEnvelopeSerializer for code in (400, 401, 403, 404)}
WRITE_ERRORS = {**READ_ERRORS, **{code: ErrorEnvelopeSerializer for code in (409, 412, 428, 429)}}
ETAG = OpenApiParameter("ETag", str, OpenApiParameter.HEADER, response=[200, 201], required=True)
WRITE_HEADERS = [IDEMPOTENCY_KEY, IF_MATCH, ETAG]


def _detail(request, serializer, obj):
    return versioned_response(serializer(obj, context={"request": request}).data, obj.version)


def _receipt(result, *, status=200):
    return versioned_response(dto.ReputationReceipt(result).data, result.version, status=status)


def _query(request, serializer):
    form = serializer(data=request.query_params)
    form.is_valid(raise_exception=True)
    return form.validated_data


class MyReviews(APIView):
    @extend_schema(
        operation_id="listMyReviews",
        tags=REVIEW_TAGS,
        parameters=PAGE_PARAMS,
        responses={200: dto.PrivateReviewPage, **READ_ERRORS},
        description="Reviews written by the authenticated user.",
    )
    def get(self, request):
        return collection_response(
            request, Review.objects.filter(author=request.user), dto.PrivateReview
        )

    @extend_schema(
        operation_id="submitOrderReview",
        tags=REVIEW_TAGS,
        parameters=WRITE_HEADERS,
        request=dto.ReviewInput,
        responses={201: dto.ReputationReceipt, **WRITE_ERRORS},
        description=(
            "Submit one review of the other party on a completed order. If-Match is the quoted "
            "order status version. The score counts immediately. Text requires moderation."
        ),
    )
    def post(self, request):
        result = reviews.submit(
            actor=request.user,
            key=command_key(request),
            order_version=order_version(request),
            **validated(dto.ReviewInput, request),
        )
        return _receipt(result, status=201)


class MyReview(APIView):
    @extend_schema(
        operation_id="getMyReview",
        tags=REVIEW_TAGS,
        parameters=[ETAG],
        responses={200: dto.PrivateReview, **READ_ERRORS},
    )
    def get(self, request, review_id):
        row = get_object_or_404(Review.objects.filter(author=request.user), pk=review_id)
        return _detail(request, dto.PrivateReview, row)


class ExecutorReviews(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()

    @extend_schema(
        operation_id="listPublicExecutorReviews",
        tags=REVIEW_TAGS,
        parameters=[*PAGE_PARAMS, dto.PublicReviewQuery],
        responses={200: dto.PublicReviewPage, **READ_ERRORS},
        description="Anonymous reviews counted in the executor's public service categories.",
    )
    def get(self, request, profile_id):
        filters = _query(request, dto.PublicReviewQuery)
        profile = get_object_or_404(public_profiles(filters), pk=profile_id)
        categories = {service.category_id for service in profile.public_services}
        rows = reviews.counted_executor_reviews().filter(
            target_id=profile.user_id,
            category_id__in=categories,
        )
        return collection_response(request, rows, dto.PublicReview)


class StaffReviews(APIView):
    authentication_classes = (AdminSessionAuthentication,)

    @extend_schema(
        operation_id="listAdminReviews",
        tags=ADMIN_TAGS,
        parameters=[*PAGE_PARAMS, dto.StaffReviewQuery],
        responses={200: dto.StaffReviewPage, **READ_ERRORS},
        description="Review queue in the moderator's authorized category and region scope.",
    )
    def get(self, request):
        require_recent_mfa(request)
        rows = reviews.staff_reviews(request.user).filter(**_query(request, dto.StaffReviewQuery))
        return collection_response(request, rows.select_related("order__city"), dto.StaffReview)


class StaffReviewModeration(APIView):
    authentication_classes = (AdminSessionAuthentication,)

    @extend_schema(
        operation_id="moderateOrderReview",
        tags=ADMIN_TAGS,
        parameters=WRITE_HEADERS,
        request=dto.ReviewModerationInput,
        responses={200: dto.ReputationReceipt, **WRITE_ERRORS},
        description="Decide text publication and rating inclusion separately with an audit reason.",
    )
    def post(self, request, review_id):
        require_recent_mfa(request)
        result = reviews.moderate(
            request,
            review_id,
            key=command_key(request),
            version=order_version(request),
            **validated(dto.ReviewModerationInput, request),
        )
        return _receipt(result)


def _visits(request):
    return remedial.visible_visits(request.user).select_related(
        "order__city",
        "order__client",
        "executor",
        "complaint__dispute",
    )


class OrderRemedialVisits(APIView):
    @extend_schema(
        operation_id="listOrderRemedialVisits",
        tags=VISIT_TAGS,
        parameters=PAGE_PARAMS,
        responses={200: dto.RemedialVisitPage, **READ_ERRORS},
    )
    def get(self, request, order_id):
        order = get_object_or_404(Order.objects.filter(workflow=Workflow.HOME_SERVICE), pk=order_id)
        if request.user.pk not in (order.client_id, reviews.final_executor_id(order)):
            raise NotFound()
        return collection_response(
            request, _visits(request).filter(order_id=order_id), dto.RemedialVisitDetail
        )

    @extend_schema(
        operation_id="proposeRemedialVisit",
        tags=VISIT_TAGS,
        parameters=WRITE_HEADERS,
        request=dto.RemedialProposalInput,
        responses={201: dto.ReputationReceipt, **WRITE_ERRORS},
        description=(
            "The executor proposes a zero-charge visit on a shared active quality complaint. "
            "If-Match is the quoted status version of the completed HOME_SERVICE order."
        ),
    )
    def post(self, request, order_id):
        result = remedial.propose(
            actor=request.user,
            order_id=order_id,
            key=command_key(request),
            order_version=order_version(request),
            **validated(dto.RemedialProposalInput, request),
        )
        return _receipt(result, status=201)


class RemedialVisit(APIView):
    @extend_schema(
        operation_id="getRemedialVisit",
        tags=VISIT_TAGS,
        parameters=[ETAG],
        responses={200: dto.RemedialVisitDetail, **READ_ERRORS},
    )
    def get(self, request, visit_id):
        row = get_object_or_404(_visits(request), pk=visit_id)
        return _detail(request, dto.RemedialVisitDetail, row)


class RemedialTransition(APIView):
    @extend_schema(
        operation_id="transitionRemedialVisit",
        tags=VISIT_TAGS,
        parameters=WRITE_HEADERS,
        request=dto.RemedialTransitionInput,
        responses={200: dto.ReputationReceipt, **WRITE_ERRORS},
        description=(
            "The client may accept, decline or confirm completion. Either party can cancel an "
            "accepted visit. Acceptance reserves the exact interval in the common calendar."
        ),
    )
    def post(self, request, visit_id):
        result = remedial.transition(
            actor=request.user,
            visit_id=visit_id,
            key=command_key(request),
            version=order_version(request),
            **validated(dto.RemedialTransitionInput, request),
        )
        return _receipt(result)
