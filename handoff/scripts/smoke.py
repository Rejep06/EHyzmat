#!/usr/bin/env python3
"""Exercise local file OTP, a real order command and mobile WebSocket inbox."""

import argparse
import asyncio
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

from websockets.asyncio.client import connect


def options():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--seed", type=Path, required=True, help="Synthetic ID file")
    parser.add_argument("--sms-dir", type=Path, required=True, help="Private test SMS directory")
    args = parser.parse_args()
    url = urlsplit(args.base)
    if (
        url.scheme not in {"http", "https"}
        or url.hostname not in {"localhost", "127.0.0.1", "::1"}
        or url.username
        or url.password
        or url.query
        or url.fragment
        or url.path.rstrip("/")
    ):
        parser.error("--base must be a local loopback HTTP(S) origin without credentials")
    args.base = args.base.rstrip("/")
    return args


def request(base, path, *, method="GET", data=None, headers=None, expected=200):
    supplied = dict(headers or {})
    payload = None
    if data is not None:
        payload = json.dumps(data).encode()
        supplied["Content-Type"] = "application/json"
    try:
        response = urlopen(
            Request(base + path, data=payload, headers=supplied, method=method),
            timeout=8,
        )
    except HTTPError as error:
        response = error
    with response:
        raw = response.read()
        if response.status != expected:
            raise RuntimeError(f"{method} {path}: expected {expected}, observed {response.status}")
        return json.loads(raw) if raw else None, response.headers


def authenticate(base, phone, sms_dir):
    device = str(uuid4())
    challenge, _ = request(
        base,
        "/api/v1/auth/otp/request",
        method="POST",
        data={"phone": phone, "device_id": device},
        headers={"Idempotency-Key": str(uuid4())},
        expected=202,
    )
    mailbox_file = sms_dir / f"{challenge['challenge_id']}.json"
    message = json.loads(mailbox_file.read_text(encoding="utf-8"))["message"]
    code = message.rsplit(" ", 1)[-1]
    try:
        session, _ = request(
            base,
            "/api/v1/auth/otp/verify",
            method="POST",
            data={
                "challenge_id": challenge["challenge_id"],
                "device_id": device,
                "code": code,
            },
        )
    finally:
        mailbox_file.unlink(missing_ok=True)
    return {"Authorization": f"Bearer {session['access_token']}"}


async def receive_event(ws_base, auth, order_id):
    async with connect(ws_base + "/ws/v1/events", additional_headers=auth, open_timeout=5) as ws:
        async with asyncio.timeout(20):
            while True:
                item = json.loads(await ws.recv())
                if item["type"] == "order.published" and item["entity_id"] == order_id:
                    return item


def main():
    args = options()
    seed = json.loads(args.seed.read_text(encoding="utf-8"))
    base = args.base
    request(base, "/health/live")
    request(base, "/health/ready")
    config, headers = request(base, "/api/v1/app-config")
    assert config["features"]["mobile_otp"]
    assert not config["feature_flags"]["platform_subscription_sales_enabled"]
    assert not config["feature_flags"]["insurance_new_enrollment_enabled"]
    request(
        base,
        "/api/v1/app-config",
        headers={"If-None-Match": headers["ETag"]},
        expected=304,
    )
    auth = authenticate(base, seed["phones"]["customer"], args.sms_dir)
    request(base, "/api/v1/me", headers=auth)
    # All seeded workflow families must be usable from their public catalog.
    request(base, "/api/v1/regions")
    request(base, "/api/v1/cities")
    categories, _ = request(base, f"/api/v1/categories?city_id={seed['city']}")
    assert set(seed["categories"].values()) <= {item["id"] for item in categories["results"]}
    request(base, f"/api/v1/categories/{seed['categories']['DELIVERY']}/delivery-policy")
    services, _ = request(base, f"/api/v1/appointment-services?city_id={seed['city']}")
    assert seed["appointment_service"] in {item["id"] for item in services["results"]}
    request(base, f"/api/v1/jobs/vacancies/{seed['vacancy']}")
    created, response_headers = request(
        base,
        "/api/v1/orders",
        method="POST",
        expected=201,
        data={
            "category_id": seed["categories"]["HOME_SERVICE"],
            "city_id": seed["city"],
            "assignment_mode": "DIRECT",
            "pricing_model": "FIXED",
            "detail": {
                "description": "Синтетический заказ",
                "address": "Тестовый адрес",
            },
            "terms": {"amount_minor": 1800},
        },
        headers={**auth, "Idempotency-Key": str(uuid4())},
    )
    order_id = created["order_id"]
    publish_url = f"/api/v1/orders/{order_id}/publish"
    publish_headers = {
        **auth,
        "Idempotency-Key": str(uuid4()),
        "If-Match": response_headers["ETag"],
    }
    body = {"executor_profile_id": seed["executor_profile"]}
    published, _ = request(base, publish_url, method="POST", data=body, headers=publish_headers)
    replay, _ = request(base, publish_url, method="POST", data=body, headers=publish_headers)
    assert replay["replayed"] and replay["status_version"] == published["status_version"]
    ws_base = base.replace("https://", "wss://").replace("http://", "ws://")
    event = asyncio.run(receive_event(ws_base, auth, order_id))
    inbox, _ = request(base, "/api/v1/notifications", headers=auth)
    assert event["event_id"] in {item["event_id"] for item in inbox["results"]}
    request(base, "/api/v1/auth/logout", method="POST", headers=auth, expected=204)
    print(
        "PASS health, free flags and ETag, all five catalogs, file OTP, "
        "order replay, worker inbox and WebSocket"
    )


if __name__ == "__main__":
    main()
