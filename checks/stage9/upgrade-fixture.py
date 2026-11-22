# Django model imports below require initialization of the selected isolated settings.
# ruff: noqa: E402
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "hyzmat.settings")

import django

django.setup()

from django.db import connection
from django.test import Client
from django.utils import timezone
from rest_framework.test import APIClient

from hyzmat.appointments.tests.test_booking import AppointmentBookingTests
from hyzmat.catalog.models import AssignmentMode, Workflow
from hyzmat.communications.services import send_message
from hyzmat.delivery.policy_models import DeliveryPolicy
from hyzmat.executors.tests.test_verification import png_upload
from hyzmat.jobs.tests.test_applications import JOBS, JobApplicationTests
from hyzmat.notifications.events import publish_pending
from hyzmat.orders import commands
from hyzmat.orders.models import Order, OrderStatus
from hyzmat.orders.tests.test_commands import OrderCommandTests

mode = sys.argv[1]
run = Path(os.environ["HYZMAT_STAGE9_TEST_ROOT"])
saved = run / "scenario.json"
expected = run / "tables.json"


def post(client, path, data, **headers):
    return client.post(path, data, format="json", headers=headers)


def api(user):
    result = APIClient()
    result.force_authenticate(user)
    return result


def body(response):
    assert response.status_code < 300, (response.status_code, response.data)
    return response.data


def file_digest(client, url):
    response = client.get(url)
    assert response.status_code == 200, (response.status_code, response.content)
    return hashlib.sha256(b"".join(response.streaming_content)).hexdigest()


def project(prior=None):
    with connection.cursor() as cursor:
        if prior is None:
            cursor.execute(
                """
                SELECT table_name, array_agg(column_name::text ORDER BY ordinal_position)
                FROM information_schema.columns
                JOIN information_schema.tables USING (table_catalog, table_schema, table_name)
                WHERE table_type = 'BASE TABLE' AND table_schema = 'public'
                GROUP BY table_name ORDER BY table_name
                """
            )
            columns = dict(cursor.fetchall())
        else:
            columns = {table: entry["columns"] for table, entry in prior.items()}
        result = {}
        for table, names in columns.items():
            if table == "django_migrations":
                continue
            quote = connection.ops.quote_name
            fields = ", ".join(map(quote, names))
            relation = f"public.{quote(table)}"
            subset = f"SELECT {fields} FROM {relation}"
            if prior is not None and table in (
                "django_content_type",
                "auth_permission",
                "access_control_permission",
                "access_control_rolegrant_permissions",
            ):
                keys = prior[table]["keys"]
                field = "code" if table == "access_control_permission" else "id"
                subset += f" WHERE {quote(field)}::text = ANY(%s)"
                arguments = [keys]
            else:
                arguments = []
            cursor.execute(
                f"SELECT row_to_json(s)::text FROM ({subset}) s ORDER BY row_to_json(s)::text",
                arguments,
            )
            records = [row[0] for row in cursor.fetchall()]
            record_hash = hashlib.sha256(("\n".join(records)).encode()).hexdigest()
            value = {"columns": names, "digest": record_hash, "count": len(records)}
            if table in (
                "django_content_type",
                "auth_permission",
                "access_control_permission",
                "access_control_rolegrant_permissions",
            ):
                field = "code" if table == "access_control_permission" else "id"
                value["keys"] = [str(json.loads(row)[field]) for row in records]
            result[table] = value
    return result


def stage_seed():
    fixture = OrderCommandTests()
    fixture.setUp()
    taxi_service = fixture.taxi_service()
    taxi = fixture.publish_taxi(taxi_service, mode=AssignmentMode.DIRECT)
    assert fixture.accept(taxi, fixture.first, "stage9-taxi-accept").order_id == taxi.pk
    taxi.refresh_from_db()
    assert taxi.workflow == Workflow.TAXI and taxi.status == OrderStatus.ASSIGNED

    category = fixture.category("upgrade-courier", workflow=Workflow.DELIVERY)
    fixture.approve(fixture.second_profile, category)
    DeliveryPolicy.objects.create(
        category=category,
        version=1,
        allowed_content_codes=["test-parcel"],
        max_weight_grams=5000,
        max_length_cm=50,
        max_width_cm=50,
        max_height_cm=50,
        max_declared_value_minor=100000,
        legal_reference="Synthetic restore fixture",
        created_by=fixture.customer,
        approved_by=fixture.first,
        approved_at=timezone.now(),
        approval_key=uuid4(),
        approval_reason="Synthetic restore fixture",
        approval_category_version=category.version,
    )
    draft = fixture.draft(
        "stage9-delivery-draft",
        category=category,
        workflow=Workflow.DELIVERY,
        detail={
            "pickup": {"address": "Test pickup"},
            "dropoff": {"address": "Test dropoff"},
            "sender": {"phone": fixture.customer.phone},
            "recipient": {"phone": "+99363123456"},
            "recipient_contact_acknowledged": True,
            "parcel": {
                "content_code": "test-parcel",
                "description": "Synthetic parcel",
                "weight_grams": 500,
                "length_cm": 10,
                "width_cm": 10,
                "height_cm": 10,
            },
        },
        terms={"amount_minor": 1800, "payer": "SENDER"},
    )
    commands.publish(
        draft.order_id,
        actor=fixture.customer,
        expected_version=draft.status_version,
        idempotency_key="stage9-delivery-publish",
        executor_profile_id=fixture.second_profile.pk,
    )
    delivery = Order.objects.get(pk=draft.order_id)
    assert (
        fixture.accept(delivery, fixture.second, "stage9-delivery-accept").order_id == delivery.pk
    )
    delivery.refresh_from_db()
    from hyzmat.communications.models import Conversation

    conversation = Conversation.objects.get(assignment__order=delivery)
    chat_message, _ = send_message(
        fixture.customer,
        conversation.pk,
        client_message_id=uuid4(),
        text="Synthetic protected chat",
    )

    visit = AppointmentBookingTests()
    visit.setUp()
    booked = visit.place(key="stage9-booking-original")

    job = JobApplicationTests()
    job.create_fixtures()
    job.setUp()
    from django.core.files.uploadedfile import SimpleUploadedFile

    cv = job.candidate_api.post(
        f"{JOBS}/resumes/me/files",
        {"file": SimpleUploadedFile("cv.txt", b"Synthetic resume\n", content_type="text/plain")},
        format="multipart",
    )
    assert cv.status_code == 201
    replacement = job.candidate_api.put(
        f"{JOBS}/resumes/me",
        {"summary": "Synthetic resume", "skills": ["Python"], "file_id": cv.data["id"]},
        format="json",
        headers={"If-Match": '"1"', "Idempotency-Key": str(uuid4())},
    )
    body(replacement)
    app_key = uuid4()
    application = body(job.apply(key=app_key, resume_version=2))
    cv_path = f"{JOBS}/applications/{application['object_id']}/resume/file"
    cv_hash = file_digest(job.employer_api, cv_path)
    assert job.outsider_api.get(cv_path).status_code == 404

    owner = api(fixture.first)
    kyc_root = "/api/v1/executor/me/verification"
    case_id = body(post(owner, kyc_root, {"service_id": None}))["id"]
    uploaded = owner.post(
        f"{kyc_root}/{case_id}/documents", {"file": png_upload()}, format="multipart"
    )
    doc = body(uploaded)
    kyc_path = f"{kyc_root}/{case_id}/documents/{doc['id']}/content"
    kyc_hash = file_digest(owner, kyc_path)
    assert api(fixture.second).get(kyc_path).status_code == 404

    publish_pending()
    payload = {
        "customer_id": str(fixture.customer.pk),
        "executor_id": str(fixture.first.pk),
        "driver_id": str(fixture.second.pk),
        "taxi_id": str(taxi.pk),
        "delivery_id": str(delivery.pk),
        "booking_id": str(booked.pk),
        "booking_actor_id": str(visit.customer.pk),
        "conversation_id": str(conversation.pk),
        "message_id": str(chat_message.pk),
        "job_owner_id": str(job.owner.pk),
        "job_candidate_id": str(job.candidate.pk),
        "job_alien_id": str(job.outsider.pk),
        "application_id": str(application["object_id"]),
        "apply_path": job.apply_url,
        "application_key": str(app_key),
        "cv_path": cv_path,
        "cv_hash": cv_hash,
        "kyc_path": kyc_path,
        "kyc_hash": kyc_hash,
    }
    saved.write_text(json.dumps(payload))
    baseline = project()
    expected.write_text(json.dumps(baseline))
    print(
        "Seeded active delivery, active taxi, booked appointment, vacancy/application, "
        f"chat, KYC and CV across {len(baseline)} old relation projections."
    )


def verify():
    from django.contrib.auth import get_user_model

    s = json.loads(saved.read_text())
    users = get_user_model().objects
    customer = api(users.get(pk=s["customer_id"]))
    driver = api(users.get(pk=s["driver_id"]))
    owner = api(users.get(pk=s["executor_id"]))
    booking_actor = api(users.get(pk=s["booking_actor_id"]))
    job_owner = api(users.get(pk=s["job_owner_id"]))
    job_candidate = api(users.get(pk=s["job_candidate_id"]))
    job_alien = api(users.get(pk=s["job_alien_id"]))
    assert customer.get(f"/api/v1/orders/{s['taxi_id']}").status_code == 200
    assert driver.get(f"/api/v1/orders/{s['delivery_id']}").data["status"] == "ASSIGNED"
    assert (
        booking_actor.get(f"/api/v1/appointments/{s['booking_id']}").data["status"] == "CONFIRMED"
    )
    assert s["message_id"] in [
        str(x["id"])
        for x in customer.get(f"/api/v1/conversations/{s['conversation_id']}/messages").data[
            "results"
        ]
    ]
    assert owner.get(f"/api/v1/conversations/{s['conversation_id']}/messages").status_code == 404
    assert file_digest(owner, s["kyc_path"]) == s["kyc_hash"]
    assert driver.get(s["kyc_path"]).status_code == 404
    assert file_digest(job_owner, s["cv_path"]) == s["cv_hash"]
    assert job_alien.get(s["cv_path"]).status_code == 404
    replay = post(
        job_candidate,
        s["apply_path"],
        {"resume_version": 2, "cover_letter": "Мой отклик"},
        **{"Idempotency-Key": s["application_key"]},
    )
    assert str(body(replay)["object_id"]) == s["application_id"]
    events = customer.get("/api/v1/notifications").data["results"]
    assert len(events) > 1
    print(
        "Live business projections, identity scopes, byte-exact KYC/CV, "
        "original job command replay and inbox pass."
    )


if mode == "seed":
    stage_seed()
elif mode == "before":
    r = Client().get("/health/ready")
    assert r.status_code == 503, r.status_code
    print("New API readiness before migrations: 503")
elif mode == "compare":
    b = json.loads(expected.read_text())
    current = project(b)
    diff = [k for k, v in current.items() if b[k] != v]
    assert not diff, diff
    assert Client().get("/health/ready").status_code == 200
    print(
        f"All {len(b)} old projections match, including original rows in metadata. "
        "New API readiness: 200"
    )
    verify()
elif mode == "stage9-snapshot":
    (run / "stage9-tables.json").write_text(json.dumps(project()))
elif mode == "stage9-restore":
    b = json.loads((run / "stage9-tables.json").read_text())
    current = project(b)
    diff = [k for k, v in current.items() if b[k] != v]
    assert not diff, diff
    assert Client().get("/health/ready").status_code == 200
    verify()
    print(f"All {len(b)} restored database relation projections match.")
else:
    raise ValueError(mode)
