#!/usr/bin/env python3
"""Create a NEW server env once; never rotate existing secrets or import local test users."""
import argparse
import os
import re
import secrets
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--domain", required=True)
    parser.add_argument("--data-root", default="/srv/hyzmat/data")
    parser.add_argument("--ack-manual-sms-risk", action="store_true")
    args = parser.parse_args()
    if (not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,251}[a-z0-9]", args.domain)
            or args.domain.endswith(".invalid")):
        raise SystemExit("Use your real lowercase domain, without scheme or slash.")
    root = Path(args.data_root)
    if not root.is_absolute() or not re.fullmatch(r"/[A-Za-z0-9_./-]+", str(root)) or ".." in root.parts:
        raise SystemExit("Use a simple absolute data path without shell characters or parent traversal.")
    if not args.ack_manual_sms_risk:
        raise SystemExit("Read SMS_OPERATOR_RU.md; repeat with --ack-manual-sms-risk only after approval.")
    env = Path(__file__).with_name(".env")
    source = env.with_name(".env.example").read_text()
    replacements = {key: secrets.token_hex(32) for key in (
        "HYZMAT_SECRET_KEY", "HYZMAT_ADMIN_MFA_KEY", "HYZMAT_DB_BOOTSTRAP_PASSWORD",
        "HYZMAT_DB_OWNER_PASSWORD", "HYZMAT_DB_APP_PASSWORD", "HYZMAT_REDIS_PASSWORD",
        "HYZMAT_GEOCODER_PASSWORD")}
    replacements.update({"HYZMAT_PUBLIC_HOST": args.domain,
        "HYZMAT_ALLOWED_HOSTS": f"{args.domain},127.0.0.1",
        "HYZMAT_TLS_DIR": str(root / "tls"), "HYZMAT_PRIVATE_HOST_DIR": str(root / "private"),
        "HYZMAT_MANUAL_SMS_ACK_RISK": "true"})
    result = "\n".join(f"{line.split('=', 1)[0]}={replacements[line.split('=', 1)[0]]}"
                       if '=' in line and line.split('=', 1)[0] in replacements else line
                       for line in source.splitlines()) + "\n"
    fd = os.open(env, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as stream:
        stream.write(result)
    print("Created private .env; keep an encrypted offsite copy. No values printed.")
    print("Next: resolve images, build graph/basemap, install TLS and private volume, preflight.")


if __name__ == "__main__":
    main()
