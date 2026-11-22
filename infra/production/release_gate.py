#!/usr/bin/env python3
"""Verify release-bound evidence files; not a certification of their truth or completeness."""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path

REQUIRED = (
    "full_backend_regression", "admin_build_e2e", "security_review", "road_field_acceptance",
    "sms_local_sim_delivery", "private_upload_access_scanning", "mobile_foreground_background_delivery",
    "backup_restore_drill", "load_failure_recovery", "operations_legal_signoff",
)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def validate(manifest, evidence_path, now=None):
    now = now or datetime.now(timezone.utc)
    evidence = json.loads(evidence_path.read_text())
    failures = []
    if evidence.get("release_manifest_sha256") != digest(manifest):
        failures.append("Evidence is not bound to this release manifest")
    for name in REQUIRED:
        check = evidence.get("checks", {}).get(name, {})
        if check.get("status") != "PASS":
            failures.append(f"{name}: not PASS")
            continue
        try:
            when = datetime.fromisoformat(check.get("reviewed_at", "").replace("Z", "+00:00"))
            if when.tzinfo is None or not now - timedelta(days=30) <= when <= now:
                raise ValueError
            if not isinstance(check.get("reviewer"), str) or len(check["reviewer"].strip()) < 3:
                raise ValueError
            relative = Path(check["evidence_file"])
            if relative.is_absolute() or ".." in relative.parts:
                raise ValueError
            file = (evidence_path.parent / relative).resolve()
            file.relative_to(evidence_path.parent.resolve())
            if file.stat().st_size < 20 or check.get("sha256") != digest(file):
                raise ValueError
        except (OSError, ValueError, KeyError, TypeError):
            failures.append(f"{name}: missing, stale or invalid evidence file/reviewer/hash/date")
    return failures


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--evidence", required=True, type=Path)
    args = parser.parse_args()
    try:
        failures = validate(args.manifest, args.evidence)
    except (OSError, ValueError, TypeError):
        failures = ["Release manifest or evidence JSON could not be read"]
    for item in failures:
        print("BLOCKED:", item)
    if failures:
        return 1
    print("Evidence files are present and bound to this manifest. Release authority must review the actual reports; this script cannot certify them.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
