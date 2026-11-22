#!/usr/bin/env python3
"""Resolve reviewed upstream tags to digests. Digest pinning is NOT a vulnerability scan."""
import argparse
import os
import re
import subprocess
from pathlib import Path

IMAGES = {
    "PYTHON": "python:3.12.14-slim-trixie",
    "UV": "ghcr.io/astral-sh/uv:0.13.5",
    "POSTGIS": "postgis/postgis:17-3.6",
    "REDIS": "redis:7.4.12-alpine3.21",
    "OSRM": "ghcr.io/project-osrm/osrm-backend:latest",
    "NODE": "node:22-bookworm-slim",
    "NGINX": "nginx:stable-alpine",
    "CLAMAV": "clamav/clamav:stable",
    "TILESERVER": "maptiler/tileserver-gl:latest",
    "NOMINATIM": "mediagis/nominatim:5.3",
    "PLANETILER": "openmaptiles/planetiler-openmaptiles:latest",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", type=Path, default=Path(__file__).with_name(".env"))
    args = parser.parse_args()
    lines = args.env.read_text().splitlines()
    values = dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))
    for name, tag in IMAGES.items():
        key = f"HYZMAT_{name}_IMAGE"
        if re.fullmatch(r"[^\s]+@sha256:[a-f0-9]{64}", values.get(key, "")):
            print(f"Keep pinned {name}")
            continue
        source = values.get(key) or tag
        subprocess.run(["docker", "pull", source], check=True)
        digest = subprocess.check_output(["docker", "image", "inspect", source,
                    "--format", "{{index .RepoDigests 0}}"], text=True).strip()
        if not re.fullmatch(r"[^\s]+@sha256:[a-f0-9]{64}", digest):
            raise SystemExit("Image has no registry digest; no changes saved for this image.")
        values[key] = digest
        # Preserve successful pins even if a later external registry is unavailable.
        lines = [f"{key}={digest}" if line.startswith(key + "=") else line for line in lines]
        temp = args.env.with_name(args.env.name + ".new")
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as stream:
            stream.write("\n".join(lines) + "\n")
        temp.replace(args.env)
    print("Pinned images. Scan them and review image licenses BEFORE public launch.")


if __name__ == "__main__":
    main()
