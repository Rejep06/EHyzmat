"""Change time or scope of dedicated synthetic records between real HTTP requests."""

import ipaddress
import json
import os
import sys
import time
from datetime import timedelta
from pathlib import Path
from uuid import UUID

from django.conf import settings
from django.contrib.sessions.models import Session
from django.db import connection
from django.utils import timezone
from hyzmat.access_control.authentication import ADMIN_SESSION
from hyzmat.access_control.models import RoleGrant
from hyzmat.jobs.moderation_models import ApplicationExport, ApplicationExportStatus


def main():
    host = connection.settings_dict["HOST"]
    loopback = not host or host.startswith("/") or host == "localhost"
    if not loopback:
        try:
            loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = False
    name = connection.settings_dict["NAME"]
    if (
        settings.ENVIRONMENT != "test"
        or not loopback
        or not name.startswith(
            ("hyzmat_admin_a1_", "hyzmat_admin_e2e_", "hyzmat_handoff_")
        )
    ):
        raise RuntimeError(
            "Browser test control requires an isolated local test database."
        )

    data = json.load(sys.stdin)
    actor_id = str(UUID(data["actor_id"]))
    action = data["action"]

    if action in {"expire_session", "expire_mfa"}:
        session = Session.objects.get(pk=data["session_id"])
        state = session.get_decoded()
        admin = state[ADMIN_SESSION]
        if admin["user_id"] != actor_id:
            raise RuntimeError("Session actor does not match the test fixture.")
        now = int(time.time())
        if action == "expire_session":
            admin["last_seen_at"] = now - settings.ADMIN_IDLE_TIMEOUT_SECONDS - 10
        else:
            admin["reauthenticated_at"] = now - settings.ADMIN_RECENT_MFA_SECONDS - 10
        session.session_data = Session.get_session_store_class()().encode(state)
        session.save(update_fields=["session_data"])
    elif action in {"revoke_scope", "restore_scope"}:
        grant_ids = {UUID(value) for value in data["grant_ids"]}
        grants = RoleGrant.objects.filter(pk__in=grant_ids, user_id=actor_id)
        if not grant_ids or grants.count() != len(grant_ids):
            raise RuntimeError("Scope grants do not match the test fixture actor.")
        grants.update(revoked_at=timezone.now() if action == "revoke_scope" else None)
    elif action == "expire_job_export":
        fixture_path = (
            os.getenv("HYZMAT_E2E_FIXTURE") or os.environ["ADMIN_E2E_FIXTURE"]
        )
        private_fixture = json.loads(Path(fixture_path).read_text(encoding="utf-8"))
        if actor_id != private_fixture["actors"]["jobs_exporter"]["id"]:
            raise RuntimeError(
                "Export actor must match the dedicated synthetic fixture."
            )
        row = ApplicationExport.objects.filter(
            pk=UUID(data["export_id"]),
            actor_id=actor_id,
            region_id=UUID(private_fixture["regions"]["visible"]),
            status=ApplicationExportStatus.READY,
        )
        if row.update(expires_at=timezone.now() - timedelta(seconds=1)) != 1:
            raise RuntimeError("Expected one ready export owned by the fixture actor.")
    else:
        raise RuntimeError("Unknown test operation.")


main()
