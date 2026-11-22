"""Run A5–A6 operations against an isolated Stage 9 HTTPS backend."""

import argparse
import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from smoke_a2_a4 import ADMIN, REASON, Http, ids

BILLING = f"{ADMIN}/billing"
REWARDS = f"{ADMIN}/finance/rewards"
INSURANCE = f"{ADMIN}/insurance"


def flags_disabled(http):
    config, _ = http.get("/api/v1/app-config", filters={"client_type": "admin"})
    effective = config["feature_flags"]
    for name in (
        "platform_subscription_sales_enabled",
        "executor_paid_access_enforced",
        "client_pro_catalog_enabled",
        "executor_pro_catalog_enabled",
        "insurance_new_enrollment_enabled",
        "job_paid_postings_enforced",
        "job_paid_promotions_enabled",
    ):
        assert effective[name] is False
    return config


def timestamp(**offset):
    return (datetime.now(tz=UTC) + timedelta(**offset)).isoformat()


def test_billing(auth, data):
    owner, without = auth("catalog_owner"), auth("system_operator")
    config_route = BILLING + "/configuration"
    without.get(config_route, status=403)
    configuration, before = owner.get(config_route)
    assert configuration["trial_days"] > 0 and configuration["grace_days"] > 0
    flags_disabled(owner)
    public_plans, _ = owner.get("/api/v1/plans")
    assert {item["code"] for item in public_plans["results"]} == {
        "CLIENT_FREE",
        "EXECUTOR_STANDARD",
    }
    assert all(not item["purchase_available"] for item in public_plans["results"])
    job_policy = BILLING + "/job-board-policy"
    jobs, _ = owner.get(job_policy)
    assert (
        not jobs["job_paid_postings_enforced"]
        and not jobs["job_paid_promotions_enabled"]
    )
    owner.send("PATCH", job_policy, {"job_paid_postings_enforced": True}, status=405)

    patch = {
        "trial_days": 15 if configuration["trial_days"] != 15 else 16,
        "grace_days": configuration["grace_days"],
        "reason": REASON,
    }
    headers = {"If-Match": before["ETag"], "Idempotency-Key": str(uuid4())}
    config_receipt, _ = owner.send("PATCH", config_route, patch, headers=headers)
    replay, _ = owner.send("PATCH", config_route, patch, headers=headers)
    assert replay["replayed"] and replay["version"] == config_receipt["version"]
    stale, _ = owner.send(
        "PATCH",
        config_route,
        patch,
        headers={**headers, "Idempotency-Key": str(uuid4())},
        status=412,
    )
    assert stale["error"]["code"] == "STALE_VERSION"
    assert owner.get(config_route)[0]["trial_days"] == patch["trial_days"]

    plans = BILLING + "/plans"
    assert data["billing"]["plan_id"] in ids(owner.get(plans)[0])
    plan, draft_headers = owner.command(
        plans,
        {
            "plan_code": "CLIENT_PRO",
            "price_minor": 1_750,
            "duration_days": 30,
            "reason": REASON,
        },
        status=201,
    )
    plan_path = f"{plans}/{plan['object_id']}"
    assert owner.get(plan_path)[0]["status"] == "DRAFT"
    owner.command(plan_path + "/approve", {"reason": REASON}, draft_headers["ETag"])
    assert owner.get(plan_path)[0]["status"] == "APPROVED"
    flags_disabled(owner)

    policies = BILLING + "/policies"
    free, tag = owner.command(policies, {"reason": REASON}, status=201)
    free_path = f"{policies}/{free['object_id']}"
    assert owner.get(free_path)[0]["preview_affected"] is None
    _, tag = owner.command(free_path + "/preview", {"reason": REASON}, tag["ETag"])
    preview, _ = owner.get(free_path)
    assert preview["state"] == "PREVIEWED" and preview["preview_affected"] == 0
    scheduled_time = timestamp(days=1)
    owner.command(
        free_path + "/schedule",
        {"reason": REASON, "scheduled_for": scheduled_time},
        tag["ETag"],
    )
    assert owner.get(free_path)[0]["state"] == "SCHEDULED"
    assert free["object_id"] in ids(owner.get(policies)[0])

    grants = BILLING + "/manual-grants"
    grant_body = {
        "user_id": data["billing"]["grant_user_id"],
        "plan_code": "EXECUTOR_STANDARD",
        "duration_days": 2,
        "reason": REASON,
    }
    issue_key = str(uuid4())
    issued, tag = owner.command(grants, grant_body, key=issue_key, status=201)
    assert owner.command(grants, grant_body, key=issue_key)[0]["replayed"]
    conflict, _ = owner.command(
        grants, {**grant_body, "duration_days": 3}, key=issue_key, status=409
    )
    assert conflict["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    grant_path = f"{grants}/{issued['object_id']}"
    assert owner.get(grant_path)[0]["revoked_at"] is None
    assert issued["object_id"] in ids(owner.get(grants)[0])
    without.get(grant_path, status=403)

    _, current = owner.get(config_route)
    key = str(uuid4())
    owner.command(BILLING + "/free-mode", {"reason": REASON}, current["ETag"], key=key)
    assert owner.command(
        BILLING + "/free-mode", {"reason": REASON}, current["ETag"], key=key
    )[0]["replayed"]
    assert owner.get(free_path)[0]["state"] == "CANCELLED"
    free_config, _ = owner.get(config_route)
    assert free_config["sales_paused"] and free_config["active_policy_id"] is None
    assert owner.get(grant_path)[0]["revoked_at"] is None
    owner.command(grant_path + "/revoke", {"reason": REASON}, tag["ETag"])
    assert owner.get(grant_path)[0]["revoked_at"]

    # A paid draft is inspected only on this disposable server. Stage 9 cannot activate it.
    document = {
        "platform_subscription_sales_enabled": True,
        "executor_paid_access_enforced": True,
        "checkout_approval_reference": "Synthetic integration gate test",
        "reason": REASON,
    }
    draft, tag = owner.command(policies, document, status=201)
    draft_path = f"{policies}/{draft['object_id']}"
    _, tag = owner.command(draft_path + "/preview", {"reason": REASON}, tag["ETag"])
    missing, _ = owner.command(
        draft_path + "/schedule",
        {"reason": REASON, "scheduled_for": scheduled_time},
        tag["ETag"],
        status=503,
    )
    assert missing["error"]["code"] == "PROVIDER_UNAVAILABLE"
    assert owner.get(draft_path)[0]["state"] == "PREVIEWED"
    flags_disabled(owner)
    print(
        "PASS A5 billing settings, config replay and stale If-Match, plan version approval, safe preview/schedule/cancellation, manual grant, provider gate and free launch"
    )


def test_payment_ledger(auth, data):
    owner = auth("catalog_owner")
    viewer = auth("finance_viewer")
    denied = auth("finance_scoped")
    fixture = data["payments"]
    ledger = ADMIN + "/payment-transactions"
    reconc = ADMIN + "/payment-reconciliation"
    assert viewer.get(ledger)[0]["results"] == []
    path = f"{ledger}/{fixture['payment_id']}"
    viewer.get(path, status=404)
    synthetic = {"synthetic": "true"}
    assert fixture["payment_id"] in ids(viewer.get(ledger, filters=synthetic)[0])
    row, _ = viewer.get(path, filters=synthetic)
    assert (
        row["amount_minor"] == 10_000
        and row["refunded_minor"] == 4_000
        and row["currency"] == "TMT"
    )
    assert row["is_test"] is True
    denied.get(path, filters=synthetic, status=403)
    viewer.get(reconc, filters=synthetic, status=403)
    groups, _ = owner.get(reconc, filters=synthetic)
    assert {
        fixture["capture_event_id"],
        fixture["refund_event_id"],
        fixture["reconciliation_event_id"],
    } <= ids(groups)
    event, _ = owner.get(
        f"{reconc}/{fixture['reconciliation_event_id']}", filters=synthetic
    )
    assert (
        event["outcome"] == "REVIEW_REQUIRED"
        and event["result_code"] == "CAPTURE_MISMATCH"
    )
    assert owner.get(reconc)[0]["results"] == []
    print(
        "PASS A5 read-only payment ledger, synthetic capture/refund separation, reconciliation event, and permissions"
    )


def test_rewards(auth, data):
    owner = auth("catalog_owner")
    scoped = auth("finance_scoped")
    outside = auth("finance_outside")
    finance = data["finance"]
    period = {"start_at": finance["period_from"], "end_at": finance["period_to"]}
    payment = {"payment_id": finance["payment_id"]}
    zone = {
        "region_id": data["regions"]["visible"],
        "category_id": data["categories"]["visible"],
    }
    path = ADMIN + "/finance/reports"
    scoped.get(path, filters=period, status=403)
    scoped.get(
        path,
        filters={**period, **zone, "region_id": data["regions"]["other"]},
        status=403,
    )
    report, _ = scoped.get(path, filters={**period, **zone})
    assert report["platform"] is None
    assert owner.get(path, filters=period)[0]["platform"]["receipts_minor"] == 0

    rules = REWARDS + "/rules"
    assert finance["rule_id"] in ids(owner.get(rules)[0])
    new, created = owner.command(
        rules,
        {
            "effective_at": timestamp(days=1),
            "terms_reference": REASON,
            "reason": REASON,
            "weights": [
                {
                    "category_id": zone["category_id"],
                    "revenue_weight_bps": 1000,
                    "reward_rate_bps": 100,
                }
            ],
        },
        status=201,
    )
    new_path = f"{rules}/{new['id']}"
    assert owner.get(new_path)[0]["approved_at"] is None
    owner.command(new_path + "/approve", {"reason": REASON}, created["ETag"])
    assert owner.get(new_path)[0]["approved_at"]

    calculations = REWARDS + "/calculations"
    prohibited = f"{calculations}/preview"
    scoped.get(prohibited, filters=payment, status=403)
    preview, _ = owner.get(prohibited, filters=payment)
    assert (
        preview["net_after_minor"] == 8500 and preview["rule_id"] == finance["rule_id"]
    )
    command = {
        **payment,
        "rule_id": finance["rule_id"],
        "preview_hash": preview["preview_hash"],
        "reason": REASON,
    }
    stale, _ = owner.command(
        calculations, {**command, "preview_hash": "0" * 64}, status=412
    )
    assert stale["error"]["code"] == "STALE_VERSION"
    key = str(uuid4())
    initial, _ = owner.command(calculations, command, key=key, status=201)
    assert owner.command(calculations, command, key=key)[0] == initial
    owner.command(calculations, command, status=409)

    refund = {"refund_id": finance["refund_id"]}
    adjust, _ = owner.get(prohibited, filters={**payment, **refund})
    correction, _ = owner.command(
        calculations,
        {**command, **refund, "preview_hash": adjust["preview_hash"]},
        status=201,
    )
    assert (
        correction["rule_id"] == initial["rule_id"]
        and correction["net_after_minor"] == 4500
    )
    synthetic = {"synthetic_only": "true"}
    assert {initial["id"], correction["id"]} <= ids(
        owner.get(calculations, filters=synthetic)[0]
    )
    accruals = REWARDS + "/accruals"
    rows, _ = scoped.get(accruals, filters=synthetic)
    assert {item["amount_minor"] for item in rows["results"]} == {637, -300}
    assert outside.get(accruals, filters=synthetic)[0]["results"] == []

    settlement, _ = owner.command(
        REWARDS + "/settlements",
        {
            "accrual_ids": sorted(ids(rows)),
            "external_reference": "SYNTHETIC-NO-TRANSFER",
            "document_reference": "SYNTHETIC-NO-BANK-DOCUMENT",
            "confirmed_at": timestamp(),
            "amount_minor": 337,
            "reason": REASON,
        },
        status=201,
    )
    assert settlement["id"] in ids(
        owner.get(REWARDS + "/settlements", filters=synthetic)[0]
    )
    measured, _ = owner.get(path, filters={**period, **synthetic})
    assert measured["service_activity"] is None
    assert measured["platform"] == {
        "receipts_minor": 10_000,
        "refunds_minor": 4_000,
        "fees_minor": 500,
        "insurance_transit_minor": 1_000,
        "net_platform_revenue_minor": 4_500,
        "allocated_minor": 3_600,
        "unallocated_minor": 900,
        "manager_accruals_minor": 337,
        "external_settlements_minor": 337,
    }
    print(
        "PASS A5 scoped finance, rule approval and historical selection, preview hash, immutable refund adjustment, accruals and synthetic external settlement"
    )


def test_insurance(auth, data):
    fixture = data["insurance"]
    owner = auth("catalog_owner")
    operator = auth("insurance_operator")
    outside = auth("insurance_outside")
    readonly = auth("insurance_reader")
    reviewer = auth("insurance_appeal_reviewer")
    flags_disabled(owner)
    claims = INSURANCE + "/claims"
    path = f"{claims}/{fixture['claim_id']}"
    appeal_path = f"{claims}/{fixture['appeal_claim_id']}"
    assert fixture["claim_id"] in ids(operator.get(claims)[0])
    assert fixture["other_claim_id"] not in ids(operator.get(claims)[0])
    outside.get(path, reason=True, status=404)
    operator.get(path, status=400)
    detail, tag = operator.get(path, reason=True)
    assert detail["status"] == "FILED" and detail["payout"] is None
    assert operator.get(path, reason=True)[1]["Cache-Control"] == "no-store"
    assert readonly.get(path, reason=True)[0]["status"] == "FILED"
    fixture_evidence = {"evidence_id": fixture["evidence_id"], "reason": REASON}
    referral = {
        **fixture_evidence,
        "external_reference": "SYNTHETIC-REFERRAL",
        "referred_at": timestamp(),
    }
    readonly.command(path + "/referral", referral, tag["ETag"], status=404)
    operator.command(path + "/referral", {"reason": REASON}, tag["ETag"], status=503)
    partner, _ = owner.command(
        INSURANCE + "/partners",
        {
            "code": "a5-smoke-historical-only",
            "display_name": "Synthetic operator-only fixture",
            "licence_reference": "SYNTHETIC-NOT-A-LICENCE",
            "synthetic": False,
            "reason": REASON,
        },
        status=201,
    )
    product, _ = owner.command(
        INSURANCE + "/product-versions",
        {
            "partner_id": partner["id"],
            "code": "a5-smoke-historical-program",
            "display_name": "Synthetic programme metadata",
            "category_id": fixture["category_id"],
            "terms_reference": "SYNTHETIC-NOT-A-CERTIFICATE",
            "risk_codes": ["damage"],
            "required_evidence": REASON,
            "report_within_seconds": 3600,
            "appeal_within_seconds": 3600,
            "policy_duration_seconds": 259_200,
            "limit_minor": 5000,
            "valid_from": timestamp(days=-4),
            "valid_until": timestamp(days=2),
            "reason": REASON,
        },
        status=201,
    )
    assert product["id"]
    policy, _ = operator.command(
        INSURANCE + "/policy-confirmations", fixture["policy_import"], status=201
    )
    coverage, _ = operator.command(
        f"{INSURANCE}/orders/{fixture['order_id']}/coverage",
        {
            "policy_id": policy["id"],
            "terms_version": fixture["terms_version"],
            **fixture["coverage_import_times"],
            **fixture_evidence,
        },
        f'"{fixture["order_version"]}"',
        status=201,
    )
    assert coverage["policy_id"] == policy["id"]

    _, current = operator.command(path + "/referral", referral, tag["ETag"])
    stale, _ = operator.command(path + "/referral", referral, tag["ETag"], status=412)
    assert stale["error"]["code"] == "STALE_VERSION"
    decision = {
        **fixture_evidence,
        "decision_reference": "SYNTHETIC-DECISION",
        "approved": True,
        "decided_at": timestamp(),
    }
    payout = {
        **fixture_evidence,
        "external_reference": "SYNTHETIC-NO-DISBURSEMENT",
        "amount_minor": 1000,
        "paid_at": timestamp(),
    }
    operator.command(path + "/payout", payout, current["ETag"], status=409)
    _, approved = operator.command(path + "/decision", decision, current["ETag"])
    inspected, _ = operator.get(path, reason=True)
    assert inspected["status"] == "APPROVED" and inspected["payout"] is None
    actual_payout = {**payout, "paid_at": timestamp()}
    operator.command(path + "/payout", actual_payout, approved["ETag"])
    confirmed, _ = operator.get(path, reason=True)
    assert confirmed["status"] == "PAID" and confirmed["payout"]["amount_minor"] == 1000

    appeal_data, tag = operator.get(appeal_path, reason=True)
    assert appeal_data["status"] == "APPEALED"
    _, next_tag = operator.command(
        appeal_path + "/referral",
        {
            **referral,
            "external_reference": "SYNTHETIC-APPEAL-REFERRAL",
            "evidence_id": fixture["appeal_evidence_id"],
            "referred_at": timestamp(),
        },
        tag["ETag"],
    )
    new_decision = {
        **decision,
        "evidence_id": fixture["appeal_evidence_id"],
        "decided_at": timestamp(),
        "decision_reference": "SYNTHETIC-APPEAL-DECISION",
    }
    operator.command(
        appeal_path + "/decision", new_decision, next_tag["ETag"], status=403
    )
    reviewer.command(appeal_path + "/decision", new_decision, next_tag["ETag"])
    view, _ = reviewer.get(appeal_path, reason=True)
    assert (
        view["status"] == "APPROVED"
        and len(view["decisions"]) == 2
        and view["payout"] is None
    )
    flags_disabled(owner)
    print(
        "PASS A5 documentary historical insurance, provider absent, scoped claim/referral/decision/payout, and independent appeal"
    )


def test_health(anonymous):
    def probe():
        for endpoint in ("/health/live", "/health/ready"):
            body, headers = anonymous.get(endpoint)
            assert body == {"status": "ok"}
            assert "no-store" in headers["Cache-Control"]

    probe()
    switch = os.environ.get("HYZMAT_E2E_REDIS_CONTROL")
    if not switch:
        print("PASS A6 health/live and health/ready. NOT_RUN Redis outage control")
        return
    subprocess.run([switch, "OFF"], check=True)
    try:
        assert anonymous.get("/health/live")[0] == {"status": "ok"}
        unavailable, headers = anonymous.get("/health/ready", status=503)
        assert unavailable["error"]["code"] == "SERVICE_UNAVAILABLE"
        assert unavailable["error"]["retryable"] is True
        assert "no-store" in headers["Cache-Control"]
    finally:
        subprocess.run([switch, "ON"], check=True)
    probe()
    print(
        "PASS A6 genuine Redis outage: API live 200, readiness 503 without dependency detail, readiness returns to 200"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--area",
        choices=("billing", "payments", "rewards", "insurance", "health"),
        action="append",
    )
    choices = set(
        parser.parse_args().area
        or ("billing", "payments", "rewards", "insurance", "health")
    )
    origin = os.environ["ADMIN_API_TARGET"].rstrip("/")
    parsed = urlsplit(origin)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
        or parsed.username
        or parsed.password
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        raise RuntimeError(
            "Use an isolated Stage 9 test instance on a loopback HTTPS origin"
        )
    ca = os.environ["ADMIN_API_CA"]
    path = Path(os.environ["ADMIN_E2E_FIXTURE"])
    if path.stat().st_mode & 0o077:
        raise RuntimeError("Private fixture must be readable only by its owner")
    data = json.loads(path.read_text(encoding="utf-8"))

    @cache
    def auth(label):
        return Http(origin, ca, data["actors"][label])

    anonymous = Http(origin, ca)
    anonymous.get("/health/ready")
    for tag, check in (
        ("billing", test_billing),
        ("payments", test_payment_ledger),
        ("rewards", test_rewards),
        ("insurance", test_insurance),
    ):
        if tag in choices:
            check(auth, data)
    if "health" in choices:
        test_health(anonymous)


if __name__ == "__main__":
    main()
