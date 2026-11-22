import time
from datetime import timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.backends.postgresql.psycopg_any import DateTimeTZRange
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from hyzmat.access_control.authentication import ADMIN_SESSION
from hyzmat.access_control.models import (
    Action,
    Permission,
    Restriction,
    RestrictionKind,
    Role,
    RoleGrant,
    Scope,
)
from hyzmat.audit.models import AdminAction
from hyzmat.cases.models import (
    CasePriority,
    CaseReason,
    CaseStatus,
    CaseTarget,
    Complaint,
    DisputeCase,
)
from hyzmat.catalog.models import (
    AssignmentMode,
    Category,
    CategoryAvailability,
    CategoryGroup,
    CategoryWorkflowConfig,
    PricingModel,
    Workflow,
)
from hyzmat.executors.models import (
    ExecutorProfile,
    ExecutorService,
    VerificationCase,
    VerificationKind,
    VerificationState,
)
from hyzmat.geo.models import City, Region, RegionKind
from hyzmat.notifications.models import EventTopic, OutboxEvent
from hyzmat.orders.models import (
    CapacityReservation,
    CompletionOutcome,
    Order,
    OrderAssignment,
    OrderStatus,
    SearchRound,
)

from ..models import RemedialVisit, Review, VisitState
from ..remedial import expire_due


class ReputationApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.customer = users.create(phone="+99361000701")
        cls.executor = users.create(phone="+99361000702")
        cls.outsider = users.create(phone="+99361000703")
        cls.staff = users.create(phone="+99361000704")
        cls.region = Region.objects.create(
            code="review-region",
            kind=RegionKind.VELAYAT,
            name_ru="Region",
            name_tk="Region",
            is_launched=True,
            source_reference="review fixture",
        )
        cls.city = City.objects.create(
            region=cls.region,
            code="review-city",
            name_ru="City",
            name_tk="City",
            is_launched=True,
            source_reference="review fixture",
        )
        cls.group = CategoryGroup.objects.create(
            code="review-group",
            name_ru="Group",
            name_tk="Group",
            is_published=True,
        )
        cls.profile = ExecutorProfile.objects.create(
            user=cls.executor,
            display_name="Executor",
            home_city=cls.city,
        )
        cls.profile.identity_approved_case = VerificationCase.objects.create(
            profile=cls.profile,
            region=cls.region,
            kind=VerificationKind.IDENTITY,
            state=VerificationState.APPROVED,
        )
        cls.profile.save(update_fields=["identity_approved_case"])
        cls.category = cls.create_category("review-first")
        cls.other_category = cls.create_category("review-second")
        cls.order, cls.assignment = cls.create_order(cls.category)

    @classmethod
    def create_category(cls, code):
        category = Category.objects.create(
            group=cls.group,
            code=code,
            name_ru="Category",
            name_tk="Category",
            workflow=Workflow.HOME_SERVICE,
            is_published=True,
        )
        category.current_config = CategoryWorkflowConfig.objects.create(
            category=category,
            assignment_modes=[AssignmentMode.DIRECT],
            default_assignment_mode=AssignmentMode.DIRECT,
            pricing_models=[PricingModel.NEGOTIATED],
        )
        category.save(update_fields=["current_config"])
        CategoryAvailability.objects.create(category=category, region=cls.region, is_enabled=True)
        service = ExecutorService.objects.create(
            profile=cls.profile,
            category=category,
            city=cls.city,
            pricing_model=PricingModel.NEGOTIATED,
            is_active=True,
        )
        service.approved_case = VerificationCase.objects.create(
            profile=cls.profile,
            region=cls.region,
            service=service,
            category=category,
            kind=VerificationKind.CATEGORY,
            state=VerificationState.APPROVED,
        )
        service.save(update_fields=["approved_case"])
        return category

    @classmethod
    def create_order(cls, category, status=OrderStatus.COMPLETED):
        now = timezone.now()
        order = Order.objects.create(
            client=cls.customer,
            city=cls.city,
            category=category,
            workflow=Workflow.HOME_SERVICE,
            assignment_mode=AssignmentMode.DIRECT,
            pricing_model=PricingModel.NEGOTIATED,
            status=status,
            status_version=5,
            search_round=1,
            completion_outcome=CompletionOutcome.CLIENT_REPORTED_PROBLEM
            if status == OrderStatus.COMPLETED
            else None,
        )
        round_ = SearchRound.objects.create(
            order=order,
            number=1,
            agreement_version=1,
            assignment_mode=AssignmentMode.DIRECT,
            started_at=now - timedelta(days=3),
            expires_at=now - timedelta(days=2),
            closed_at=now - timedelta(days=2),
        )
        assignment = OrderAssignment.objects.create(
            order=order,
            search_round=round_,
            executor=cls.executor,
            assigned_at=round_.closed_at,
            released_at=now - timedelta(days=1) if status == OrderStatus.COMPLETED else None,
        )
        return order, assignment

    def setUp(self):
        self.customer_api = self.api(self.customer)
        self.executor_api = self.api(self.executor)
        self.other_api = self.api(self.outsider)
        self.admin_api = self.api(self.staff)

    @staticmethod
    def api(user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    @staticmethod
    def command(api, path, body, *, version=5, key=None):
        return api.post(
            path,
            body,
            format="json",
            HTTP_IDEMPOTENCY_KEY=str(key or uuid4()),
            HTTP_IF_MATCH=f'"{version}"',
        )

    def test_reviews_require_participation_and_retry_without_duplicates(self):
        path = "/api/v1/reviews"
        body = {"order_id": str(self.order.pk), "score": 4, "text": "Проверка"}
        self.assertEqual(self.command(self.other_api, path, body).status_code, 404)
        self.assertEqual(self.command(self.customer_api, path, body, version=4).status_code, 412)
        invalid = self.command(
            self.customer_api, path, {**body, "target_id": str(self.outsider.pk)}
        )
        self.assertEqual(invalid.status_code, 400, invalid.content)
        key = uuid4()
        created = self.command(self.customer_api, path, body, key=key)
        self.assertEqual(created.status_code, 201, created.content)
        self.assertTrue(self.command(self.customer_api, path, body, key=key).json()["replayed"])
        changed = self.command(self.customer_api, path, {**body, "score": 2}, key=key)
        self.assertEqual(changed.json()["error"]["code"], "IDEMPOTENCY_CONFLICT")
        duplicate = self.command(self.customer_api, path, body)
        self.assertEqual(duplicate.json()["error"]["code"], "REVIEW_ALREADY_SUBMITTED")
        self.assertEqual(self.command(self.executor_api, path, body).status_code, 201)
        self.assertEqual(Review.objects.count(), 2)
        review_url = f"{path}/{created.json()['object_id']}"
        self.assertEqual(self.executor_api.get(review_url).status_code, 404)
        self.assertEqual(self.customer_api.get(review_url)["ETag"], '"1"')

    def test_rating_by_category_and_audited_text_moderation(self):
        path = "/api/v1/reviews"
        input_ = {"order_id": str(self.order.pk), "score": 4, "text": "Текст после проверки"}
        result = self.command(self.customer_api, path, input_)
        self.assertEqual(result.status_code, 201, result.content)
        public = APIClient()
        catalog = "/api/v1/executors"
        profile_path = f"{catalog}/{self.profile.pk}"
        snapshot = public.get(profile_path)
        self.assertEqual(snapshot.status_code, 200, snapshot.content)
        services = {item["category_id"]: item for item in snapshot.json()["services"]}
        self.assertEqual(services[str(self.category.pk)]["rating"], 4.0)
        self.assertEqual(services[str(self.category.pk)]["review_count"], 1)
        self.assertIsNone(services[str(self.other_category.pk)]["rating"])
        self.assertEqual(services[str(self.other_category.pk)]["review_count"], 0)
        self.assertEqual(public.get(catalog, {"min_rating": 4.1}).json()["results"], [])
        filtered = public.get(catalog, {"min_rating": 4, "min_reviews": 1}).json()["results"]
        self.assertEqual(
            [item["category_id"] for item in filtered[0]["services"]], [str(self.category.pk)]
        )
        public_reviews = f"{profile_path}/reviews"
        row = public.get(public_reviews).json()["results"][0]
        self.assertIsNone(row["text"])
        self.assertEqual(set(row), {"id", "category_id", "score", "text", "created_on"})

        scope = Scope.objects.create(region_id=self.region.pk, category_id=self.category.pk)
        grant = RoleGrant.objects.create(
            user=self.staff, scope=scope, role=Role.MODERATOR, reason="test"
        )
        grant.permissions.add(Permission.objects.get_or_create(code=Action.REVIEWS_MODERATE)[0])
        decision_path = f"/api/v1/admin/reviews/{row['id']}/moderation"
        decision = {"text_state": "PUBLISHED", "rating_included": True, "reason": "Reviewed"}
        self.assertEqual(
            self.command(self.admin_api, decision_path, decision, version=1).status_code, 403
        )
        session = self.admin_api.session
        session[ADMIN_SESSION] = {"reauthenticated_at": time.time()}
        session.save()
        approved = self.command(self.admin_api, decision_path, decision, version=1)
        self.assertEqual(approved.status_code, 200, approved.content)
        self.assertEqual(public.get(public_reviews).json()["results"][0]["text"], input_["text"])
        self.assertEqual(AdminAction.objects.get(event__target_id=row["id"]).reason, "Reviewed")
        denied_scope = self.command(
            self.customer_api,
            path,
            {
                **input_,
                "order_id": str(self.create_order(self.other_category)[0].pk),
            },
        )
        self.assertEqual(denied_scope.status_code, 201, denied_scope.content)
        outside = f"/api/v1/admin/reviews/{denied_scope.json()['object_id']}/moderation"
        self.assertEqual(
            self.command(self.admin_api, outside, decision, version=1).status_code, 404
        )
        excluded = self.command(
            self.admin_api,
            decision_path,
            {**decision, "rating_included": False},
            version=2,
        )
        self.assertEqual(excluded.status_code, 200, excluded.content)
        self.assertEqual(
            public.get(public_reviews, {"category_id": str(self.category.pk)}).json()["results"], []
        )

    def complaint(self, *, visible=True, priority=CasePriority.STANDARD):
        complaint = Complaint.objects.create(
            reporter=self.customer,
            reported_user=self.executor,
            order=self.order,
            region=self.region,
            category=self.category,
            target_type=CaseTarget.ORDER,
            reason=CaseReason.SERVICE_QUALITY,
            priority=priority,
            description="Исправить работу",
            desired_resolution="Исправление",
        )
        DisputeCase.objects.create(
            complaint=complaint,
            assigned_to=self.staff,
            status=CaseStatus.AWAITING_PARTIES,
            deadline_at=timezone.now() + timedelta(days=2),
            respondent_visible_at=timezone.now() if visible else None,
        )
        return complaint

    def proposal(self, complaint):
        start = timezone.now() + timedelta(days=1)
        path = f"/api/v1/orders/{self.order.pk}/remedial-visits"
        body = {
            "complaint_id": str(complaint.pk),
            "scope": "Исправить протечку",
            "starts_at": start.isoformat(),
            "ends_at": (start + timedelta(hours=2)).isoformat(),
        }
        return path, body

    def test_remedial_consent_reserves_and_releases_shared_capacity(self):
        complaint = self.complaint()
        path, body = self.proposal(complaint)
        self.assertEqual(self.command(self.customer_api, path, body).status_code, 404)
        result = self.command(self.executor_api, path, body)
        self.assertEqual(result.status_code, 201, result.content)
        visit_id = result.json()["object_id"]
        visit_path = f"/api/v1/remedial-visits/{visit_id}"
        status_path = f"{visit_path}/transition"
        self.assertEqual(self.other_api.get(visit_path).status_code, 404)
        self.assertEqual(
            self.command(
                self.executor_api, status_path, {"action": "ACCEPT"}, version=1
            ).status_code,
            409,
        )
        self.assertFalse(CapacityReservation.objects.exists())
        info = self.customer_api.get(visit_path).json()
        self.assertEqual(info["additional_charge_minor"], 0)
        self.assertEqual(info["available_actions"], ["ACCEPT", "DECLINE"])
        visit = RemedialVisit.objects.get(pk=visit_id)
        overlap = DateTimeTZRange(visit.starts_at, visit.ends_at)
        capacity = CapacityReservation.objects.create(
            assignment=self.assignment,
            executor=self.executor,
            period=overlap,
        )
        conflict = self.command(self.customer_api, status_path, {"action": "ACCEPT"}, version=1)
        self.assertEqual(conflict.json()["error"]["code"], "CALENDAR_CONFLICT")
        capacity.released_at = timezone.now()
        capacity.save(update_fields=["released_at"])
        accepted = self.command(self.customer_api, status_path, {"action": "ACCEPT"}, version=1)
        self.assertEqual(accepted.status_code, 200, accepted.content)
        self.assertEqual(accepted["ETag"], '"2"')
        self.assertFalse(self.customer_api.get(visit_path).json()["safety_hold"])
        self.assertEqual(
            CapacityReservation.objects.filter(remedial_visit=visit, released_at=None).count(), 1
        )
        _, other_assignment = self.create_order(self.other_category, OrderStatus.ASSIGNED)
        with self.assertRaises(IntegrityError), transaction.atomic():
            CapacityReservation.objects.create(
                assignment=other_assignment, executor=self.executor, period=overlap
            )
        self.assertEqual(
            self.command(
                self.customer_api, status_path, {"action": "CANCEL"}, version=1
            ).status_code,
            412,
        )
        Restriction.objects.create(
            user=self.executor,
            issued_by=self.staff,
            kind=RestrictionKind.ACCOUNT,
            reason="test",
        )
        self.assertTrue(self.customer_api.get(visit_path).json()["safety_hold"])
        cancelled = self.command(self.customer_api, status_path, {"action": "CANCEL"}, version=2)
        self.assertEqual(cancelled.status_code, 200, cancelled.content)
        self.assertFalse(
            CapacityReservation.objects.filter(remedial_visit=visit, released_at=None).exists()
        )
        self.assertEqual(
            self.order.status_version, Order.objects.get(pk=self.order.pk).status_version
        )
        self.assertEqual(Order.objects.count(), 2)
        self.assertEqual(Complaint.objects.count(), 1)
        events = OutboxEvent.objects.filter(topic=EventTopic.REMEDIAL_UPDATED, entity_id=visit_id)
        self.assertEqual(
            list(events.order_by("entity_version").values_list("entity_version", flat=True)),
            [1, 2, 3],
        )

    def test_remedial_safety_scope_and_expiry(self):
        hidden = self.complaint(visible=False)
        path, body = self.proposal(hidden)
        self.assertEqual(self.command(self.executor_api, path, body).status_code, 404)
        visible = self.complaint()
        path, body = self.proposal(visible)
        result = self.command(self.executor_api, path, body)
        self.assertEqual(result.status_code, 201, result.content)
        visit_id = result.json()["object_id"]
        visit_path = f"/api/v1/remedial-visits/{visit_id}"
        action_url = f"{visit_path}/transition"
        restriction = Restriction.objects.create(
            user=self.executor,
            issued_by=self.staff,
            kind=RestrictionKind.ACCOUNT,
            reason="test",
        )
        self.assertEqual(self.customer_api.get(visit_path).json()["available_actions"], ["DECLINE"])
        self.assertEqual(
            self.command(
                self.customer_api, action_url, {"action": "ACCEPT"}, version=1
            ).status_code,
            403,
        )
        restriction.revoked_at = timezone.now()
        restriction.save(update_fields=["revoked_at"])
        safety = self.complaint(priority=CasePriority.SAFETY)
        self.assertEqual(
            self.command(
                self.customer_api, action_url, {"action": "ACCEPT"}, version=1
            ).status_code,
            409,
        )
        safety.dispute.status = CaseStatus.RESOLVED
        safety.dispute.save(update_fields=["status"])
        RemedialVisit.objects.filter(pk=visit_id).update(
            starts_at=timezone.now() - timedelta(seconds=1)
        )
        self.assertEqual(expire_due(), 1)
        self.assertEqual(expire_due(), 0)
        self.assertEqual(self.customer_api.get(visit_path).json()["status"], VisitState.EXPIRED)
