#!/usr/bin/env python3
"""Verify and package the frozen Stage 8 frontend handoff."""

import argparse
import hashlib
import json
import re
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import yaml
from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIGEST = "2383f27a259ccdf91595c8cdc9f57cf2cac773f4bdce1d8ec0253439d9f20a1b"
BUNDLE_DIR = "Hyzmat_Frontend_Handoff"
CONTRACTS = (
    "openapi.yaml",
    "events.json",
    "vocabulary.json",
    "call-signals.json",
    "CHANGELOG.md",
)
HTTP_EXAMPLES = {
    "otp-request.request.json": ("/api/v1/auth/otp/request", "post", None),
    "create-home-order.request.json": ("/api/v1/orders", "post", None),
    "create-home-order.response.json": ("/api/v1/orders", "post", "201"),
    "error-stale-version.response.json": (
        "/api/v1/orders/{order_id}/publish",
        "post",
        "412",
    ),
}
DOC_NAMES = (
    "FRONTEND_HANDOFF",
    "AUTH_AND_SECURITY",
    "CAPABILITIES_AND_SCOPES",
    "COMMANDS_AND_ERRORS",
    "REALTIME_AND_CALLS",
    "FILES_AND_PRIVACY",
    "FEATURE_STATUS",
    "LOCAL_RUN",
    "TEST_DATA",
    "INTEGRATION_GAPS",
    "API_CHANGE_REQUESTS",
    "VALIDATION",
)
ALLOWED_PATHS = (
    {"README.md", "MANIFEST.json"}
    | {f"contracts/{name}" for name in CONTRACTS}
    | {f"docs/{name}.md" for name in DOC_NAMES}
    | {f"examples/http/{name}" for name in (*HTTP_EXAMPLES, "README.md")}
    | {
        "examples/events/order-published.json",
        "examples/events/call-updated.json",
        "examples/events/call-signal-ack.json",
        "scripts/seed.py",
        "scripts/smoke.py",
        "scripts/pack.py",
    }
)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def validate_http(openapi):
    for filename, (path, method, status) in HTTP_EXAMPLES.items():
        instance = json.loads((ROOT / "examples/http" / filename).read_text(encoding="utf-8"))
        operation = openapi["paths"][path][method]
        content_owner = operation["responses"][status] if status else operation["requestBody"]
        schema = content_owner["content"]["application/json"]["schema"]
        validator = Draft202012Validator(
            {**schema, "components": openapi["components"]},
            format_checker=FormatChecker(),
        )
        validator.validate(instance)


def validate_events():
    for filename in ("events.json", "call-signals.json"):
        schema = json.loads((ROOT / "contracts" / filename).read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema, format_checker=FormatChecker())
        for path in sorted((ROOT / "examples/events").glob("*.json")):
            if path.name.startswith("call-signal-") == (filename == "call-signals.json"):
                validator.validate(json.loads(path.read_text(encoding="utf-8")))


def validate_markdown_links():
    for name in sorted(ALLOWED_PATHS):
        if not name.endswith(".md"):
            continue
        path = ROOT / name
        for target in re.findall(r"\]\(([^)]+)\)", path.read_text(encoding="utf-8")):
            relative = target.split("#", 1)[0]
            if relative and "://" not in relative:
                destination = (path.parent / relative).resolve()
                if not destination.is_relative_to(ROOT) or not destination.is_file():
                    raise ValueError(f"{name}: missing in-bundle link {target}")


def pack(source, output):
    source_data = source.read_bytes()
    if sha256(source_data) != SOURCE_DIGEST:
        raise ValueError("Stage 8 source archive SHA-256 mismatch")
    with ZipFile(source) as baseline:
        for name in CONTRACTS:
            path = f"contracts/{name}"
            if (ROOT / path).read_bytes() != baseline.read(path):
                raise ValueError(f"Contract differs from frozen source: {path}")
    openapi = yaml.safe_load((ROOT / "contracts/openapi.yaml").read_text(encoding="utf-8"))
    routes = openapi["paths"]
    if openapi["info"]["version"] != "0.9.0" or len(routes) != 263:
        raise ValueError("Unexpected OpenAPI version or path count")
    validate_http(openapi)
    validate_events()
    paths = sorted(ALLOWED_PATHS - {"MANIFEST.json"})
    content = {name: (ROOT / name).read_bytes() for name in paths}
    manifest = {
        "handoff_version": "0.9.0-stage8",
        "api_version": openapi["info"]["version"],
        "source_archive": "Hyzmat_Backend_Stage_8.zip",
        "source_archive_sha256": SOURCE_DIGEST,
        "contract_verified_at": "2026-11-13T21:35:00Z",
        "contract_verified_command": (
            "cd backend && uv run --no-sync python manage.py export_openapi --check"
        ),
        "files": [{"path": name, "sha256": sha256(content[name])} for name in paths],
    }
    manifest_path = ROOT / "MANIFEST.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    validate_markdown_links()
    content["MANIFEST.json"] = manifest_path.read_bytes()
    with ZipFile(output, "w", compression=ZIP_DEFLATED, compresslevel=9) as bundle:
        for name, data in sorted(content.items()):
            member = ZipInfo(f"{BUNDLE_DIR}/{name}", date_time=(2026, 11, 14, 0, 0, 0))
            member.create_system = 3
            member.external_attr = 0o100644 << 16
            member.compress_type = ZIP_DEFLATED
            bundle.writestr(member, data)
    print(f"PASS {len(content)} files; SHA-256 {sha256(output.read_bytes())}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    pack(args.source, args.output)


if __name__ == "__main__":
    main()
