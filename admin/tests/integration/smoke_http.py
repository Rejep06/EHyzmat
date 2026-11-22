"""Run A1 auth, review and activation against an isolated real HTTPS Stage 9 API."""

import http.cookiejar
import json
import os
import re
import ssl
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import (
    HTTPCookieProcessor,
    HTTPSHandler,
    ProxyHandler,
    Request,
    build_opener,
)
from uuid import uuid4

import pyotp

base = os.environ["ADMIN_API_TARGET"].rstrip("/")
origin = urlsplit(base)
if (
    origin.scheme != "https"
    or origin.hostname not in {"localhost", "127.0.0.1", "::1"}
    or origin.username
    or origin.password
    or origin.path
    or origin.query
    or origin.fragment
):
    raise RuntimeError("Run this test against an isolated loopback HTTPS backend")
private = json.loads(Path(os.environ["ADMIN_E2E_FIXTURE"]).read_text(encoding="utf-8"))

cookies = http.cookiejar.CookieJar()
ctx = ssl.create_default_context(cafile=os.environ["ADMIN_API_CA"])
http = build_opener(
    ProxyHandler({}), HTTPSHandler(context=ctx), HTTPCookieProcessor(cookies)
)


def api(method, path, body=None, *, status=200, headers=None, binary=False):
    values = dict(headers or {})
    if body is not None:
        body = json.dumps(body).encode()
        values.update({"Content-Type": "application/json", "Origin": base})
    try:
        response = http.open(
            Request(base + path, body, method=method, headers=values), timeout=8
        )
    except HTTPError as error:
        response = error
    with response:
        payload = response.read()
        assert response.status == status, (method, path, status, response.status)
        assert response.headers.get("X-Request-ID")
        return (
            payload if binary else (json.loads(payload) if payload else None)
        ), response.headers


worker = private["executors"]["http_smoke"]
actor = private["actors"]["http_smoke"]
auth = "/api/v1/admin/auth"
queue = "/api/v1/admin/executor-verification"
mobile = "/api/v1/executor/me"

api("GET", f"{auth}/me", status=401)
csrf, csrf_headers = api("GET", f"{auth}/csrf")
assert all(
    token in csrf_headers["Set-Cookie"]
    for token in ("HttpOnly", "Secure", "SameSite=Strict")
)
login = {
    "phone": actor["phone"],
    "password": actor["password"],
    "totp": pyotp.TOTP(actor["totp_secret"]).now(),
}
denied, _ = api("POST", f"{auth}/login", login, status=403)
assert denied["error"]["code"] == "CSRF_FAILED"
generator = pyotp.TOTP(actor["totp_secret"])
time_step = int(time.time()) // generator.interval
valid_codes = {
    generator.generate_otp(time_step + offset) for offset in (-2, -1, 0, 1, 2)
}
invalid_code = next(
    f"{digit:06d}" for digit in range(10) if f"{digit:06d}" not in valid_codes
)
wrong, _ = api(
    "POST",
    f"{auth}/login",
    {**login, "totp": invalid_code},
    status=401,
    headers={"X-CSRFToken": csrf["csrf_token"]},
)
assert wrong["error"]["code"] == "ADMIN_LOGIN_INVALID"
login["totp"] = pyotp.TOTP(actor["totp_secret"]).now()
signed_in, login_headers = api(
    "POST", f"{auth}/login", login, headers={"X-CSRFToken": csrf["csrf_token"]}
)
session = next(
    cookie
    for cookie in login_headers.get_all("Set-Cookie")
    if "hyzmat_admin_session=" in cookie
)
assert all(token in session for token in ("HttpOnly", "Secure", "SameSite=Strict"))
admin_headers = {"X-CSRFToken": signed_in["csrf_token"]}
me, _ = api("GET", f"{auth}/me")
assert me["id"] == actor["id"]
print(
    "PASS unauthenticated route rejection, CSRF rejection, wrong TOTP, real MFA cookie session"
)

listing, _ = api("GET", f"{queue}?state=SUBMITTED")
visible_ids = {item["id"] for item in listing["results"]}
assert worker["category"]["id"] in visible_ids
for label in ("other_region", "other_category"):
    case = private["executors"][label]["category"]
    assert case["id"] not in visible_ids
    api("GET", f"{queue}/{case['id']}", status=404)
    api(
        "POST",
        f"{queue}/{case['id']}/documents/{case['document_id']}/content",
        {"reason": "Isolated authorized test"},
        status=404,
        headers=admin_headers,
    )
print("PASS scoped listing, foreign region/category detail and file rejection")

installation = str(uuid4())
challenge, _ = api(
    "POST",
    "/api/v1/auth/otp/request",
    {"phone": worker["phone"], "device_id": installation},
    status=202,
    headers={"Idempotency-Key": str(uuid4())},
)
mail_file = Path(private["sms_directory"]) / f"{challenge['challenge_id']}.json"
for _ in range(10):
    if mail_file.exists():
        break
    time.sleep(0.05)
try:
    message = json.loads(mail_file.read_text())["message"]
    code = re.search(r"[0-9]{6}$", message).group()
    signed_mobile, _ = api(
        "POST",
        "/api/v1/auth/otp/verify",
        {
            "device_id": installation,
            "challenge_id": challenge["challenge_id"],
            "code": code,
            "locale": "ru",
        },
    )
finally:
    mail_file.unlink(missing_ok=True)
mobile_headers = {"Authorization": f"Bearer {signed_mobile['access_token']}"}
service_before, _ = api("GET", f"{mobile}/services", headers=mobile_headers)
assert (
    service_before["results"][0]["id"] == worker["service_id"]
    and not service_before["results"][0]["eligible"]
)
print("PASS real file OTP, Redis rate counter and initial mobile eligibility false")

for domain in ("identity", "category"):
    case = worker[domain]
    case_path = f"{queue}/{case['id']}"
    mobile_case = f"{mobile}/verification/{case['id']}"
    _, details = api("GET", case_path)
    png, png_headers = api(
        "POST",
        f"{case_path}/documents/{case['document_id']}/content",
        {"reason": "Isolated synthetic proof review"},
        headers=admin_headers,
        binary=True,
    )
    assert png.startswith(bytes.fromhex("89504e470d0a1a0a"))
    assert "attachment" in png_headers["Content-Disposition"]
    assert "no-store" in png_headers["Cache-Control"]
    start_key = str(uuid4())
    start_headers = {
        **admin_headers,
        "If-Match": details["ETag"],
        "Idempotency-Key": start_key,
    }
    started, started_response_headers = api(
        "POST", case_path + "/start", {}, headers=start_headers
    )
    assert started["state"] == "UNDER_REVIEW"
    replayed, _ = api("POST", case_path + "/start", {}, headers=start_headers)
    assert replayed == started
    conflict, _ = api(
        "POST",
        case_path + "/start",
        {},
        status=409,
        headers={**start_headers, "If-Match": started_response_headers["ETag"]},
    )
    assert conflict["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    error, _ = api(
        "POST",
        case_path + "/start",
        {},
        status=412,
        headers={**start_headers, "Idempotency-Key": str(uuid4())},
    )
    assert error["error"]["code"] == "STALE_VERSION"
    approved, _ = api(
        "POST",
        case_path + "/decision",
        {
            "decision": "APPROVED",
            "reason": "Isolated synthetic proof verified",
            "proofs": [{"document_id": case["document_id"], "valid_until": None}],
        },
        headers={
            **admin_headers,
            "If-Match": started_response_headers["ETag"],
            "Idempotency-Key": str(uuid4()),
        },
    )
    assert approved["state"] == "APPROVED"
    mobile_state, _ = api("GET", mobile_case, headers=mobile_headers)
    assert mobile_state["state"] == "APPROVED"
print(
    "PASS private PNG POST, identity/category review, replay, idempotency conflict, stale version and mobile approval"
)

approved_service, _ = api("GET", f"{mobile}/services", headers=mobile_headers)
service = next(
    item for item in approved_service["results"] if item["id"] == worker["service_id"]
)
assert service["approved_case_id"] == worker["category"]["id"]
activated, _ = api(
    "PUT",
    f"{mobile}/services/{service['id']}/activation",
    {"is_active": True},
    headers=mobile_headers,
)
assert activated["is_active"] and activated["eligible"]
api("POST", f"{auth}/logout", {}, status=204, headers=admin_headers)
api("GET", f"{auth}/me", status=401)
api("POST", "/api/v1/auth/logout", {}, status=204, headers=mobile_headers)
print(
    "PASS approved service visible to executor, executor activates with eligible=true, administrative logout invalidates session"
)

# Exercise the same isolated staff account after its successful review and logout.
# Three previous requests used the rate-limited endpoint: wrong TOTP, valid MFA,
# and missing CSRF. Only the first two pass to the Redis attempt counter.
retry_csrf, _ = api("GET", f"{auth}/csrf")
for _ in range(8):
    api(
        "POST",
        f"{auth}/login",
        {**login, "password": "invalid-isolated-test-password"},
        status=401,
        headers={"X-CSRFToken": retry_csrf["csrf_token"]},
    )
limit, _ = api(
    "POST",
    f"{auth}/login",
    {**login, "password": "invalid-isolated-test-password"},
    status=429,
    headers={"X-CSRFToken": retry_csrf["csrf_token"]},
)
assert limit["error"]["code"] == "RATE_LIMITED"
print("PASS repeated invalid MFA logins are rate-limited by Redis")
