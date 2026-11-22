import time
from datetime import timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.contrib.gis.geos import Point
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from hyzmat.access_control.authentication import ADMIN_SESSION
from hyzmat.access_control.credentials import totp_for_nonce
from hyzmat.access_control.models import Action, AdminCredential, Permission, Role, RoleGrant, Scope
from hyzmat.audit.models import AccessLog, AuditEvent
from hyzmat.cases.models import (
    CasePriority,
    CaseReason,
    CaseStatus,
    CaseTarget,
    Complaint,
    DisputeCase,
)
from hyzmat.catalog.models import AssignmentMode, Category, CategoryGroup, PricingModel, Workflow
from hyzmat.geo.models import City, Region, RegionKind
from hyzmat.home_services.models import AgreementKind, OrderAgreement
from hyzmat.orders.models import Order, OrderAssignment, OrderEvent, OrderStatus, SearchRound
from hyzmat.taxi_tracking.models import TaxiPoint

ADMIN = "/api/v1/admin/"
ORDER_LIST = ADMIN + "orders"


def grant(user, actions, *, region=None, category=None):
    scope, _ = Scope.objects.get_or_create(region_id=region, category_id=category)
    role_grant = RoleGrant.objects.create(
        user=user, role=Role.SUPPORT, scope=scope, reason="synthetic test scope"
    )
    role_grant.permissions.add(
        *(Permission.objects.get_or_create(code=action)[0] for action in actions)
    )
    return role_grant


def operator_client(user):
    password = "synthetic password for API test"
    credential = AdminCredential.objects.create(user=user, password_hash=make_password(password))
    client = Client(enforce_csrf_checks=True)
    csrf = client.get(ADMIN + "auth/csrf", secure=True).json()["csrf_token"]
    response = client.post(
        ADMIN + "auth/login",
        {
            "phone": user.phone,
            "password": password,
            "totp": totp_for_nonce(credential.mfa_nonce).now(),
        },
        content_type="application/json",
        secure=True,
        headers={"Origin": "https://testserver", "X-CSRFToken": csrf},
    )
    assert response.status_code == 200, response.content
    return client, response.json()["csrf_token"]


def post_admin(client, path, csrf, body, *, version=None, key=None):
    headers = {"Origin": "https://testserver", "X-CSRFToken": csrf}
    if version is not None:
        headers["If-Match"] = f'"{version}"'
        headers["Idempotency-Key"] = str(key or uuid4())
    return client.post(path, body, content_type="application/json", secure=True, headers=headers)


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class AdminOrderApiTests(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.actor = users.create_user("+99365000311")
        self.customer = users.create_user("+99365000312")
        self.region_a, self.city_a = self.territory("a")
        self.region_b, self.city_b = self.territory("b")
        group = CategoryGroup.objects.create(code="g", name_ru="Группа", name_tk="Topar")
        self.home = Category.objects.create(
            group=group, code="home", workflow=Workflow.HOME_SERVICE, name_ru="Дом", name_tk="Öý"
        )
        self.taxi = Category.objects.create(
            group=group, code="taxi", workflow=Workflow.TAXI, name_ru="Такси", name_tk="Taksi"
        )
        self.active = self.make_order(self.city_a, self.home)
        self.other = self.make_order(self.city_b, self.taxi)
        self.hidden = self.make_order(self.city_b, self.home)
        actions = (
            Action.ORDERS_ADMIN_READ,
            Action.ORDERS_ADMIN_ESCALATE,
            Action.ORDERS_ADMIN_CONTACTS_READ,
            Action.ORDERS_ADMIN_TRACKING_READ,
            Action.COMPLAINTS_REVIEW,
        )
        self.grant_a = grant(self.actor, actions, region=self.region_a.pk, category=self.home.pk)
        self.grant_b = grant(self.actor, actions, region=self.region_b.pk, category=self.taxi.pk)
        self.api, self.csrf = operator_client(self.actor)

    def territory(self, suffix):
        region = Region.objects.create(code=f"r-{suffix}", kind=RegionKind.VELAYAT)
        return region, City.objects.create(region=region, code=f"c-{suffix}")

    def make_order(self, city, category):
        return Order.objects.create(
            client=self.customer,
            category=category,
            city=city,
            workflow=category.workflow,
            status=OrderStatus.SEARCHING,
            assignment_mode=AssignmentMode.DIRECT,
            pricing_model=PricingModel.FIXED,
            custom_fields={"secret": "never return"},
        )

    def create_case(self, order, *, assigned=None):
        case = Complaint.objects.create(
            reporter=self.customer,
            target_type=CaseTarget.ORDER,
            order=order,
            region_id=order.city.region_id,
            category_id=order.category_id,
            priority=CasePriority.STANDARD,
            reason=CaseReason.GENERAL,
            description="private complaint",
            desired_resolution="private request",
        )
        DisputeCase.objects.create(
            complaint=case,
            status=CaseStatus.TRIAGE if assigned else CaseStatus.SUBMITTED,
            assigned_to=assigned,
            deadline_at=timezone.now() + timedelta(days=1),
        )
        return case

    def test_exact_scope_keyset_and_scope_revision_on_large_page(self):
        Order.objects.bulk_create(
            [
                Order(
                    client=self.customer,
                    category=self.home,
                    city=self.city_a,
                    workflow=Workflow.HOME_SERVICE,
                    status=OrderStatus.SEARCHING,
                    assignment_mode=AssignmentMode.DIRECT,
                    pricing_model=PricingModel.FIXED,
                )
                for _ in range(60)
            ]
        )
        params = {"region_id": self.region_a.pk, "limit": 17}
        trace = set()
        pages = 0
        cursor = None
        while True:
            current = self.api.get(
                ORDER_LIST, {**params, **({"cursor": cursor} if cursor else {})}, secure=True
            )
            self.assertEqual(current.status_code, 200, current.content)
            payload = current.json()
            page_ids = {entry["id"] for entry in payload["results"]}
            self.assertEqual(len(page_ids & trace), 0)
            trace |= page_ids
            pages += 1
            cursor = payload["next_cursor"]
            if cursor is None:
                break
        self.assertEqual(pages, 4)
        self.assertEqual(len(trace), 61)
        self.assertIn(str(self.active.pk), trace)
        self.assertNotIn(str(self.hidden.pk), trace)
        self.assertEqual(
            self.api.get(
                ORDER_LIST,
                {"region_id": self.region_b.pk, "category_id": self.home.pk},
                secure=True,
            ).json()["results"],
            [],
        )
        self.assertEqual(
            self.api.get(f"{ORDER_LIST}/{self.hidden.pk}", secure=True).status_code, 404
        )
        first = self.api.get(ORDER_LIST, params, secure=True).json()["next_cursor"]
        self.grant_b.revoked_at = timezone.now()
        self.grant_b.save(update_fields=["revoked_at"])
        self.assertEqual(
            self.api.get(ORDER_LIST, {**params, "cursor": first}, secure=True).status_code, 400
        )

    def test_detail_whitelist_and_immutable_terms(self):
        OrderAgreement.objects.create(
            order=self.active,
            version=1,
            kind=AgreementKind.DIAGNOSTIC_VISIT,
            amount_minor=550,
            currency="TMT",
            snapshot={"otp": "do not project"},
            snapshot_hash="a" * 64,
            proposed_by=self.customer,
        )
        OrderEvent.objects.create(
            order=self.active,
            type="order.created",
            entity_id=self.active.pk,
            entity_version=1,
            order_version=1,
            source="ACTOR",
            actor=self.customer,
            correlation_id=uuid4(),
            payload={"phone": self.customer.phone, "gps": [45, 50]},
            private_note="do not display in timeline",
        )
        path = f"{ORDER_LIST}/{self.active.pk}"
        detail = self.api.get(path, secure=True)
        self.assertEqual(detail.status_code, 200, detail.content)
        self.assertEqual(detail["ETag"], '"1"')
        self.assertIsNone(detail.json()["road_eta_seconds"])
        self.assertEqual(detail.json()["latest_terms"][0]["amount_minor"], 550)
        self.assertEqual(detail.json()["latest_terms"][0]["diagnostic_fee_minor"], 550)
        self.assertIsNone(detail.json()["latest_terms"][0]["work_amount_minor"])
        self.assertEqual(detail.json()["latest_terms"][0]["kind"], AgreementKind.DIAGNOSTIC_VISIT)
        for secret in (
            self.customer.phone,
            "do not project",
            "do not display",
            "never return",
            '"gps"',
        ):
            self.assertNotIn(secret, detail.content.decode())
        self.assertEqual(
            self.api.get(path + "/events", secure=True).json()["results"][0]["type"],
            "order.created",
        )
        self.assertEqual(
            self.api.get(path + "/terms", secure=True).json()["results"][0]["currency"], "TMT"
        )

    def test_escalation_precondition_idempotency_and_same_state(self):
        case = self.create_case(self.active)
        path = f"{ORDER_LIST}/{self.active.pk}/escalate"
        key = uuid4()
        payload = {"case_id": str(case.pk), "reason": "Проверка ситуации"}
        stale = post_admin(self.api, path, self.csrf, payload, version=3, key=key)
        self.assertEqual(stale.status_code, 412, stale.content)
        first = post_admin(self.api, path, self.csrf, payload, version=1, key=key)
        self.assertEqual(first.status_code, 200, first.content)
        replay = post_admin(self.api, path, self.csrf, payload, version=1, key=key)
        self.assertEqual(replay.status_code, 200, replay.content)
        self.assertTrue(replay.json()["replayed"])
        duplicate = post_admin(self.api, path, self.csrf, payload, version=2)
        self.assertEqual(duplicate.status_code, 409, duplicate.content)
        self.active.refresh_from_db()
        self.assertEqual(self.active.status, OrderStatus.SEARCHING)
        self.assertEqual(self.active.status_version, 2)
        self.assertIsNone(self.active.active_agreement_version)
        self.assertEqual(
            AuditEvent.objects.filter(
                action=Action.ORDERS_ADMIN_ESCALATE, target_id=case.pk
            ).count(),
            1,
        )

    def test_private_contacts_require_assigned_case_recent_mfa_and_grant(self):
        path = f"{ORDER_LIST}/{self.active.pk}/contacts"
        conflicted = self.create_case(self.active, assigned=self.actor)
        conflicted.reporter = self.actor
        conflicted.save(update_fields=["reporter"])
        body = {
            "case_id": str(conflicted.pk),
            "purpose": "CASE_REVIEW",
            "reason": "Причина доступа",
        }
        private = post_admin(self.api, path, self.csrf, body)
        self.assertEqual(private.status_code, 404, private.content)
        body["case_id"] = str(self.create_case(self.active).pk)
        response = post_admin(self.api, path, self.csrf, body)
        self.assertEqual(response.status_code, 404, response.content)
        case = self.create_case(self.active, assigned=self.actor)
        body["case_id"] = str(case.pk)
        response = post_admin(self.api, path, self.csrf, body)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(
            response.json()["contacts"], [{"role": "CLIENT", "phone": self.customer.phone}]
        )
        self.assertTrue(
            AccessLog.objects.filter(
                case_id=case.pk, purpose=body["purpose"], reason=body["reason"]
            ).exists()
        )
        session = self.api.session
        state = session[ADMIN_SESSION]
        state["reauthenticated_at"] = time.time() - 1_000
        session[ADMIN_SESSION] = state
        session.save()
        response = post_admin(self.api, path, self.csrf, body)
        self.assertEqual(response.status_code, 403, response.content)
        self.assertEqual(response.json()["error"]["code"], "ADMIN_REAUTH_REQUIRED")
        self.grant_a.permissions.remove(
            Permission.objects.get(code=Action.ORDERS_ADMIN_CONTACTS_READ)
        )
        response = post_admin(self.api, path, self.csrf, body)
        self.assertEqual(response.status_code, 404, response.content)
        self.assertEqual(AccessLog.objects.filter(case_id=case.pk).count(), 1)

    def test_tracking_only_latest_unexpired_live_point(self):
        driver = get_user_model().objects.create_user("+99365000313")
        self.other.status = OrderStatus.EN_ROUTE
        self.other.search_round = 1
        self.other.save(update_fields=["status", "search_round"])
        now = timezone.now()
        search = SearchRound.objects.create(
            order=self.other,
            number=1,
            assignment_mode=AssignmentMode.DIRECT,
            agreement_version=1,
            started_at=now - timedelta(hours=1),
            expires_at=now - timedelta(minutes=50),
        )
        assignment = OrderAssignment.objects.create(
            order=self.other,
            search_round=search,
            executor=driver,
            is_executing=True,
            assigned_at=now - timedelta(minutes=55),
        )
        for seconds, expires, latitude in ((-30, 90, 38.20), (-5, 120, 38.30), (-60, -1, 38.40)):
            captured = now + timedelta(seconds=seconds)
            TaxiPoint.objects.create(
                driver=driver,
                assignment=assignment,
                client_point_id=uuid4(),
                position=Point(58.40, latitude, srid=4326),
                accuracy_m=5,
                captured_at=captured,
                received_at=captured,
                expires_at=now + timedelta(seconds=expires),
            )
        case = self.create_case(self.other, assigned=self.actor)
        path = f"{ORDER_LIST}/{self.other.pk}"
        self.assertNotIn("38.30", self.api.get(path, secure=True).content.decode())
        response = post_admin(
            self.api,
            path + "/tracking",
            self.csrf,
            {
                "case_id": str(case.pk),
                "purpose": "SAFETY_REVIEW",
                "reason": "Проверка движения по открытому делу",
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertAlmostEqual(response.json()["position"]["latitude"], 38.30)
        self.assertTrue(response.json()["position"]["fresh"])
        assignment.is_executing = False
        assignment.released_at = timezone.now()
        assignment.save(update_fields=["is_executing", "released_at"])
        result = post_admin(
            self.api,
            path + "/tracking",
            self.csrf,
            {
                "case_id": str(case.pk),
                "purpose": "SAFETY_REVIEW",
                "reason": "Проверка прекращения передачи",
            },
        )
        self.assertIsNone(result.json()["position"])
        self.assertEqual(AccessLog.objects.filter(case_id=case.pk).count(), 2)
