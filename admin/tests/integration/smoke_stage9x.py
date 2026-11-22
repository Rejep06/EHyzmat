"""Exercise new Stage 9x administrative routes against an isolated HTTPS instance."""

import argparse
import json
import os
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

from smoke_a2_a4 import ADMIN, Http, ids

REASON = "Проверка синтетической записи · ýörite"
CASE_REVIEW = {"purpose": "CASE_REVIEW", "reason": REASON}
ADMIN_ACCESS = ADMIN + "/me/effective-access"


def post(http, route, body, *, status=200, filters=None, binary=False):
    if filters:
        route += "?" + urlencode(filters)
    return http.send("POST", route, body, status=status, binary=binary)


def test_registry(auth, data):
    reader, owner = auth("stage9x_reader"), auth("catalog_owner")
    regions, categories = data["regions"], data["categories"]
    people = data["stage9x"]["people"]
    access, headers = reader.get(ADMIN_ACCESS)
    params = {
        "action": "admin.users.read",
        "region_id": regions["visible"],
        "category_id": categories["visible"],
    }
    assert reader.get(ADMIN_ACCESS + "/check", filters=params)[0]["allowed"]
    assert not reader.get(
        ADMIN_ACCESS + "/check", filters={**params, "category_id": categories["other"]}
    )[0]["allowed"]
    assert not reader.get(
        ADMIN_ACCESS + "/check", filters={**params, "region_id": regions["other"]}
    )[0]["allowed"]
    reader.send(
        "GET", ADMIN_ACCESS, status=304, headers={"If-None-Match": headers["ETag"]}
    )

    users = ADMIN + "/users"
    executors = ADMIN + "/executors"
    visible, foreign, unreviewed = (
        people["visible"],
        people["foreign"],
        people["no_kyc"],
    )
    assert visible["account_id"] in ids(reader.get(users)[0])
    assert foreign["account_id"] not in ids(reader.get(users)[0])
    assert unreviewed["account_id"] in ids(reader.get(users)[0])
    assert visible["id"] in ids(reader.get(executors)[0])
    assert unreviewed["id"] in ids(reader.get(executors)[0])
    reader.get(f"{users}/{foreign['account_id']}", status=404)
    reader.get(f"{executors}/{foreign['id']}", status=404)
    reader.get(f"{executors}/{people['other_category']['id']}", status=404)
    executor, _ = reader.get(f"{executors}/{unreviewed['id']}")
    assert executor["latest_identity_review_id"] is None
    assert unreviewed["service_id"] in ids(
        reader.get(f"{executors}/{unreviewed['id']}/services")[0]
    )
    detail, _ = reader.get(f"{users}/{visible['account_id']}")
    assert "phone" not in detail and "email" not in detail
    owner.command(
        ADMIN + f"/grants/{data['actors']['stage9x_reader']['grant_ids'][0]}/revoke",
        {"reason": REASON},
    )
    changed, changed_headers = reader.send(
        "GET",
        ADMIN_ACCESS,
        headers={"If-None-Match": headers["ETag"]},
    )
    assert changed["access_revision"] != access["access_revision"]
    assert changed_headers["ETag"] != headers["ETag"]
    assert not reader.get(ADMIN_ACCESS + "/check", filters=params)[0]["allowed"]
    reader.get(f"{executors}/{visible['id']}", status=403)
    print(
        "PASS effective access ETag/304, exact scope, revocation, and registry with and without a KYC case"
    )


def test_kyc(auth, data):
    reviewer = auth("stage9x_kyc")
    other = auth("stage9x_kyc_new")
    row = data["stage9x"]["people"]["review"]
    detail = f"{ADMIN}/executor-verification/{row['id']}"
    info, version = reviewer.get(detail)
    assert (
        info["available_actions"]
        and info["submitted_at"]
        and info["review_due_at"] is None
    )
    before, _ = reviewer.get(detail + "/history")
    assert before["results"]
    key = str(uuid4())
    receipt, _ = reviewer.command(detail + "/start", {}, version["ETag"], key=key)
    assert receipt["state"] == "UNDER_REVIEW"
    known, headers = post(reviewer, detail + "/receipt", {"idempotency_key": key})
    assert known["version"] == receipt["version"] and known["command"] == "start"
    assert known["expires_at"] and "no-store" in headers["Cache-Control"]
    post(other, detail + "/receipt", {"idempotency_key": key}, status=404)
    assert len(reviewer.get(detail + "/history")[0]["results"]) > len(before["results"])
    print(
        "PASS KYC action availability, scoped history and author-bound command receipt"
    )


def test_orders(auth, data):
    actor = auth("stage9x_orders")
    outside = auth("limited")
    order = data["stage9x"]["orders"]
    root = ADMIN + "/orders"
    visible, taxi, delivery, other = (
        order[name] for name in ("visible", "taxi", "delivery", "foreign")
    )
    allowed = ids(actor.get(root)[0])
    assert {visible["id"], taxi["id"], delivery["id"]} <= allowed
    assert other["id"] not in allowed
    actor.get(f"{root}/{other['id']}", status=404)
    detail = f"{root}/{visible['id']}"
    before, version = actor.get(detail)
    assert before["status"] == "SEARCHING"
    assert "DO NOT PROJECT" not in json.dumps(before)
    assert actor.get(detail + "/events")[0]["results"]
    assert actor.get(detail + "/terms")[0]["results"]
    contacts, headers = post(
        actor, detail + "/contacts", {**CASE_REVIEW, "case_id": visible["case_id"]}
    )
    assert contacts["contacts"] and "no-store" in headers["Cache-Control"]
    post(
        actor,
        detail + "/contacts",
        {**CASE_REVIEW, "case_id": taxi["case_id"]},
        status=404,
    )
    tracking, _ = post(
        actor,
        f"{root}/{taxi['id']}/tracking",
        {**CASE_REVIEW, "case_id": taxi["case_id"]},
    )
    assert round(tracking["position"]["latitude"], 3) == 38.30
    outside.get(detail, status=403)

    payload = {"case_id": visible["case_id"], "reason": REASON}
    key = str(uuid4())
    _, after = actor.command(detail + "/escalate", payload, version["ETag"], key=key)
    assert actor.command(detail + "/escalate", payload, version["ETag"], key=key)[0][
        "replayed"
    ]
    actor.command(detail + "/escalate", payload, after["ETag"], status=409)
    assert actor.get(detail)[0]["status"] == before["status"]
    print(
        "PASS orders HOME/TAXI/DELIVERY, scoped terms and events, protected contacts/GPS, escalation preserving participant status"
    )


def test_appointments(auth, data):
    staff = auth("stage9x_appointments")
    fixture = data["stage9x"]["appointments"]
    root = ADMIN + "/appointments"
    detail = f"{root}/{fixture['booking_id']}"
    booking, version = staff.get(detail)
    assert booking["status"] == "CONFIRMED"
    staff.get(f"{root}/{fixture['outside_booking_id']}", status=404)
    for path, key in (
        ("appointment-providers", "provider_id"),
        ("appointment-branches", "branch_id"),
        ("appointment-services", "service_id"),
        ("appointment-resources", "resource_id"),
    ):
        assert fixture[key] in ids(staff.get(f"{ADMIN}/{path}")[0])
    assert fixture["booking_id"] in ids(staff.get(root)[0])
    start = datetime.fromisoformat(fixture["starts_at"])
    window = {
        "branch_id": fixture["branch_id"],
        "starts_at": (start - timedelta(hours=2)).isoformat(),
        "ends_at": (start + timedelta(days=1)).isoformat(),
    }
    calendar = ADMIN + "/appointment-calendar"
    recorded = staff.get(calendar, filters={**window, "state": "BOOKING"})[0]["results"]
    assert fixture["booking_id"] in {item["booking_id"] for item in recorded}
    slots = staff.get(
        calendar,
        filters={
            **window,
            "state": "AVAILABLE",
            "service_id": fixture["service_id"],
            "resource_id": fixture["resource_id"],
        },
    )[0]["results"]
    assert slots and all(item["booking_id"] is None for item in slots)
    body = {
        "starts_at": fixture["occupied_start"],
        "ends_at": fixture["occupied_end"],
        "reason": REASON,
    }
    denied, _ = staff.command(detail + "/reschedule", body, version["ETag"], status=409)
    assert denied["error"]["code"] == "SLOT_UNAVAILABLE"
    changed = {
        "starts_at": fixture["move_start"],
        "ends_at": fixture["move_end"],
        "reason": REASON,
    }
    _, after = staff.command(detail + "/reschedule", changed, version["ETag"])
    assert staff.get(detail + "/revisions")[0]["results"]
    staff.command(detail + "/cancel", {"reason": REASON}, after["ETag"])
    assert staff.get(detail)[0]["status"] == "CANCELLED"
    print(
        "PASS appointment inventory, distinct confirmed bookings and available slots, occupied interval 409, reschedule history and cancellation"
    )


def test_catalog(auth, data):
    owner = auth("catalog_owner")
    catalog = data["catalog"]
    category, _ = owner.command(
        ADMIN + "/categories",
        {
            "code": "stage9x-smoke-preview",
            "name_ru": "Учебная категория",
            "name_tk": "Synag kategoriýasy",
            "group": catalog["group_id"],
            "workflow": "HOME_SERVICE",
        },
        status=201,
    )
    category_path = f"{ADMIN}/categories/{category['id']}"
    preview, version = owner.get(category_path + "/publication/preview")
    assert not preview["publishable"]
    assert any(row["code"] == "NO_LAUNCHED_COVERAGE" for row in preview["blockers"])
    owner.send(
        "PUT",
        category_path + "/publication",
        {"is_published": True},
        headers={"If-Match": version["ETag"]},
        status=409,
    )
    policy = {
        "assignment_modes": ["DIRECT"],
        "default_assignment_mode": "DIRECT",
        "pricing_models": ["FIXED"],
    }
    _, updated = owner.send(
        "POST",
        category_path + "/policies",
        policy,
        status=201,
        headers={"If-Match": version["ETag"]},
    )
    owner.send(
        "PUT",
        category_path + "/availability",
        {
            "region_id": data["regions"]["visible"],
            "city_id": catalog["city_id"],
            "is_enabled": True,
        },
        headers={"If-Match": updated["ETag"]},
    )
    preview, ready = owner.get(category_path + "/publication/preview")
    assert preview["publishable"] and preview["blockers"] == []
    assert owner.send(
        "PUT",
        category_path + "/publication",
        {"is_published": True},
        headers={"If-Match": ready["ETag"]},
    )[0]["is_published"]
    proposal = f"{ADMIN}/category-proposals/{catalog['proposal_id']}/review"
    assert "available_actions" in owner.get(proposal)[0]
    print(
        "PASS server publication prerequisites and ETag, opened coverage and publication, proposal review projection"
    )


def test_protected(auth, data):
    staff = auth("stage9x_orders")
    issue = data["stage9x"]["orders"]["visible"]["case_id"]
    route = f"{ADMIN}/complaints/{issue}"
    assert staff.get(route + "/action-state")[0]["assigned_to_me"]
    assert post(staff, route, CASE_REVIEW)[0]["id"] == issue
    assert post(staff, route + "/history", CASE_REVIEW)[0]["results"]
    safety = data["complaints"]["safety"]
    statement_route = f"{ADMIN}/complaints/{safety['id']}/statements"
    statements, headers = post(auth("support"), statement_route, CASE_REVIEW)
    (statement,) = statements["results"]
    assert statement["body"] == "Учебное заявление участника · ýörite"
    assert statement["side"] == "REPORTER"
    assert "no-store" in headers["Cache-Control"]
    post(staff, statement_route, CASE_REVIEW, status=404)

    visit = data["stage9x"]["orders"]["remedial"]
    visit_route = f"{ADMIN}/complaints/{visit['case_id']}/remedial-visits"
    visits, headers = post(auth("stage9x_safety_visits"), visit_route, CASE_REVIEW)
    (accepted,) = visits["results"]
    assert accepted["id"] == visit["remedial_id"] and accepted["status"] == "ACCEPTED"
    assert accepted["accepted_at"] and not accepted["safety_hold"]
    assert "no-store" in headers["Cache-Control"]
    post(staff, visit_route, CASE_REVIEW, status=404)
    jobs = data["jobs"]
    moderator = auth("jobs_moderator")
    job_path = ADMIN + "/jobs"
    assert (
        moderator.get(f"{job_path}/employers/{jobs['employer_id']}")[0]["id"]
        == jobs["employer_id"]
    )
    assert (
        moderator.get(f"{job_path}/vacancies/{jobs['vacancy_id']}")[0]["id"]
        == jobs["vacancy_id"]
    )
    assert moderator.get(f"{job_path}/vacancies/{jobs['vacancy_id']}/revisions")[0][
        "results"
    ]
    if "jobs_resume" in data["actors"]:
        resume_reader = auth("jobs_resume")
        apps = job_path + "/applications"
        results, _ = post(resume_reader, apps + "/query", CASE_REVIEW)
        assert jobs["application_id"] in ids(results)
        assert "PRIVATE SYNTHETIC" not in json.dumps(results)
        cv, _ = post(
            resume_reader, f"{apps}/{jobs['application_id']}/resume", CASE_REVIEW
        )
        assert cv["application_id"] == jobs["application_id"]
        outsider = auth("jobs_readonly")
        post(
            outsider, f"{apps}/{jobs['application_id']}/resume", CASE_REVIEW, status=403
        )
        if cv["file_available"]:
            payload, headers = post(
                resume_reader,
                f"{apps}/{jobs['application_id']}/resume/file",
                CASE_REVIEW,
                binary=True,
            )
            assert payload and headers["Content-Type"].startswith("text/plain")
    print(
        "PASS Unicode-purpose complaint details/history/statements/visits, Jobs real details/revisions and scoped CV"
    )


def test_commercial_history(auth, data):
    owner = auth("catalog_owner")
    historic = data["stage9x"]["billing"]
    route = ADMIN + "/billing"
    readiness, _ = owner.get(
        f"{route}/policies/{historic['policy_id']}/commercial-readiness"
    )
    assert (
        not readiness["effective_sales_enabled"]
        and not readiness["effective_paid_standard"]
    )
    assert all(not row["allowed"] for row in readiness["commands"])
    target = f"{route}/users/{historic['user_id']}"
    for source, ref in (
        ("TRIAL", "trial_id"),
        ("MIGRATION_GRACE", "grace_id"),
        ("PAID", "paid_id"),
    ):
        payload, _ = owner.get(
            target + "/access-periods",
            reason=True,
            filters={
                "source": source,
                **({"synthetic": "true"} if source == "PAID" else {}),
            },
        )
        assert historic[ref] in ids(payload)
    assert historic["notice_id"] in ids(
        owner.get(target + "/transition-notices", reason=True)[0]
    )
    assert owner.get(route + "/job-board-policy/history")[0]["results"]

    ledger = data["payments"]
    synthetic = {"synthetic": "true"}
    intent_path = f"{ADMIN}/payment-intents/{ledger['intent_id']}"
    assert ledger["intent_id"] in ids(
        owner.get(ADMIN + "/payment-intents", reason=True, filters=synthetic)[0]
    )
    receipt, _ = post(owner, intent_path, CASE_REVIEW, filters=synthetic)
    assert receipt["is_test"] and receipt["transaction_id"] == ledger["payment_id"]
    item = f"{ADMIN}/payment-transactions/{ledger['payment_id']}"
    assert (
        owner.get(item + "/intent", reason=True, filters=synthetic)[0]["id"]
        == ledger["intent_id"]
    )
    assert ledger["refund_id"] in ids(
        owner.get(item + "/refunds", reason=True, filters=synthetic)[0]
    )
    assert (
        int(
            owner.get(
                item + f"/refunds/{ledger['refund_id']}", reason=True, filters=synthetic
            )[0]["amount_minor"]
        )
        == 4000
    )

    insurance_reader = auth("insurance_reader")
    insurance = data["insurance"]
    policies = ADMIN + "/insurance/policies"
    assert insurance["policy_id"] in ids(insurance_reader.get(policies, reason=True)[0])
    policy, _ = post(
        insurance_reader, f"{policies}/{insurance['policy_id']}", CASE_REVIEW
    )
    assert (
        policy["partner_id"] == insurance["partner_id"]
        and policy["external_reference_masked"]
    )
    order_path = f"{ADMIN}/insurance/orders/{insurance['order_id']}/coverage"
    assert insurance["coverage_id"] in ids(
        insurance_reader.get(order_path, reason=True)[0]
    )
    claims = f"{ADMIN}/insurance/claims"
    assert (
        post(insurance_reader, f"{claims}/{insurance['claim_id']}", CASE_REVIEW)[0][
            "payout"
        ]
        is None
    )
    post(
        insurance_reader,
        f"{claims}/{insurance['other_claim_id']}",
        CASE_REVIEW,
        status=404,
    )
    print(
        "PASS commercial readiness with sales off, read-only access and notice history, synthetic intent/refunds, scoped historical insurance"
    )


def test_operations(auth, data):
    staff, operator = auth("stage9x_audit"), auth("stage9x_ops")
    orders = data["stage9x"]["orders"]
    audit = ADMIN + "/audit"
    broad, _ = operator.get(ADMIN + "/operations")
    scoped, _ = staff.get(ADMIN + "/operations")
    assert broad["worker"] and isinstance(broad["integrations"], list)
    assert scoped["worker"] is None and scoped["integrations"] == []
    counts, _ = staff.get(ADMIN + "/operations/queues")
    counts_by_kind = {row["kind"]: row for row in counts["queues"]}
    assert counts_by_kind["orders"]["count"] >= 1
    assert counts_by_kind["appointments"]["count"] is None
    visible, foreign = (
        orders["audit_events"]["visible"],
        orders["audit_events"]["foreign"],
    )
    rows, _ = staff.get(audit, filters={"resource_id": orders["visible"]["id"]})
    assert visible in {row["id"] for row in rows["items"]}
    assert (
        staff.get(audit, filters={"resource_id": orders["foreign"]["id"]})[0]["items"]
        == []
    )
    now = datetime.now(tz=UTC)
    export_payload = {
        "resource_id": orders["visible"]["id"],
        "from_at": (now - timedelta(days=1)).isoformat(),
        "before_at": now.isoformat(),
        "purpose": "INCIDENT_REVIEW",
        "reason": REASON,
    }
    key = str(uuid4())
    receipt, _ = staff.command(audit + "/exports", export_payload, key=key, status=201)
    assert staff.command(audit + "/exports", export_payload, key=key)[0] == receipt
    result, headers = post(
        staff, audit + "/exports/download", {"export_id": receipt["id"]}, binary=True
    )
    assert visible.encode() in result and foreign.encode() not in result
    assert REASON.encode() not in result and "no-store" in headers["Cache-Control"]
    print(
        "PASS scoped queue, global vs scoped operations, scoped audit and idempotent redacted CSV"
    )


def main():
    choices = {
        "registry": test_registry,
        "kyc": test_kyc,
        "orders": test_orders,
        "appointments": test_appointments,
        "catalog": test_catalog,
        "protected": test_protected,
        "commercial": test_commercial_history,
        "operations": test_operations,
    }
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--area", choices=choices, action="append")
    requested = parser.parse_args().area or list(choices)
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
        raise RuntimeError("Expect an isolated Stage 9x HTTPS API on loopback")
    fixture = Path(os.environ["ADMIN_E2E_FIXTURE"])
    if fixture.stat().st_mode & 0o077:
        raise RuntimeError("Keep the test fixture private")
    data = json.loads(fixture.read_text(encoding="utf-8"))
    ca = os.environ["ADMIN_API_CA"]

    @cache
    def auth(label):
        return Http(origin, ca, data["actors"][label])

    public = Http(origin, ca)
    for endpoint in ("/health/live", "/health/ready"):
        assert public.get(endpoint)[0] == {"status": "ok"}
    for name in requested:
        choices[name](auth, data)


if __name__ == "__main__":
    main()
