"""Extend the disposable synthetic A1–A4 test database with A5–A6 fixtures."""

import json
import os
import runpy
import sys
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from hyzmat.access_control.models import Action, Permission, Role, RoleGrant
from hyzmat.billing.models import Plan, PlanCode, PlanVersion, PlanVersionStatus
from hyzmat.catalog.models import Category
from hyzmat.geo.models import Region
from hyzmat.partner_rewards.models import (
    CategoryAllocationWeight,
    RevenueAllocationRuleVersion,
)
from hyzmat.payments.models import (
    PaymentEventKind,
    PaymentEventOutcome,
    PaymentIntent,
    PaymentIntentStatus,
    PaymentRefund,
    PaymentTransaction,
    PaymentWebhookEvent,
)

SOURCE = "Isolated synthetic A5–A6 fixture"


def add_permission(grant, *actions):
    rows = [Permission.objects.get_or_create(code=code)[0] for code in actions]
    grant.permissions.add(*rows)


def staff_fixtures(data, a24, a1):
    owner_info = data["actors"]["catalog_owner"]
    owner_grant = RoleGrant.objects.get(
        pk=owner_info["grant_ids"][0], role=Role.SUPER_ADMIN
    )
    add_permission(
        owner_grant,
        Action.BILLING_CONFIGURE,
        Action.BILLING_GRANTS_MANAGE,
        Action.FREE_MODE_ACTIVATE,
        Action.PAYMENTS_READ,
        Action.PAYMENTS_RECONCILE,
        Action.INSURANCE_CONFIGURE,
        Action.FINANCE_REPORTS_READ,
        Action.REWARDS_RULES_MANAGE,
        Action.REWARDS_ACCRUALS_MANAGE,
        Action.REWARDS_ACCRUALS_READ,
        Action.REWARDS_SETTLEMENTS_MANAGE,
    )
    category = Category.objects.get(pk=data["categories"]["visible"])
    outside = Category.objects.get(pk=data["categories"]["other"])
    region = Region.objects.get(pk=data["regions"]["visible"])
    definitions = (
        (
            "finance_viewer",
            Role.FINANCE_VIEWER,
            None,
            (Action.PAYMENTS_READ, Action.FINANCE_REPORTS_READ),
        ),
        (
            "finance_scoped",
            Role.CATEGORY_MANAGER,
            category,
            (Action.REWARDS_ACCRUALS_READ,),
        ),
        (
            "finance_outside",
            Role.CATEGORY_MANAGER,
            outside,
            (Action.REWARDS_ACCRUALS_READ,),
        ),
        ("system_operator", Role.SUPPORT, None, (Action.REVIEWS_MODERATE,)),
    )
    actors = {"catalog_owner": owner_grant.user}
    for index, (label, role, scoped_category, actions) in enumerate(
        definitions, start=30
    ):
        actor, entry = a24["staff"](
            index,
            actions,
            role=role,
            category=scoped_category,
            grant=a1["add_grant"],
        )
        actors[label] = actor
        data["actors"][label] = entry
        if scoped_category:
            RoleGrant.objects.filter(pk=entry["grant_ids"][0]).update(
                starts_at=timezone.now() - timedelta(days=10)
            )
    paired_report = a1["add_grant"](
        actors["finance_scoped"],
        (Action.FINANCE_REPORTS_READ,),
        region=region,
        category=category,
        role=Role.FINANCE_VIEWER,
    )
    data["actors"]["finance_scoped"]["grant_ids"].append(paired_report)
    case_scope = a1["add_grant"](
        actors["system_operator"],
        (Action.COMPLAINTS_REVIEW,),
        region=region,
        category=category,
        role=Role.SUPPORT,
    )
    data["actors"]["system_operator"]["grant_ids"].append(case_scope)
    return actors, category, outside


def payment_fixtures(actor, owner, reference):
    now = timezone.now()
    captured_at = now - timedelta(hours=2)
    refunded_at = now - timedelta(hours=1)
    plan, _ = Plan.objects.get_or_create(code=PlanCode.EXECUTOR_STANDARD)
    version = PlanVersion.objects.create(
        plan=plan,
        price_minor=10_000,
        duration_days=30,
        status=PlanVersionStatus.APPROVED,
        effective_at=now - timedelta(days=3),
        approved_at=now - timedelta(days=4),
        approved_by=owner,
        created_at=now - timedelta(days=5),
        version=2,
    )
    intent = PaymentIntent.objects.create(
        user=actor,
        plan_version=version,
        key=uuid4(),
        provider="TEST",
        payee=reference,
        amount_minor=version.price_minor,
        is_test=True,
        status=PaymentIntentStatus.PARTIALLY_REFUNDED,
        created_at=captured_at - timedelta(minutes=2),
        expires_at=captured_at + timedelta(minutes=15),
    )
    external_id = f"synthetic-payment-{uuid4()}"

    def event(kind, outcome, occurred_at, **fields):
        return PaymentWebhookEvent.objects.create(
            intent=intent,
            provider=intent.provider,
            external_event_id=f"synthetic-event-{uuid4()}",
            external_transaction_id=external_id,
            kind=kind,
            currency="TMT",
            payee=intent.payee,
            fingerprint=uuid4().hex * 2,
            occurred_at=occurred_at,
            outcome=outcome,
            **fields,
        )

    capture = event(
        PaymentEventKind.CAPTURED,
        PaymentEventOutcome.APPLIED,
        captured_at,
        amount_minor=intent.amount_minor,
        fee_minor=500,
        insurance_transit_minor=1_000,
    )
    receipt = PaymentTransaction.objects.create(
        intent=intent,
        event=capture,
        provider=intent.provider,
        external_transaction_id=external_id,
        amount_minor=capture.amount_minor,
        fee_minor=capture.fee_minor,
        insurance_transit_minor=capture.insurance_transit_minor,
        currency=capture.currency,
        confirmed_at=captured_at,
        is_test=True,
    )
    synthetic_refund = event(
        PaymentEventKind.REFUNDED,
        PaymentEventOutcome.APPLIED,
        refunded_at,
        amount_minor=4_000,
        external_refund_id=f"synthetic-refund-{uuid4()}",
    )
    refund = PaymentRefund.objects.create(
        payment=receipt,
        event=synthetic_refund,
        provider=intent.provider,
        external_refund_id=synthetic_refund.external_refund_id,
        amount_minor=synthetic_refund.amount_minor,
        currency=synthetic_refund.currency,
        confirmed_at=refunded_at,
        is_test=True,
    )
    audit_sample = event(
        PaymentEventKind.CAPTURED,
        PaymentEventOutcome.REVIEW_REQUIRED,
        now - timedelta(minutes=10),
        amount_minor=1,
        result_code="CAPTURE_MISMATCH",
    )
    return {
        "payment_id": str(receipt.pk),
        "receipt_id": str(receipt.pk),
        "intent_id": str(intent.pk),
        "refund_id": str(refund.pk),
        "capture_event_id": str(capture.pk),
        "refund_event_id": str(synthetic_refund.pk),
        "reconciliation_event_id": str(audit_sample.pk),
        "plan_id": str(version.pk),
        "confirmed_at": captured_at.isoformat(),
    }


def reward_fixtures(owner, category, outside):
    now = timezone.now()
    rule = RevenueAllocationRuleVersion.objects.create(
        effective_at=now - timedelta(days=1),
        terms_reference=SOURCE,
        created_by=owner,
        created_at=now - timedelta(days=4),
    )
    CategoryAllocationWeight.objects.bulk_create(
        (
            CategoryAllocationWeight(
                rule=rule,
                category=category,
                revenue_weight_bps=6_000,
                reward_rate_bps=1_250,
            ),
            CategoryAllocationWeight(
                rule=rule, category=outside, revenue_weight_bps=2_000, reward_rate_bps=0
            ),
        )
    )
    rule.approved_at = now - timedelta(days=2)
    rule.approved_by = owner
    rule.save(update_fields=("approved_at", "approved_by"))
    return {
        "rule_id": str(rule.pk),
        "period_from": (now - timedelta(days=1)).isoformat(),
        "period_to": (now + timedelta(days=1)).isoformat(),
        "category_id": str(category.pk),
    }


def main():
    here = Path(__file__).parent
    a1 = runpy.run_path(str(here / "seed_backend.py"))
    a24 = runpy.run_path(str(here / "seed_a2_a4.py"))
    database = settings.DATABASES["default"]
    if (
        settings.ENVIRONMENT != "test"
        or not database["NAME"].startswith(a1["TEST_DATABASE_PREFIXES"])
        or database["HOST"] not in {"127.0.0.1", "localhost", "::1"}
        or settings.HYZMAT_PAYMENT_BACKEND != "disabled"
    ):
        raise RuntimeError(
            "A5–A6 fixtures require a disposable local test database and disabled payment provider"
        )
    destination = Path(os.environ["ADMIN_E2E_FIXTURE"]).resolve()
    if not destination.exists():
        a24["main"]()
    if destination.stat().st_mode & 0o077:
        raise RuntimeError("Private fixture must be readable only by its owner")
    data = json.loads(destination.read_text(encoding="utf-8"))
    if any(key in data for key in ("finance", "payments", "insurance", "billing")):
        raise RuntimeError(
            "A5–A6 fixture already exists; use a fresh disposable database"
        )
    if "catalog" not in data or "complaints" not in data:
        raise RuntimeError(
            "Seed the A1–A4 fixture first, or supply a path that does not exist"
        )
    with transaction.atomic():
        actors, category, outside = staff_fixtures(data, a24, a1)
        owner = actors["catalog_owner"]
        recipient = get_user_model().objects.get(pk=data["catalog"]["grant_user_id"])
        data["payments"] = payment_fixtures(recipient, owner, "synthetic-local-payee")
        data["finance"] = {
            **data["payments"],
            **reward_fixtures(owner, category, outside),
            "category_manager_grant_id": data["actors"]["finance_scoped"]["grant_ids"][
                0
            ],
        }
        data["billing"] = {
            "grant_user_id": str(recipient.pk),
            "plan_id": data["payments"]["plan_id"],
        }
        insurance = runpy.run_path(str(here / "seed_a5_insurance.py"))
        insurance["seed_insurance"](data, actors)
    temporary = destination.with_name(f".{destination.name}.{uuid4()}")
    with os.fdopen(
        os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
    ) as output:
        json.dump(data, output, ensure_ascii=False, indent=2)
    os.replace(temporary, destination)
    print("Synthetic A5–A6 fixture created", file=sys.stderr)


if __name__ == "__main__":
    main()
