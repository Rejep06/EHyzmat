from datetime import timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from hyzmat.access_control.models import (
    Action,
    Permission,
    Restriction,
    RestrictionKind,
    Role,
    RoleGrant,
    Sanction,
    Scope,
)
from hyzmat.accounts.sessions import start_session
from hyzmat.audit.models import AccessLog, AdminAction
from hyzmat.case_evidence.models import CaseEvidence
from hyzmat.catalog.models import AssignmentMode, Category, CategoryGroup, PricingModel, Workflow
from hyzmat.geo.models import City, Region, RegionKind
from hyzmat.jobs.application_models import JobApplication
from hyzmat.jobs.tests.test_applications import JobApplicationFixtures
from hyzmat.notifications.events import event_envelope, publish_pending
from hyzmat.notifications.models import OutboxEvent
from hyzmat.orders.models import Order, OrderAssignment, OrderStatus, SearchRound
from hyzmat.reputation.models import RemedialVisit, VisitState

from ..models import CaseAction, CaseAppealStatus, CaseStatus, Complaint

BASE = "/api/v1"
CASES = f"{BASE}/complaints"
ADMIN = f"{BASE}/admin/complaints"
DETAIL_HEADERS = {"X-Access-Reason": "Check the complaint assigned for investigation."}


def api(actor):
    client = APIClient()
    client.force_authenticate(actor)
    return client


def post(client, url, body, *, version=None, key=None):
    headers = {"Idempotency-Key": str(key or uuid4())}
    if version is not None:
        headers["If-Match"] = f'"{version}"'
    return client.post(url, body, format="json", headers=headers)


class CasesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        (
            cls.reporter,
            cls.respondent,
            cls.outsider,
            cls.operator,
            cls.reviewer,
            cls.wrong_region,
            cls.other_operator,
        ) = [users.create(phone=f"+9936284000{i}") for i in range(7)]
        cls.region = Region.objects.create(
            kind=RegionKind.VELAYAT, code="case-test", name_ru="Регион", name_tk="Welaýat"
        )
        other_region = Region.objects.create(
            kind=RegionKind.VELAYAT, code="case-other", name_ru="Другой", name_tk="Başga"
        )
        city = City.objects.create(
            region=cls.region, code="case-city", name_ru="Город", name_tk="Şäher"
        )
        group = CategoryGroup.objects.create(
            code="case-services", name_ru="Услуги", name_tk="Hyzmat"
        )
        cls.category = Category.objects.create(
            code="case-category",
            group=group,
            name_ru="Услуга",
            name_tk="Hyzmat",
            workflow=Workflow.HOME_SERVICE,
            is_published=True,
        )
        cls.order = Order.objects.create(
            client=cls.reporter,
            category=cls.category,
            city=city,
            workflow=Workflow.HOME_SERVICE,
            assignment_mode=AssignmentMode.DIRECT,
            pricing_model=PricingModel.FIXED,
            status=OrderStatus.COMPLETED,
            search_round=1,
        )
        now = timezone.now()
        search = SearchRound.objects.create(
            order=cls.order,
            number=1,
            assignment_mode=AssignmentMode.DIRECT,
            agreement_version=1,
            started_at=now,
            expires_at=now + timedelta(minutes=5),
            closed_at=now,
        )
        OrderAssignment.objects.create(
            order=cls.order,
            search_round=search,
            executor=cls.respondent,
            assigned_at=now,
            released_at=now,
        )
        scope = Scope.objects.create(region_id=cls.region.pk, category_id=cls.category.pk)
        other_scope = Scope.objects.create(region_id=other_region.pk, category_id=cls.category.pk)
        review, _ = Permission.objects.get_or_create(code=Action.COMPLAINTS_REVIEW)
        arbitrate, _ = Permission.objects.get_or_create(code=Action.COMPLAINTS_ARBITRATE)
        for operator, operator_scope in (
            (cls.operator, scope),
            (cls.reviewer, scope),
            (cls.wrong_region, other_scope),
            (cls.other_operator, scope),
        ):
            grant = RoleGrant.objects.create(
                user=operator, role=Role.SUPPORT, scope=operator_scope, reason="Assigned for tests"
            )
            grant.permissions.add(review)
            if operator in (cls.reviewer, cls.operator):
                grant.permissions.add(arbitrate)

    def setUp(self):
        self.mobile = api(self.reporter)
        self.other = api(self.respondent)
        self.staff = api(self.operator)

    def create(self, *, client=None, key=None, **changes):
        return post(
            client or self.mobile,
            CASES,
            {
                "target_type": "ORDER",
                "target_id": str(self.order.pk),
                "reason": "SERVICE_QUALITY",
                "description": "Private client report",
                "desired_resolution": "Review the visit",
                **changes,
            },
            key=key,
        )

    def staff_command(self, case_id, command, version, *, client=None, key=None, **fields):
        return post(
            client or self.staff,
            f"{ADMIN}/{case_id}/actions",
            {"command": command, "reason": "Private staff reason", **fields},
            version=version,
            key=key,
        )

    def test_neutral_assignment_query_includes_all_visible_cases(self):
        session = self.staff.session
        session["hyzmat_admin_v1"] = {"reauthenticated_at": timezone.now().timestamp()}
        session.save()
        mine, someone_elses, unassigned = [
            self.create(description=f"Fixture complaint {number}").data["complaint_id"]
            for number in range(3)
        ]
        self.assertEqual(self.staff_command(mine, "ASSIGN", 1).status_code, 200)
        self.assertEqual(
            self.staff_command(
                someone_elses, "ASSIGN", 1, assignee_id=str(self.other_operator.pk)
            ).status_code,
            200,
        )

        def ids(path):
            return {row["id"] for row in self.staff.get(path).data["results"]}

        self.assertEqual(ids(ADMIN), {mine, someone_elses, unassigned})
        self.assertEqual(ids(f"{ADMIN}?assigned_to_me=true"), {mine})
        self.assertEqual(ids(f"{ADMIN}?assigned_to_me=false"), {someone_elses, unassigned})
        cursor = self.staff.get(f"{ADMIN}?limit=1").data["next_cursor"]
        self.assertIsNotNone(cursor)
        self.assertEqual(
            self.staff.get(
                ADMIN, {"limit": 1, "cursor": cursor, "assigned_to_me": False}
            ).status_code,
            400,
        )
        self.assertEqual(api(self.wrong_region).get(ADMIN).data["results"], [])

    def test_scoped_assignment_and_unicode_statements(self):
        session = self.staff.session
        session["hyzmat_admin_v1"] = {"reauthenticated_at": timezone.now().timestamp()}
        session.save()
        submitted = self.create()
        path = f"{ADMIN}/{submitted.data['complaint_id']}"
        payload = {"purpose": "CASE_REVIEW", "reason": "Изучение açıklama boýunça"}
        candidates = self.staff.post(f"{path}/assignment-candidates", payload, format="json")
        self.assertEqual(candidates.status_code, 200, candidates.data)
        self.assertEqual(
            {target["id"] for target in candidates.data["results"]},
            {str(self.operator.pk), str(self.reviewer.pk), str(self.other_operator.pk)},
        )
        actions = self.staff.get(f"{path}/action-state").data["available_actions"]
        self.assertEqual([row["command"] for row in actions if row["allowed"]], ["ASSIGN"])
        wrong_assignment = self.staff_command(
            submitted.data["complaint_id"], "ASSIGN", 1, assignee_id=str(self.wrong_region.pk)
        )
        self.assertEqual(wrong_assignment.status_code, 403)
        assigned = self.staff_command(submitted.data["complaint_id"], "ASSIGN", 1)
        self.assertEqual(assigned.status_code, 200)
        self.staff_command(
            submitted.data["complaint_id"],
            "REQUEST_STATEMENTS",
            2,
            participant_note="Please send statements",
            invite_respondent=True,
        )
        mobile_path = f"{CASES}/{submitted.data['complaint_id']}/statements"
        self.assertEqual(
            post(self.mobile, mobile_path, {"body": "Reporter text"}, version=3).status_code, 200
        )
        self.assertEqual(
            post(self.other, mobile_path, {"body": "Respondent text"}, version=4).status_code, 200
        )
        statements_url = f"{path}/statements"
        self.assertEqual(self.staff.post(statements_url, payload, format="json").status_code, 404)
        protected = self.staff.post(f"{path}/history", payload, format="json")
        self.assertEqual(protected.status_code, 200, protected.data)
        self.assertTrue(all(item["statement"] is None for item in protected.data["results"]))
        access = AccessLog.objects.get(event__action="complaints.history.read")
        self.assertEqual(access.reason, payload["reason"])
        self.assertEqual(access.purpose, "CASE_REVIEW")

        grant = RoleGrant.objects.get(user=self.operator)
        allowed, _ = Permission.objects.get_or_create(code=Action.COMPLAINTS_STATEMENTS_READ)
        grant.permissions.add(allowed)
        private_page = self.staff.post(f"{statements_url}?limit=1", payload, format="json")
        self.assertEqual(private_page.status_code, 200, private_page.data)
        self.assertEqual(private_page.data["results"][0]["side"], "REPORTER")
        self.assertEqual(private_page.data["results"][0]["body"], "Reporter text")
        cursor = private_page.data["next_cursor"]
        self.assertIsNotNone(cursor)
        cursor_url = f"{statements_url}?limit=1&cursor={cursor}"
        second_page = self.staff.post(cursor_url, payload, format="json")
        self.assertEqual(second_page.data["results"][0]["side"], "RESPONDENT")
        grant.permissions.remove(allowed)
        self.assertEqual(self.staff.post(cursor_url, payload, format="json").status_code, 404)

    def test_confirmed_visit_and_no_mutation_restriction_preview(self):
        session = self.staff.session
        session["hyzmat_admin_v1"] = {"reauthenticated_at": timezone.now().timestamp()}
        session.save()
        case_id = self.create().data["complaint_id"]
        self.staff_command(case_id, "ASSIGN", 1)
        self.staff_command(case_id, "START_REVIEW", 2)
        now = timezone.now()
        visit = RemedialVisit.objects.create(
            order=self.order,
            complaint_id=case_id,
            executor=self.respondent,
            scope="Private terms and contact",
            starts_at=now + timedelta(hours=1),
            ends_at=now + timedelta(hours=2),
        )
        access = {"purpose": "SAFETY_REVIEW", "reason": "Разбор выполнения услуги"}
        visit_path = f"{ADMIN}/{case_id}/remedial-visits"
        self.assertEqual(self.staff.post(visit_path, access, format="json").data["results"], [])
        visit.accepted_at = now
        visit.status = VisitState.ACCEPTED
        visit.save(update_fields=["accepted_at", "status"])
        reached = self.staff.post(visit_path, access, format="json")
        self.assertEqual(reached.data["results"][0]["status"], VisitState.ACCEPTED)
        self.assertNotIn("scope", reached.data["results"][0])
        self.assertNotIn("executor_id", reached.data["results"][0])

        scope = RoleGrant.objects.get(user=self.operator).scope
        permission, _ = Permission.objects.get_or_create(code=Action.RESTRICTIONS_MANAGE)
        grant = RoleGrant.objects.create(user=self.operator, role=Role.MODERATOR, scope=scope)
        grant.permissions.add(permission)
        Order.objects.create(
            client=self.respondent,
            category=self.category,
            city=self.order.city,
            workflow=Workflow.HOME_SERVICE,
            assignment_mode=AssignmentMode.DIRECT,
            pricing_model=PricingModel.FIXED,
            status=OrderStatus.SEARCHING,
            search_round=1,
        )
        preview = self.staff.post(
            f"{ADMIN}/{case_id}/restriction-preview",
            {
                **access,
                "sanction": Sanction.NEW_ORDERS_PAUSE,
                "expires_at": (now + timedelta(days=7)).isoformat(),
            },
            format="json",
        )
        self.assertEqual(preview.status_code, 200, preview.data)
        self.assertEqual(
            preview.data["affected_workflows"],
            [{"workflow": Workflow.HOME_SERVICE, "active_orders": 1}],
        )
        self.assertIn("orders.create", preview.data["blocked_actions"])
        self.assertTrue(preview.data["required_evidence"])
        self.assertFalse(Restriction.objects.exists())
        self.assertEqual(Complaint.objects.get(pk=case_id).dispute.version, 3)

    def test_lifecycle_appeal_is_independent_and_account_restriction_keeps_case_access(self):
        key = uuid4()
        submitted = self.create(key=key)
        self.assertEqual(submitted.status_code, 201, submitted.data)
        case_id = submitted.data["complaint_id"]
        public_url, admin_url = f"{CASES}/{case_id}", f"{ADMIN}/{case_id}"
        self.assertEqual(submitted.headers["ETag"], '"1"')
        replay = self.create(key=key)
        self.assertEqual(replay.data, {**submitted.data, "replayed": True})
        self.assertEqual(self.create(key=key, description="Changed").status_code, 409)
        self.assertEqual(self.other.get(public_url).status_code, 404)
        self.assertEqual(api(self.outsider).get(public_url).status_code, 404)

        with self.settings(ADMIN_RECENT_MFA_SECONDS=0):
            response = self.staff_command(case_id, "ASSIGN", 1)
        self.assertEqual(response.data["error"]["code"], "ADMIN_REAUTH_REQUIRED")
        for actor in (self.operator, self.reviewer):
            client = self.staff if actor == self.operator else api(actor)
            session = client.session
            session["hyzmat_admin_v1"] = {"reauthenticated_at": timezone.now().timestamp()}
            session.save()
            if actor == self.reviewer:
                reviewer_api = client
        self.assertEqual(self.staff.get(admin_url, headers=DETAIL_HEADERS).status_code, 404)
        assigned = self.staff_command(case_id, "ASSIGN", 1)
        self.assertEqual(assigned.status_code, 200, assigned.data)
        self.assertEqual(assigned.headers["ETag"], '"2"')
        self.assertEqual(self.staff.get(admin_url, headers=DETAIL_HEADERS).status_code, 200)
        self.assertEqual(self.staff.get(admin_url).status_code, 400)

        response = self.staff_command(
            case_id,
            "REQUEST_STATEMENTS",
            2,
            participant_note="Please send statements",
            invite_respondent=True,
        )
        self.assertEqual(response.status_code, 200, response.data)
        other_view = self.other.get(public_url).data
        self.assertIsNone(other_view["description"])
        self.assertIsNone(other_view["desired_resolution"])
        self.assertNotIn("reporter_id", other_view)
        self.assertEqual(other_view["status"], CaseStatus.AWAITING_PARTIES)
        statement = post(
            self.other, f"{public_url}/statements", {"body": "Private response"}, version=3
        )
        self.assertEqual(statement.status_code, 200, statement.data)
        self.assertEqual(self.mobile.get(f"{public_url}/statements").data["results"], [])
        self.assertEqual(
            self.other.get(f"{public_url}/statements").data["results"][0]["body"],
            "Private response",
        )
        self.assertEqual(self.staff_command(case_id, "START_REVIEW", 3).status_code, 412)
        self.assertEqual(self.staff_command(case_id, "START_REVIEW", 4).status_code, 200)
        offer = self.staff_command(
            case_id,
            "PROPOSE_RESOLUTION",
            5,
            participant_note="A voluntary correction is proposed",
        )
        self.assertEqual(offer.status_code, 200, offer.data)
        reject = post(
            self.mobile, f"{public_url}/resolution-response", {"accept": False}, version=6
        )
        self.assertEqual(reject.status_code, 200, reject.data)
        decision = self.staff_command(
            case_id,
            "REJECT",
            7,
            participant_note="Decision with a public explanation",
        )
        self.assertEqual(decision.status_code, 200, decision.data)

        separate_case = self.create(client=self.other)
        self.assertEqual(separate_case.status_code, 201, separate_case.data)
        evidence = CaseEvidence.objects.create(
            complaint_id=separate_case.data["complaint_id"],
            owner=self.respondent,
            source="ORDER_MESSAGE",
            source_message_id=uuid4(),
            source_sender_id=self.reporter.pk,
            source_sent_at=timezone.now(),
            status="FINALIZED",
            scan_result="INTERNAL",
            content_type="text/plain",
            size_bytes=3,
            digest="0" * 64,
            content=b"abc",
            finalized_at=timezone.now(),
        )
        tokens = start_session(self.reporter, uuid4(), timezone.now())
        Restriction.objects.create(
            kind=RestrictionKind.SANCTION,
            sanction=Sanction.TEMPORARY_ACCOUNT_RESTRICTION,
            user=self.reporter,
            case_id=separate_case.data["complaint_id"],
            evidence=evidence,
            issued_by=self.operator,
            reason="Separate safety restriction",
            expires_at=timezone.now() + timedelta(days=1),
        )
        self.mobile = APIClient()
        self.mobile.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens.access_token}")
        self.assertEqual(self.mobile.get(public_url).status_code, 200)
        appeal = post(
            self.mobile, f"{public_url}/appeal", {"statement": "Private appeal"}, version=8
        )
        self.assertEqual(appeal.status_code, 201, appeal.data)
        self.assertEqual(self.other.get(f"{public_url}/appeal").status_code, 404)
        self.assertEqual(self.staff_command(case_id, "ASSIGN_APPEAL", 9).status_code, 403)
        appeal_review = self.staff_command(case_id, "ASSIGN_APPEAL", 9, client=reviewer_api)
        self.assertEqual(appeal_review.status_code, 200, appeal_review.data)
        resolved = self.staff_command(
            case_id,
            "RESOLVE",
            10,
            client=reviewer_api,
            participant_note="Independent decision",
        )
        self.assertEqual(resolved.status_code, 200, resolved.data)
        self.assertEqual(self.mobile.get(public_url).data["status"], CaseStatus.RESOLVED)
        self.assertEqual(
            self.mobile.get(f"{public_url}/appeal").data["status"], CaseAppealStatus.UPHELD
        )
        self.assertEqual(
            post(
                self.mobile, f"{public_url}/appeal", {"statement": "Again"}, version=11
            ).status_code,
            409,
        )
        self.assertEqual(CaseAction.objects.filter(dispute__complaint_id=case_id).count(), 11)
        self.assertEqual(AdminAction.objects.filter(event__target_id=case_id).count(), 7)
        self.assertEqual(AccessLog.objects.filter(event__target_id=case_id).count(), 1)
        publish_pending()
        events = OutboxEvent.objects.filter(topic="complaint.updated", entity_id=case_id)
        self.assertEqual(events.count(), 11)
        self.assertTrue(all(event_envelope(event)["payload"] == {} for event in events))
        self.assertEqual(
            list(events.order_by("entity_version").first().recipient_ids), [self.reporter.pk]
        )
        self.assertIn(self.respondent.pk, events.order_by("-entity_version").first().recipient_ids)

    def test_target_and_staff_metadata_are_scoped(self):
        self.assertEqual(self.create(client=api(self.outsider)).status_code, 404)
        self.assertEqual(
            self.create(target_type="ORDER", reason="JOB_PLACEMENT_FEE").status_code, 400
        )
        response = self.create(reason="SAFETY_THREAT")
        self.assertEqual(response.status_code, 201, response.data)
        complaint = Complaint.objects.get(pk=response.data["complaint_id"])
        self.assertEqual(complaint.priority, "SAFETY")
        self.assertLess(complaint.dispute.deadline_at - timezone.now(), timedelta(hours=1))
        queue = self.staff.get(f"{ADMIN}?priority=SAFETY").data["results"]
        self.assertEqual(len(queue), 1)
        self.assertNotIn("description", queue[0])
        self.assertNotIn("reporter_id", queue[0])
        self.assertEqual(api(self.wrong_region).get(ADMIN).data["results"], [])
        self.assertEqual(api(self.wrong_region).get(f"{ADMIN}/{complaint.pk}").status_code, 403)

    def test_safety_uses_separate_filing_rate(self):
        for _ in range(5):
            self.assertEqual(self.create().status_code, 201)
        self.assertEqual(self.create().status_code, 429)
        for _ in range(3):
            self.assertEqual(self.create(priority="SAFETY").status_code, 201)
        self.assertEqual(self.create(priority="SAFETY").status_code, 429)


class JobsComplaintTests(JobApplicationFixtures, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_fixtures()
        cls.application = JobApplication.objects.create(
            vacancy=cls.vacancy,
            vacancy_revision=cls.vacancy_revision,
            candidate=cls.candidate,
            resume_version=cls.revision,
        )

    def report(self, actor, target_type, target_id):
        return post(
            api(actor),
            CASES,
            {
                "target_type": target_type,
                "target_id": str(target_id),
                "reason": "JOB_PLACEMENT_FEE",
                "description": "Employer requested payment",
                "desired_resolution": "Investigate",
            },
        )

    def test_only_own_application_and_known_vacancy_can_be_reported_after_closure(self):
        self.vacancy.status = "CLOSED"
        self.vacancy.save(update_fields=["status"])
        denied = self.report(self.outsider, "JOB_APPLICATION", self.application.pk)
        self.assertEqual(denied.status_code, 404)
        self.assertEqual(self.report(self.outsider, "VACANCY", self.vacancy.pk).status_code, 404)
        for target, target_id in (
            ("JOB_APPLICATION", self.application.pk),
            ("VACANCY", self.vacancy.pk),
        ):
            report = self.report(self.candidate, target, target_id)
            self.assertEqual(report.status_code, 201, report.data)
            complaint = Complaint.objects.get(pk=report.data["complaint_id"])
            self.assertEqual(complaint.reported_user_id, self.owner.pk)
            self.assertIsNone(complaint.order_id)
            self.assertEqual(complaint.region_id, self.vacancy.region_id)
            self.assertNotIn("resume", complaint.dispute.context)
            self.assertEqual(api(self.owner).get(f"{CASES}/{complaint.pk}").status_code, 404)
