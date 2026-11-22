"""Prepare isolated synthetic Stage 9x cases on top of the A1–A6 admin fixtures."""

import json
import os
import runpy
import sys
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.gis.geos import Point
from django.db import transaction
from django.utils import timezone
from hyzmat.access_control.models import Action, Role, RoleGrant
from hyzmat.audit.services import record_event
from hyzmat.billing.models import (
    BillingPolicyVersion,
    MigrationGraceGrant,
    PlanVersion,
    PolicyState,
    SubscriptionPeriod,
    TransitionNotice,
    TrialGrant,
)
from hyzmat.cases.models import (
    CaseAction,
    CasePriority,
    CaseReason,
    CaseStatement,
    CaseStatus,
    CaseTarget,
    Complaint,
    DisputeCase,
)
from hyzmat.cases.services import add_statement
from hyzmat.catalog.models import AssignmentMode, Category, PricingModel, Workflow
from hyzmat.executors.models import (
    ExecutorProfile,
    ExecutorService,
    VerificationCase,
    VerificationKind,
    VerificationState,
)
from hyzmat.geo.models import City, Region
from hyzmat.home_services.models import AgreementKind, OrderAgreement
from hyzmat.notifications.models import EventTopic, OutboxEvent
from hyzmat.orders.models import (
    CompletionOutcome,
    Order,
    OrderAssignment,
    OrderEvent,
    OrderStatus,
    SearchRound,
)
from hyzmat.reputation import remedial
from hyzmat.taxi_tracking.models import TaxiPoint

USER = get_user_model()
MARKER = "Stage 9x synthetic test fixture"
ORDER_ACTIONS = (
    Action.ORDERS_ADMIN_READ,
    Action.ORDERS_ADMIN_ESCALATE,
    Action.ORDERS_ADMIN_CONTACTS_READ,
    Action.ORDERS_ADMIN_TRACKING_READ,
    Action.COMPLAINTS_REVIEW,
    Action.COMPLAINTS_STATEMENTS_READ,
    Action.COMPLAINTS_EVIDENCE_READ,
)


def actor(data, a1, a24, label, index, actions, *, region=None, category=None):
    user, entry = a24["staff"](
        index,
        actions,
        region=region,
        category=category,
        role=Role.SUPPORT,
        grant=a1["add_grant"],
    )
    data["actors"][label] = entry
    return user


def setup_people(data, a1, a24, visible, home):
    reader = actor(
        data,
        a1,
        a24,
        "stage9x_reader",
        50,
        (Action.USERS_REGISTRY_READ, Action.EXECUTORS_REGISTRY_READ),
        region=visible,
        category=home,
    )
    a1["add_grant"](reader, (Action.REVIEWS_MODERATE,))
    data["actors"]["stage9x_kyc"] = a1["add_actor"](
        51, region=visible, category=home, review=True
    )
    for label, index in (("stage9x_kyc_old", 56), ("stage9x_kyc_new", 57)):
        data["actors"][label] = a1["add_actor"](
            index, region=visible, category=home, review=True
        )
    pending = a24["participant"](53)
    city = City.objects.get(region=visible)
    pending_profile = ExecutorProfile.objects.create(
        user=pending,
        home_city=city,
        display_name="Учебный профиль без KYC",
    )
    unreviewed_service = ExecutorService.objects.create(
        profile=pending_profile,
        city=city,
        category=home,
        pricing_model=PricingModel.NEGOTIATED,
    )
    people = data["executors"]
    return {
        "no_kyc": {
            "id": str(pending_profile.pk),
            "name": pending_profile.display_name,
            "account_id": str(pending.pk),
            "service_id": str(unreviewed_service.pk),
        },
        "visible": people["visible"],
        "foreign": people["other_region"],
        "other_category": people["other_category"],
        "review": people["http_smoke"]["identity"],
    }


def _make_order(city, category, client, *, active=False):
    return Order.objects.create(
        city=city,
        category=category,
        client=client,
        workflow=category.workflow,
        status=OrderStatus.EN_ROUTE if active else OrderStatus.SEARCHING,
        search_round=1 if active else 0,
        pricing_model=PricingModel.FIXED,
        assignment_mode=AssignmentMode.DIRECT,
        custom_fields={"private_synthetic_note": "DO NOT PROJECT TEST MARKER"},
    )


def _complaint(order, operator, *, executor=None):
    issue = Complaint.objects.create(
        reporter=order.client,
        reported_user=executor,
        target_type=CaseTarget.ORDER,
        order=order,
        region_id=order.city.region_id,
        category_id=order.category_id,
        reason=CaseReason.GENERAL,
        priority=CasePriority.STANDARD,
        description="Учебное обращение по заказу · ýörite",
        desired_resolution="Проверить факты",
    )
    dispute = DisputeCase.objects.create(
        complaint=issue,
        status=CaseStatus.TRIAGE,
        assigned_to=operator,
        respondent_visible_at=timezone.now() if executor else None,
        deadline_at=timezone.now() + timedelta(days=1),
    )
    CaseAction.objects.create(
        dispute=dispute,
        actor=operator,
        kind="ASSIGN",
        status=dispute.status,
        version=dispute.version,
    )
    return issue


def _row(order, issue=None):
    return {
        "id": str(order.pk),
        "case_id": str(issue.pk) if issue else None,
        "number": order.public_number,
        "region_id": str(order.city.region_id),
        "category_id": str(order.category_id),
        "status_version": order.status_version,
        "workflow": order.workflow,
    }


def _remedial_fixture(data, a1, a24, city, category, client):
    reviewer = actor(
        data,
        a1,
        a24,
        "stage9x_safety_visits",
        58,
        (Action.COMPLAINTS_REVIEW, Action.COMPLAINTS_STATEMENTS_READ),
        region=city.region,
        category=category,
    )
    executor = a24["participant"](58)
    profile = ExecutorProfile.objects.create(
        user=executor, home_city=city, display_name="Учебный мастер визита"
    )
    profile.identity_approved_case = VerificationCase.objects.create(
        profile=profile,
        region=city.region,
        kind=VerificationKind.IDENTITY,
        state=VerificationState.APPROVED,
    )
    profile.save(update_fields=["identity_approved_case"])

    now = timezone.now()
    order = Order.objects.create(
        city=city,
        category=category,
        client=client,
        workflow=Workflow.HOME_SERVICE,
        status=OrderStatus.COMPLETED,
        status_version=5,
        search_round=1,
        pricing_model=PricingModel.NEGOTIATED,
        assignment_mode=AssignmentMode.DIRECT,
        completion_outcome=CompletionOutcome.CLIENT_REPORTED_PROBLEM,
    )
    search_round = SearchRound.objects.create(
        order=order,
        number=1,
        assignment_mode=AssignmentMode.DIRECT,
        agreement_version=1,
        started_at=now - timedelta(days=3),
        expires_at=now - timedelta(days=2),
        closed_at=now - timedelta(days=2),
    )
    OrderAssignment.objects.create(
        order=order,
        search_round=search_round,
        executor=executor,
        assigned_at=search_round.closed_at,
        released_at=now - timedelta(days=1),
    )
    issue = _complaint(order, reviewer, executor=executor)
    proposed = remedial.propose(
        actor=executor,
        order_id=order.pk,
        complaint_id=issue.pk,
        scope="Учебное исправление завершенного заказа",
        starts_at=now + timedelta(days=1),
        ends_at=now + timedelta(days=1, hours=2),
        order_version=order.status_version,
        key=uuid4(),
    )
    accepted = remedial.transition(
        actor=client,
        visit_id=proposed.object_id,
        action="ACCEPT",
        version=proposed.version,
        key=uuid4(),
    )
    return {**_row(order, issue), "remedial_id": str(accepted.object_id)}


def setup_orders(data, a1, a24, visible, foreign, home):
    operator = actor(
        data,
        a1,
        a24,
        "stage9x_orders",
        52,
        ORDER_ACTIONS,
        region=visible,
        category=home,
    )
    helper = a1["add_grant"]
    taxi_cat = Category.objects.create(
        group=home.group,
        code="stage9x-taxi",
        workflow=Workflow.TAXI,
        name_ru="Учебное такси",
        name_tk="Synag taksisi",
    )
    delivery_cat = Category.objects.create(
        group=home.group,
        code="stage9x-delivery",
        workflow=Workflow.DELIVERY,
        name_ru="Учебная доставка",
        name_tk="Synag eltip bermek",
    )
    for category in (taxi_cat, delivery_cat):
        data["actors"]["stage9x_orders"]["grant_ids"].append(
            helper(
                operator,
                ORDER_ACTIONS,
                region=visible,
                category=category,
                role=Role.SUPPORT,
            )
        )
    client, driver = (a24["participant"](index) for index in (51, 52))
    city = City.objects.get(region=visible)
    distant = City.objects.get(region=foreign)
    order = _make_order(city, home, client)
    issue = _complaint(order, operator)
    other = _make_order(distant, home, client)
    delivery = _make_order(city, delivery_cat, client)
    taxi = _make_order(city, taxi_cat, client, active=True)

    for current in (order, other, delivery, taxi):
        OrderEvent.objects.create(
            order=current,
            type="order.published",
            entity_id=current.pk,
            entity_version=1,
            order_version=1,
            actor=client,
            source="CLIENT",
            correlation_id=uuid4(),
            payload={"secret": "DO NOT PROJECT TEST MARKER"},
        )
        OutboxEvent.objects.create(
            topic=EventTopic.ORDER_PUBLISHED,
            entity_id=current.pk,
            order_id=current.pk,
            entity_version=current.status_version,
        )
    OrderAgreement.objects.create(
        order=order,
        version=1,
        kind=AgreementKind.DIAGNOSTIC_VISIT,
        amount_minor=550,
        currency="TMT",
        snapshot={"secret": "DO NOT PROJECT TEST MARKER"},
        snapshot_hash="a" * 64,
        proposed_by=client,
        scope=MARKER,
    )
    now = timezone.now()
    round_ = SearchRound.objects.create(
        order=taxi,
        number=1,
        assignment_mode=AssignmentMode.DIRECT,
        agreement_version=1,
        started_at=now - timedelta(hours=1),
        expires_at=now - timedelta(minutes=50),
    )
    assigned = OrderAssignment.objects.create(
        order=taxi,
        search_round=round_,
        executor=driver,
        is_executing=True,
        assigned_at=now - timedelta(minutes=55),
    )
    TaxiPoint.objects.create(
        driver=driver,
        assignment=assigned,
        client_point_id=uuid4(),
        position=Point(58.40, 38.30, srid=4326),
        accuracy_m=5,
        captured_at=now,
        received_at=now,
        expires_at=now + timedelta(hours=1),
    )
    taxi_issue = _complaint(taxi, operator)
    events = {
        "visible": str(
            record_event("orders.fixture", "Order", order.pk, actor=operator).pk
        ),
        "foreign": str(
            record_event("orders.fixture", "Order", other.pk, actor=operator).pk
        ),
    }
    return {
        "visible": _row(order, issue),
        "remedial": _remedial_fixture(data, a1, a24, city, home, client),
        "foreign": _row(other),
        "taxi": _row(taxi, taxi_issue),
        "delivery": _row(delivery),
        "audit_events": events,
    }


def setup_finance(data, a5):
    owner = USER.objects.get(pk=data["actors"]["catalog_owner"]["id"])
    owner_grant = RoleGrant.objects.get(user=owner, role=Role.SUPER_ADMIN)
    a5["add_permission"](
        owner_grant,
        Action.BILLING_HISTORY_READ,
        Action.ADMIN_OPERATIONS_READ,
        Action.ADMIN_AUDIT_READ,
    )
    for label in ("insurance_reader", "insurance_operator"):
        grant = RoleGrant.objects.get(pk=data["actors"][label]["grant_ids"][0])
        a5["add_permission"](grant, Action.INSURANCE_RECORDS_READ)

    user = USER.objects.get(pk=data["executors"]["visible"]["account_id"])
    now = timezone.now()
    draft = BillingPolicyVersion.objects.create(
        platform_subscription_sales_enabled=True,
        executor_paid_access_enforced=True,
        checkout_approval_reference="Synthetic draft checklist only",
    )
    historic = BillingPolicyVersion.objects.create(
        state=PolicyState.REVERTED,
        activated_at=now - timedelta(days=5),
        finished_at=now - timedelta(days=4),
    )
    trial = TrialGrant.objects.create(
        user=user,
        starts_at=now - timedelta(days=2),
        ends_at=now + timedelta(days=12),
    )
    grace = MigrationGraceGrant.objects.create(
        user=user,
        policy=historic,
        starts_at=now - timedelta(days=5),
        ends_at=now + timedelta(days=9),
    )
    paid = SubscriptionPeriod.objects.create(
        user=user,
        plan_version=PlanVersion.objects.get(pk=data["payments"]["plan_id"]),
        payment_reference=uuid4(),
        starts_at=now - timedelta(days=3),
        ends_at=now + timedelta(days=27),
        is_test=True,
    )
    notice = TransitionNotice.objects.create(user=user, policy=historic)
    return {
        "user_id": str(user.pk),
        "policy_id": str(draft.pk),
        "trial_id": str(trial.pk),
        "grace_id": str(grace.pk),
        "paid_id": str(paid.pk),
        "notice_id": str(notice.pk),
    }


def setup_operations(data, a1, a24, visible, home):
    actor(
        data,
        a1,
        a24,
        "stage9x_audit",
        54,
        (
            Action.ADMIN_AUDIT_READ,
            Action.ADMIN_AUDIT_EXPORT,
            Action.ADMIN_OPERATIONS_READ,
            Action.ORDERS_ADMIN_READ,
        ),
        region=visible,
        category=home,
    )
    actor(
        data,
        a1,
        a24,
        "stage9x_ops",
        55,
        (Action.ADMIN_OPERATIONS_READ, Action.ADMIN_AUDIT_READ),
    )


def setup_statement(data, a5):
    source = data["complaints"]["safety"]
    complaint = Complaint.objects.select_related("dispute", "reporter").get(
        pk=source["id"]
    )
    grant = RoleGrant.objects.get(pk=data["actors"]["support"]["grant_ids"][0])
    a5["add_permission"](grant, Action.COMPLAINTS_STATEMENTS_READ)
    add_statement(
        complaint.reporter,
        complaint.pk,
        key=uuid4(),
        expected=complaint.dispute.version,
        body="Учебное заявление участника · ýörite",
    )
    statement = CaseStatement.objects.get(action__dispute=complaint.dispute)
    source["statement_id"] = str(statement.pk)


def main():
    here = Path(__file__).parent
    a1 = runpy.run_path(str(here / "seed_backend.py"))
    a24 = runpy.run_path(str(here / "seed_a2_a4.py"))
    a5 = runpy.run_path(str(here / "seed_a5_a6.py"))
    db = settings.DATABASES["default"]
    if (
        settings.ENVIRONMENT != "test"
        or not db["NAME"].startswith(a1["TEST_DATABASE_PREFIXES"])
        or db["HOST"] not in {"localhost", "127.0.0.1", "::1"}
    ):
        raise RuntimeError("Stage 9x fixtures require a discarded local test database")
    destination = Path(os.environ["ADMIN_E2E_FIXTURE"]).resolve()
    if not destination.exists():
        a5["main"]()
    if destination.stat().st_mode & 0o077:
        raise RuntimeError("Private fixture must be readable only by the owner")
    data = json.loads(destination.read_text(encoding="utf-8"))
    if "stage9x" in data or "insurance" not in data:
        raise RuntimeError(
            "Use a fresh isolated database. Seed Stage 9 A1–A6 before adding Stage 9x"
        )
    visible = Region.objects.get(pk=data["regions"]["visible"], code="a1-visible")
    foreign = Region.objects.get(pk=data["regions"]["other"], code="a1-foreign")
    home = Category.objects.get(pk=data["categories"]["visible"], code="a1-repair")
    with transaction.atomic():
        data["stage9x"] = {
            "people": setup_people(data, a1, a24, visible, home),
            "orders": setup_orders(data, a1, a24, visible, foreign, home),
            "billing": setup_finance(data, a5),
        }
        setup_operations(data, a1, a24, visible, home)
        setup_statement(data, a5)
        runpy.run_path(str(here / "seed_stage9x_appointments.py"))["seed_appointments"](
            data, a1, a24
        )
    temp = destination.with_name(f".{destination.name}.{uuid4()}")
    with os.fdopen(
        os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
    ) as output:
        json.dump(data, output, ensure_ascii=False, indent=2)
    os.replace(temp, destination)
    print("Synthetic Stage 9x admin fixture prepared", file=sys.stderr)


if __name__ == "__main__":
    main()
