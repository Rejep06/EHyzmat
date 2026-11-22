"""Exercise Stage 9 admin A2–A4 HTTP operations on disposal-only test fixtures."""

import argparse
import csv
import http.cookiejar
import json
import os
import ssl
import time
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import (
    HTTPCookieProcessor,
    HTTPSHandler,
    ProxyHandler,
    Request,
    build_opener,
)
from uuid import uuid4

import pyotp

ADMIN = "/api/v1/admin"
AUTH = ADMIN + "/auth"
REASON = "Isolated synthetic integration test"


class Http:
    def __init__(self, origin, ca, actor=None):
        self.origin = origin
        self.csrf = None
        cookies = http.cookiejar.CookieJar()
        ctx = ssl.create_default_context(cafile=ca)
        self.opener = build_opener(
            ProxyHandler({}), HTTPSHandler(context=ctx), HTTPCookieProcessor(cookies)
        )
        if actor:
            csrf, _ = self.send("GET", AUTH + "/csrf")
            self.csrf = csrf["csrf_token"]
            session, _ = self.send(
                "POST",
                AUTH + "/login",
                {
                    "phone": actor["phone"],
                    "password": actor["password"],
                    "totp": pyotp.TOTP(actor["totp_secret"]).now(),
                },
            )
            assert session["id"] == actor["id"]
            self.csrf = session["csrf_token"]

    def send(self, method, path, body=None, *, status=200, headers=None, binary=False):
        values = dict(headers or {})
        if method not in {"GET", "HEAD"}:
            values["Origin"] = self.origin
            if self.csrf:
                values["X-CSRFToken"] = self.csrf
        if body is not None:
            values["Content-Type"] = "application/json"
            body = json.dumps(body).encode()
        req = Request(self.origin + path, data=body, method=method, headers=values)
        try:
            response = self.opener.open(req, timeout=10)
        except HTTPError as error:
            response = error
        with response:
            raw = response.read()
            actual = response.status
            assert response.headers.get("X-Request-ID")
            if actual != status:
                code = None
                if "application/json" in response.headers.get("Content-Type", ""):
                    code = json.loads(raw).get("error", {}).get("code")
                raise AssertionError((method, path.split("?")[0], status, actual, code))
            return (
                raw if binary else (json.loads(raw) if raw else None)
            ), response.headers

    def get(self, path, *, reason=False, status=200, binary=False, filters=None):
        if filters:
            path = f"{path}?{urlencode(filters)}"
        return self.send(
            "GET",
            path,
            status=status,
            binary=binary,
            headers={"X-Access-Reason": REASON} if reason else None,
        )

    def command(self, path, body, version=None, *, key=None, status=200):
        headers = {"Idempotency-Key": key or str(uuid4())}
        if version is not None:
            headers["If-Match"] = version
        return self.send("POST", path, body, headers=headers, status=status)


def ids(data):
    return {row["id"] for row in data["results"]}


def creator(refer, label):
    return {
        "code": f"a24-http-{refer}",
        "name_ru": f"Учебный {label}",
        "name_tk": f"Synag {refer}",
    }


def test_catalog(auth, fixture):
    owner = auth("catalog_owner")
    scoped = auth("catalog_scoped")
    root = ADMIN
    catalogs = fixture["catalog"]
    region_id = fixture["regions"]["visible"]
    other_region = fixture["regions"]["other"]

    group, group_created = owner.send(
        "POST",
        root + "/category-groups",
        {**creator("group", "раздел"), "is_published": True},
        status=201,
    )
    group_id = group["id"]
    group_path = f"{root}/category-groups/{group_id}"
    group_page, _ = owner.get(root + "/category-groups", filters={"limit": 1})
    assert len(group_page["results"]) == 1
    assert group_page["next_cursor"] is not None
    follow_page, _ = owner.get(
        root + "/category-groups",
        filters={"limit": 1, "cursor": group_page["next_cursor"]},
    )
    assert ids(follow_page) != ids(group_page)
    assert owner.get(group_path)[0]["id"] == group_id
    assert (
        owner.send(
            "PATCH",
            group_path,
            {"name_ru": "Раздел HTTP"},
            headers={"If-Match": group_created["ETag"]},
        )[0]["name_ru"]
        == "Раздел HTTP"
    )

    category, cat_created = owner.send(
        "POST",
        root + "/categories",
        {
            **creator("category", "ремонт"),
            "workflow": "HOME_SERVICE",
            "group": group_id,
        },
        status=201,
    )
    category_path = f"{root}/categories/{category['id']}"
    assert owner.get(category_path)[0]["id"] == category["id"]
    _, headers = owner.get(category_path)
    assert cat_created["ETag"] == headers["ETag"]
    failed, _ = owner.send(
        "PUT",
        category_path + "/publication",
        {"is_published": True},
        headers={"If-Match": headers["ETag"]},
        status=409,
    )
    assert failed["error"]["code"] == "INVALID_TRANSITION"
    _, category_updated = owner.send(
        "PATCH",
        category_path,
        {"name_ru": "Учебный ремонт HTTP"},
        headers={"If-Match": headers["ETag"]},
    )
    policy = {
        "assignment_modes": ["DIRECT"],
        "default_assignment_mode": "DIRECT",
        "pricing_models": ["FIXED"],
        "order_form_schema": {"type": "object"},
    }
    _, policy_headers = owner.send(
        "POST",
        category_path + "/policies",
        policy,
        headers={"If-Match": category_updated["ETag"]},
        status=201,
    )
    stale, _ = owner.send(
        "POST",
        category_path + "/policies",
        policy,
        headers={"If-Match": category_updated["ETag"]},
        status=412,
    )
    assert stale["error"]["code"] == "STALE_VERSION"
    _, revised_policy = owner.send(
        "POST",
        category_path + "/policies",
        {**policy, "pricing_models": ["NEGOTIATED"]},
        headers={"If-Match": policy_headers["ETag"]},
        status=201,
    )
    configs, _ = owner.get(category_path + "/policies")
    assert {tuple(item["pricing_models"]) for item in configs["results"]} == {
        ("FIXED",),
        ("NEGOTIATED",),
    }
    _, requirement_headers = owner.send(
        "POST",
        category_path + "/requirements",
        {
            **creator("proof", "документ"),
            "kind": "DOCUMENT",
            "is_required": True,
            "is_active": True,
        },
        headers={"If-Match": revised_policy["ETag"]},
        status=201,
    )
    assert len(owner.get(category_path + "/requirements")[0]["results"]) == 1
    published, _ = owner.send(
        "PUT",
        category_path + "/publication",
        {"is_published": True},
        headers={"If-Match": requirement_headers["ETag"]},
    )
    assert published["is_published"] is True
    assert category["id"] in ids(owner.get(root + "/categories")[0])

    scoped_category_path = f"{root}/categories/{catalogs['category_id']}"
    scoped.get(scoped_category_path, status=404)
    availability, avail_headers = scoped.get(
        scoped_category_path + "/availability",
        filters={"region_id": region_id, "city_id": catalogs["city_id"]},
    )
    assert availability["is_enabled"] is None
    changed, _ = scoped.send(
        "PUT",
        scoped_category_path + "/availability",
        {"region_id": region_id, "city_id": catalogs["city_id"], "is_enabled": False},
        headers={"If-Match": avail_headers["ETag"]},
    )
    assert changed["is_enabled"] is False
    scoped.get(
        scoped_category_path + "/availability",
        filters={"region_id": other_region},
        status=403,
    )
    scoped.get(
        f"{root}/categories/{fixture['categories']['other']}/availability",
        filters={"region_id": region_id},
        status=403,
    )

    proposals = root + "/category-proposals"
    assert catalogs["proposal_id"] in ids(scoped.get(proposals)[0])
    assert catalogs["other_proposal_id"] not in ids(scoped.get(proposals)[0])
    scoped.get(f"{proposals}/{catalogs['other_proposal_id']}", status=404)
    proposal_path = f"{proposals}/{catalogs['proposal_id']}"
    proposal, current = scoped.get(proposal_path)
    assert proposal["status"] == "SUBMITTED"
    step = {"to_status": "IN_REVIEW", "reason": REASON}
    key = str(uuid4())
    started, next_version = scoped.command(
        proposal_path + "/transition", step, current["ETag"], key=key
    )
    replayed, _ = scoped.command(
        proposal_path + "/transition", step, current["ETag"], key=key
    )
    assert replayed == started
    lost_race, _ = owner.command(
        proposal_path + "/transition", step, current["ETag"], status=412
    )
    assert lost_race["error"]["code"] == "STALE_VERSION"
    denied, _ = owner.command(
        proposal_path + "/transition",
        {"to_status": "APPROVED", "reason": REASON},
        next_version["ETag"],
        status=403,
    )
    assert denied["error"]["code"] == "FORBIDDEN_SCOPE"
    assert (
        scoped.command(
            proposal_path + "/transition",
            {"to_status": "APPROVED", "reason": REASON},
            next_version["ETag"],
        )[0]["to_status"]
        == "APPROVED"
    )

    region, _ = owner.send(
        "POST",
        root + "/regions",
        {**creator("region", "регион"), "kind": "VELAYAT", "source_reference": REASON},
        status=201,
    )
    region_path = f"{root}/regions/{region['id']}"
    _, headers = owner.get(region_path)
    assert owner.send(
        "PATCH",
        region_path,
        {"is_launched": True},
        headers={"If-Match": headers["ETag"]},
    )[0]["is_launched"]
    city, _ = owner.send(
        "POST",
        root + "/cities",
        {
            **creator("city", "город"),
            "region": region["id"],
            "source_reference": REASON,
        },
        status=201,
    )
    city_path = f"{root}/cities/{city['id']}"
    _, city_headers = owner.get(city_path)
    assert owner.send(
        "PATCH",
        city_path,
        {"is_launched": True},
        headers={"If-Match": city_headers["ETag"]},
    )[0]["is_launched"]
    area, _ = owner.send(
        "POST",
        root + "/service-areas",
        {**creator("area", "участок"), "city": city["id"], "source_reference": REASON},
        status=201,
    )
    area_path = f"{root}/service-areas/{area['id']}"
    _, area_headers = owner.get(area_path)
    assert owner.send(
        "PATCH",
        area_path,
        {"is_active": True},
        headers={"If-Match": area_headers["ETag"]},
    )[0]["is_active"]
    for key, item in (("regions", region), ("cities", city), ("service-areas", area)):
        assert item["id"] in ids(owner.get(f"{root}/{key}")[0])

    grants_path = root + "/grants"
    scoped.get(grants_path, status=403)
    payload = {
        "user_id": catalogs["grant_user_id"],
        "role": "MODERATOR",
        "region_id": region_id,
        "category_id": catalogs["category_id"],
        "permissions": ["reviews.moderate"],
        "reason": REASON,
    }
    grant_key = str(uuid4())
    created, _ = owner.command(grants_path, payload, key=grant_key, status=201)
    assert (created["region_id"], created["category_id"]) == (
        region_id,
        catalogs["category_id"],
    )
    assert owner.command(grants_path, payload, key=grant_key)[0]["id"] == created["id"]
    revoked, _ = owner.command(
        f"{grants_path}/{created['id']}/revoke", {"reason": REASON}
    )
    assert revoked["revoked_at"]
    category_manager = {**payload, "role": "CATEGORY_MANAGER", "region_id": None}
    manager, _ = owner.command(grants_path, category_manager, status=201)
    already_exists, _ = owner.command(grants_path, category_manager, status=409)
    assert already_exists["error"]["code"] == "CATEGORY_MANAGER_EXISTS"
    owner.command(f"{grants_path}/{manager['id']}/revoke", {"reason": REASON})
    scope_grant = fixture["actors"]["catalog_scoped"]["grant_ids"][0]
    owner.command(f"{grants_path}/{scope_grant}/revoke", {"reason": REASON})
    scoped.get(proposal_path, status=401)
    print(
        "PASS A2 catalog/group, versioned policy and publication prerequisites, exact scoped availability, proposal replay/competing decision, geography and grant lifecycle"
    )


def test_jobs(auth, fixture):
    moderator = auth("jobs_moderator")
    exporter = auth("jobs_exporter")
    reader = auth("jobs_readonly")
    root = ADMIN + "/jobs"
    jobs = fixture["jobs"]
    employers, _ = moderator.get(root + "/employers")
    assert jobs["employer_id"] in ids(employers) and jobs[
        "other_employer_id"
    ] not in ids(employers)
    pending = next(
        row for row in employers["results"] if row["id"] == jobs["employer_id"]
    )
    vacancies, _ = moderator.get(
        root + "/vacancies", filters={"status": "PENDING_REVIEW"}
    )
    assert jobs["other_vacancy_id"] not in ids(vacancies)
    vacancy = next(
        row for row in vacancies["results"] if row["id"] == jobs["vacancy_id"]
    )
    vacancy_path = f"{root}/vacancies/{vacancy['id']}"
    decision = {"decision": "PUBLISH", "reason": REASON}
    failed, _ = moderator.command(
        f"{vacancy_path}/decision", decision, f'"{vacancy["version"]}"', status=403
    )
    assert failed["error"]["code"] == "EMPLOYER_VERIFICATION_REQUIRED"
    moderator.command(
        f"{root}/employers/{pending['id']}/decision",
        {"decision": "VERIFY", "reason": REASON},
        f'"{pending["version"]}"',
    )
    key = str(uuid4())
    _, headers = moderator.command(
        f"{vacancy_path}/decision", decision, f'"{vacancy["version"]}"', key=key
    )
    assert headers["ETag"] == '"2"'
    replay, _ = moderator.command(
        f"{vacancy_path}/decision", decision, f'"{vacancy["version"]}"', key=key
    )
    assert replay["replayed"]
    assert moderator.get(vacancy_path + "/moderation")[0]["results"]
    assert (
        moderator.get(f"/api/v1/jobs/vacancies/{vacancy['id']}")[0]["id"]
        == vacancy["id"]
    )

    reports = root + "/vacancy-reports"
    assert jobs["report_id"] in ids(moderator.get(reports)[0])
    assert jobs["other_report_id"] not in ids(moderator.get(reports)[0])
    moderator.get(f"{reports}/{jobs['other_report_id']}", status=404)
    report_path = f"{reports}/{jobs['report_id']}"
    _, tag = moderator.get(report_path)
    moderator.command(
        report_path + "/decision",
        {"decision": "DISMISS", "reason": REASON},
        tag["ETag"],
    )
    assert moderator.get(report_path)[0]["status"] == "DISMISSED"

    applications = root + "/applications"
    assert moderator.get(applications, reason=True)[0]["results"] == []
    moderator.get(
        applications,
        reason=True,
        filters={"region_id": fixture["regions"]["visible"]},
        status=403,
    )
    reader.get(applications, status=400)
    applied, _ = reader.get(applications, reason=True)
    assert jobs["application_id"] in ids(applied)
    assert jobs["other_application_id"] not in ids(applied)
    assert "PRIVATE SYNTHETIC" not in json.dumps(applied)
    reader.get(
        applications,
        reason=True,
        filters={"region_id": fixture["regions"]["other"]},
        status=403,
    )
    now = datetime.now(tz=UTC)
    dates = {
        "created_from": (now - timedelta(days=1)).isoformat(),
        "created_before": (now + timedelta(days=1)).isoformat(),
    }
    export_path = applications + "/export"
    metadata = {"region_id": fixture["regions"]["visible"], "reason": REASON, **dates}
    reader.command(export_path, metadata, status=403)
    exporter.command(
        export_path, {**metadata, "region_id": fixture["regions"]["other"]}, status=403
    )
    key = str(uuid4())
    export, _ = exporter.command(export_path, metadata, key=key, status=202)
    replayed, _ = exporter.command(export_path, metadata, key=key, status=202)
    assert replayed["replayed"] and replayed["object_id"] == export["object_id"]
    detail = f"{export_path}/{export['object_id']}"
    reader.get(detail + "/download", status=404)
    for _ in range(30):
        item, _ = exporter.get(detail)
        if item["status"] == "READY":
            break
        assert item["status"] == "PENDING"
        time.sleep(0.25)
    assert item["status"] == "READY", (
        "Start the genuine Stage 9 run_order_worker for Jobs export"
    )
    data, headers = exporter.get(detail + "/download", binary=True)
    csv_rows = list(csv.DictReader(StringIO(data.decode())))
    assert len(csv_rows) == item["row_count"] == 1
    assert tuple(csv_rows[0]) == (
        "application_id",
        "vacancy_id",
        "status",
        "created_at",
        "updated_at",
    )
    assert csv_rows[0]["application_id"] == jobs["application_id"]
    assert (
        jobs["other_application_id"] not in data.decode()
        and b"PRIVATE SYNTHETIC" not in data
    )
    assert headers["Cache-Control"] == "no-store"
    print(
        "PASS A3 Jobs moderation, current revision, foreign-region denial, sanitized applications and worker-backed scoped CSV"
    )


def test_support(auth, fixture):
    reviewer = auth("support_http")
    other = auth("support_other")
    arbiter = auth("support_http_appeal")
    root = ADMIN + "/complaints"
    complaints = fixture["complaints"]
    support = fixture["support"]
    safe = complaints["http_safety"]
    safety_id = safe["id"]
    scoped_path = f"{root}/{safety_id}"
    foreign_id = complaints["other_region"]["id"]
    foreign_evidence = complaints["other_region"]["evidence_id"]
    safety_list, _ = reviewer.get(
        root, filters={"priority": "SAFETY", "assigned_to_me": "true"}
    )
    assert safety_id in ids(safety_list) and foreign_id not in ids(safety_list)
    foreign = f"{root}/{foreign_id}/evidence/{foreign_evidence}/content"
    reviewer.get(foreign, reason=True, status=404)
    other.get(scoped_path, reason=True, status=404)
    reviewer.get(scoped_path, status=400)
    details, case_headers = reviewer.get(scoped_path, reason=True)
    assert details["status"] == "IN_REVIEW" and details["priority"] == "SAFETY"
    assert reviewer.get(scoped_path + "/history", reason=True)[0]["results"]
    evidence_base = f"{scoped_path}/evidence"
    evidence_page, _ = reviewer.get(evidence_base, reason=True)
    evidence = next(
        item for item in evidence_page["results"] if item["id"] == safe["evidence_id"]
    )
    evidence_path = f"{evidence_base}/{evidence['id']}"
    data, headers = reviewer.get(evidence_path + "/content", reason=True, binary=True)
    assert (
        data.startswith(bytes.fromhex("89504e470d0a1a0a"))
        and "no-store" in headers["Cache-Control"]
    )
    assert "attachment" in headers["Content-Disposition"]
    until = (datetime.now(tz=UTC) + timedelta(days=1)).isoformat()
    hold_headers = {"If-Match": f'"{evidence["version"]}"', "X-Access-Reason": REASON}
    held, evidence_headers = reviewer.send(
        "PUT", evidence_path + "/hold", {"hold_until": until}, headers=hold_headers
    )
    assert held["hold_until"]
    reviewer.send(
        "PUT",
        evidence_path + "/hold",
        {"hold_until": None},
        headers={**hold_headers, "If-Match": evidence_headers["ETag"]},
    )

    free = complaints["http_unassigned"]["id"]
    assign = {"command": "ASSIGN", "reason": REASON}
    command_path = f"{root}/{free}/actions"
    reviewer.get(f"{root}/{free}", reason=True, status=404)
    key = str(uuid4())
    assigned, assigned_headers = reviewer.command(command_path, assign, '"1"', key=key)
    repeated, _ = reviewer.command(command_path, assign, '"1"', key=key)
    assert assigned["complaint_id"] == free and repeated["replayed"]
    assert reviewer.get(f"{root}/{free}", reason=True)[0]["status"] == "TRIAGE"
    stale, _ = reviewer.command(
        command_path, {"command": "START_REVIEW", "reason": REASON}, '"1"', status=412
    )
    assert stale["error"]["code"] == "STALE_VERSION"
    _, started = reviewer.command(
        command_path,
        {"command": "START_REVIEW", "reason": REASON},
        assigned_headers["ETag"],
    )
    reviewer.command(
        command_path,
        {
            "command": "REJECT",
            "reason": REASON,
            "participant_note": "Synthetic explanation",
        },
        started["ETag"],
    )

    restrictions = ADMIN + "/restrictions"
    sanctions = {
        "case_id": safety_id,
        "evidence_id": evidence["id"],
        "sanction": "CATEGORY_PAUSE",
        "expires_at": until,
        "reason": REASON,
    }
    reviewer.command(
        restrictions,
        {**sanctions, "sanction": "PERMANENT_RESTRICTION", "expires_at": None},
        case_headers["ETag"],
        status=403,
    )
    created, tag = reviewer.command(
        restrictions, sanctions, case_headers["ETag"], status=201
    )
    restriction = f"{restrictions}/{created['id']}"
    assert created["case_id"] == safety_id and created["sanction"] == "CATEGORY_PAUSE"
    assert created["id"] in ids(reviewer.get(restrictions)[0])
    reviewer.get(restriction)
    reviewer.command(restriction + "/revoke", {"reason": REASON}, tag["ETag"])

    appeals = ADMIN + "/restriction-appeals"
    appeal_path = f"{appeals}/{support['appeal_id']}"
    assert support["appeal_id"] not in ids(reviewer.get(appeals)[0])
    reviewer.get(appeal_path, reason=True, status=404)
    assert support["appeal_id"] in ids(arbiter.get(appeals)[0])
    _, tag = arbiter.get(appeal_path, reason=True)
    _, opened = arbiter.command(
        appeal_path, {"decision": "OPEN_REVIEW", "reason": REASON}, tag["ETag"]
    )
    result, _ = arbiter.command(
        appeal_path, {"decision": "UPHOLD_APPEAL", "reason": REASON}, opened["ETag"]
    )
    assert result["status"] == "UPHELD"

    reviews = ADMIN + "/reviews"
    pending, _ = reviewer.get(reviews, filters={"text_state": "PENDING"})
    row = next(
        item for item in pending["results"] if item["id"] == support["review_id"]
    )
    body = {"text_state": "HIDDEN", "rating_included": True, "reason": REASON}
    reviewer.command(f"{reviews}/{row['id']}/moderation", body, f'"{row["version"]}"')
    hidden, _ = reviewer.get(reviews, filters={"text_state": "HIDDEN"})
    assert row["id"] in ids(hidden)
    print(
        "PASS A4 scoped safety/history, protected image and hold/release, assignment/replay/stale version, evidence-bound sanctions, independent appeal and reputation moderation"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=("A2", "A3", "A4"), action="append")
    choices = set(parser.parse_args().stage or ("A2", "A3", "A4"))
    origin = os.environ["ADMIN_API_TARGET"].rstrip("/")
    url = urlsplit(origin)
    if (
        url.scheme != "https"
        or url.hostname not in {"localhost", "127.0.0.1", "::1"}
        or url.username
        or url.password
        or url.path
        or url.query
        or url.fragment
    ):
        raise RuntimeError(
            "Use an isolated Stage 9 test instance on a loopback HTTPS origin"
        )
    ca = os.environ["ADMIN_API_CA"]
    fixture_path = Path(os.environ["ADMIN_E2E_FIXTURE"])
    if fixture_path.stat().st_mode & 0o077:
        raise RuntimeError("Private fixture must be readable only by its owner")
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    Http(origin, ca).get("/health/ready")

    def auth(actor):
        return Http(origin, ca, fixture["actors"][actor])

    for stage, check in (("A2", test_catalog), ("A3", test_jobs), ("A4", test_support)):
        if stage in choices:
            check(auth, fixture)


if __name__ == "__main__":
    main()
