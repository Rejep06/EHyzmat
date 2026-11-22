import asyncio
import json
import os
import ssl
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

mode = sys.argv[1]
base_dir = Path(os.environ["HYZMAT_STAGE9_TEST_ROOT"])
port = os.environ["HYZMAT_STAGE9_PORT"]
tls = ssl.create_default_context(cafile=str(base_dir / "cert.pem"))
base = f"https://localhost:{port}"
socket = f"wss://localhost:{port}/ws/v1/events"


def request(path, *, data=None, headers=None):
    req = Request(
        base + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json"} | (headers or {}),
    )
    try:
        with urlopen(req, context=tls, timeout=4) as response:
            return (
                response.status,
                {k.lower(): v for k, v in response.headers.items()},
                json.load(response),
            )
    except HTTPError as exc:
        return (
            exc.code,
            {k.lower(): v for k, v in exc.headers.items()},
            json.load(exc) if exc.code != 304 else None,
        )


def issue(account):
    phone = f"+99365{account}"
    device = str(uuid4())
    key = str(uuid4())
    payload = {"phone": phone, "device_id": device}
    headers = {"Idempotency-Key": key}
    status, _, challenge = request("/api/v1/auth/otp/request", data=payload, headers=headers)
    assert status == 202
    status, _, replay = request("/api/v1/auth/otp/request", data=payload, headers=headers)
    assert status == 202 and replay == challenge
    box = base_dir / "sms" / f"{challenge['challenge_id']}.json"
    code = json.loads(box.read_text())["message"].split()[-1]
    status, _, session = request(
        "/api/v1/auth/otp/verify",
        data={
            "challenge_id": challenge["challenge_id"],
            "device_id": device,
            "code": code,
        },
    )
    assert status == 200
    return session["access_token"]


def create_event(bearer):
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "hyzmat.settings")
    import django

    django.setup()
    from django.db import transaction

    from hyzmat.accounts.authentication import resolve_mobile_session
    from hyzmat.notifications.events import enqueue_event

    user = resolve_mobile_session(("Bearer " + bearer).encode()).device.user
    with transaction.atomic():
        event = enqueue_event(
            "entitlements.changed",
            entity_id=user.pk,
            entity_version=1,
            recipients=[user.pk],
        )
    return str(event.pk)


async def receive(auth, event_id, after=None, *, other=None):
    query = f"?after={after}" if after else ""
    async with connect(socket + query, ssl=tls, additional_headers=auth, open_timeout=3) as stream:
        event = json.loads(await asyncio.wait_for(stream.recv(), timeout=9))
        assert (
            event["event_id"] == event_id
            and event["type"] == "entitlements.changed"
            and event["payload"] == {}
        )
    if other:
        try:
            async with connect(
                f"{socket}?after={event_id}",
                ssl=tls,
                additional_headers=other,
                open_timeout=3,
            ):
                raise AssertionError("cross-user cursor unexpectedly accepted")
        except InvalidStatus as err:
            assert err.response.status_code == 403


if mode == "initial":
    assert request("/health/live")[0] == 200 and request("/health/ready")[0] == 200
    status, headers, cfg = request("/api/v1/app-config")
    assert (
        status == 200
        and request("/api/v1/app-config", headers={"If-None-Match": headers["etag"]})[0] == 304
    )
    for flag in (
        "platform_subscription_sales_enabled",
        "executor_paid_access_enforced",
        "client_pro_catalog_enabled",
        "executor_pro_catalog_enabled",
        "insurance_new_enrollment_enabled",
        "job_paid_postings_enforced",
        "job_paid_promotions_enabled",
    ):
        assert cfg["feature_flags"][flag] is False
    token, other = issue("123456"), issue("123457")
    auth = {"Authorization": "Bearer " + token}
    alien = {"Authorization": "Bearer " + other}
    first = create_event(token)
    asyncio.run(receive(auth, first, other=alien))
    status, _, inbox = request("/api/v1/notifications", headers=auth)
    assert status == 200 and [e["event_id"] for e in inbox["results"]] == [first]
    status, _, alien_inbox = request("/api/v1/notifications", headers=alien)
    assert status == 200 and alien_inbox["results"] == []
    private = base_dir / "resume.json"
    private.touch(mode=0o600)
    private.write_text(json.dumps({"token": token, "cursor": first}))
    print(
        "TLS certificate trust, HTTPS health/config with ETag, file OTP replay, "
        "permanent worker publication, receiver-only inbox and WSS verified."
    )
else:
    snapshot = json.loads((base_dir / "resume.json").read_text())
    auth = {"Authorization": "Bearer " + snapshot["token"]}
    assert request("/api/v1/me", headers=auth)[0] == 200
    assert (
        request("/api/v1/notifications", headers=auth)[2]["results"][0]["event_id"]
        == snapshot["cursor"]
    )
    second = create_event(snapshot["token"])
    asyncio.run(receive(auth, second, after=snapshot["cursor"]))
    assert (
        request("/api/v1/notifications?after=" + snapshot["cursor"], headers=auth)[2]["results"][0][
            "event_id"
        ]
        == second
    )
    print(
        "Uvicorn and worker restarted; old credentials/history survived, "
        "WSS and REST resumed from prior cursor with new outbox event."
    )
