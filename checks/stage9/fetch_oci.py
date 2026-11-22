from __future__ import annotations

import hashlib
import json
import pathlib
import sys
import tarfile
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ACCEPT = (
    ",".join(
        f"application/{x}+json"
        for x in (
            "vnd.oci.image.index.v1",
            "vnd.oci.image.manifest.v1",
        )
    )
    + ",application/vnd.docker.distribution.manifest.list.v2+json"
    + ",application/vnd.docker.distribution.manifest.v2+json"
)
PINNED_IMAGES = {
    "postgis/postgis": "sha256:1ac10b2551ba84ae05db8e7da477afcd0a3fede99bcb7705da2ee157390cb095",
    "library/redis": "sha256:c5d34a98396a4775e223c74e929162c35c5a2182901ba26b50ade939941ce14b",
}


def verified_open(url, expected, accept=""):
    for attempt in range(4):
        try:
            headers = {"Accept": accept, "Authorization": "Bearer " + token}
            with (
                urlopen(Request(url, headers=headers), timeout=90) as response,
                ExitStack() as stack,
            ):
                result = stack.enter_context(tempfile.SpooledTemporaryFile(max_size=1024 * 1024))
                digest = hashlib.sha256()
                while chunk := response.read(1024 * 1024):
                    result.write(chunk)
                    digest.update(chunk)
                if "sha256:" + digest.hexdigest() != expected:
                    raise ValueError(f"OCI digest mismatch for {expected}")
                result.seek(0)
                stack.pop_all()
                return result
        except (OSError, HTTPError) as exc:
            if attempt == 3:
                raise
            print(
                attempt,
                expected,
                type(exc).__name__,
                getattr(exc, "code", ""),
                flush=True,
            )


repo, digest, dest = sys.argv[1:]
if PINNED_IMAGES.get(repo) != digest:
    raise SystemExit("Only the pinned PostGIS and Redis images are supported.")
dest = pathlib.Path(dest)
if not dest.is_dir() or dest.is_symlink() or any(dest.iterdir()):
    raise SystemExit("Extract into an existing empty temporary directory.")
base = "https://registry-1.docker.io/v2/" + repo
with urlopen(
    f"https://auth.docker.io/token?service=registry.docker.io&scope=repository:{repo}:pull",
    timeout=20,
) as response:
    token = json.load(response)["token"]
with verified_open(base + "/manifests/" + digest, digest, ACCEPT) as stream:
    manifest = json.load(stream)
if "manifests" in manifest:
    candidates = [
        x["digest"]
        for x in manifest["manifests"]
        if x.get("platform", {}).get("os") == "linux"
        and x.get("platform", {}).get("architecture") == "amd64"
    ]
    if len(candidates) != 1:
        raise ValueError("Expected one linux/amd64 image manifest.")
    digest = candidates[0]
    with verified_open(base + "/manifests/" + digest, digest, ACCEPT) as stream:
        manifest = json.load(stream)
print(repo, digest, flush=True)


def download(layer):
    expected = layer["digest"]
    result = verified_open(base + "/blobs/" + expected, expected)
    print(expected, layer["size"], flush=True)
    return result


with ThreadPoolExecutor(max_workers=5) as pool:
    for result in pool.map(download, manifest["layers"]):
        with result, tarfile.open(fileobj=result, mode="r:*") as archive:
            for m in archive:
                if not m.name.startswith(("./dev/", "dev/")):
                    archive.extract(m, dest, filter="fully_trusted")
