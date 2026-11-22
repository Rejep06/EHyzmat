#!/usr/bin/env bash
set -euo pipefail
# Run on an infrastructure host with Docker and Internet access, NOT inside the API.
# Build a NEW release. Never replace files underneath a running OSRM process.
: "${OSRM_IMAGE:?Set the digest-pinned OSRM image also used at runtime}"
: "${DATASET_VERSION:?Set an immutable dataset ID, e.g. tm-20261117-review1}"
: "${OUTPUT_ROOT:?Set an absolute output directory}"
[[ "$OSRM_IMAGE" =~ @sha256:[a-f0-9]{64}$ ]] || { echo 'Pin OSRM_IMAGE by digest' >&2; exit 1; }
[[ "$DATASET_VERSION" =~ ^[A-Za-z0-9_.-]{1,100}$ ]] || exit 1
[[ "$DATASET_VERSION" != '.' && "$DATASET_VERSION" != '..' ]] || exit 1
[[ "$OUTPUT_ROOT" = /* ]] || { echo 'OUTPUT_ROOT must be absolute' >&2; exit 1; }
release="$OUTPUT_ROOT/$DATASET_VERSION"
[[ ! -e "$release" ]] || { echo 'Release already exists; refusing overwrite' >&2; exit 1; }
mkdir -p "$OUTPUT_ROOT"
work=$(mktemp -d "$OUTPUT_ROOT/.build-XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
url='https://download.geofabrik.de/asia/turkmenistan-latest.osm.pbf'
if [[ -n "${LOCAL_PBF:-}" ]]; then
    cp -- "$LOCAL_PBF" "$work/turkmenistan.osm.pbf"
else
    curl --fail --location --proto '=https' --proto-redir '=https' --retry 3 --connect-timeout 15 --max-time 1800 \
      "$url" -o "$work/turkmenistan.osm.pbf"
fi
[[ -s "$work/turkmenistan.osm.pbf" ]] || { echo 'Empty dataset' >&2; exit 1; }
# Optional independently recorded SHA256; not an authenticity guarantee for OSM content.
if [[ -n "${EXPECTED_PBF_SHA256:-}" ]]; then
    printf '%s  %s\n' "$EXPECTED_PBF_SHA256" "$work/turkmenistan.osm.pbf" | sha256sum --check --status
fi
for step in extract partition customize; do
    if [[ "$step" == extract ]]; then
        docker run --rm --network none --user "$(id -u):$(id -g)" -v "$work:/data" "$OSRM_IMAGE" \
            osrm-extract -p /opt/car.lua /data/turkmenistan.osm.pbf
    else
        docker run --rm --network none --user "$(id -u):$(id -g)" -v "$work:/data" "$OSRM_IMAGE" \
            "osrm-$step" /data/turkmenistan.osrm
    fi
done
export OSRM_IMAGE DATASET_VERSION
python3 - "$work" "${LOCAL_PBF:+operator-supplied PBF}" <<'PY'
import hashlib, json, os, sys
from datetime import datetime, timezone
from pathlib import Path
root = Path(sys.argv[1])
def digest(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()
files = {p.name: digest(p) for p in sorted(root.glob('turkmenistan.osrm*')) if p.is_file()}
manifest = {'dataset_version': os.environ['DATASET_VERSION'], 'osrm_image': os.environ['OSRM_IMAGE'],
            'built_at': datetime.now(timezone.utc).isoformat(), 'profile': 'car', 'algorithm': 'mld',
            'source': sys.argv[2] or 'https://download.geofabrik.de/asia/turkmenistan-latest.osm.pbf',
            'pbf_sha256': digest(root / 'turkmenistan.osm.pbf'), 'files_sha256': files,
            'route_acceptance': 'NOT_RUN', 'field_acceptance': 'NOT_RUN',
            'attribution': '© OpenStreetMap contributors', 'license': 'ODbL 1.0'}
(root / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
PY
# Public OSM graph files must be readable by a non-root runtime image.
chmod 0755 "$work"
find "$work" -type f -exec chmod 0644 {} +
mv -- "$work" "$release"
trap - EXIT
printf 'Built candidate graph: %s\nRun check_geo and field acceptance BEFORE promotion.\n' "$release"
