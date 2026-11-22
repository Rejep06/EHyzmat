#!/usr/bin/env bash
# Build NEW release from the SAME PBF used by OSRM. No public tile downloading.
set -euo pipefail
base=$(cd "$(dirname "$0")" && pwd)
: "${PLANETILER_IMAGE:?Set digest-pinned openmaptiles/planetiler-openmaptiles image}"
: "${LOCAL_PBF:?Set absolute path to the Turkmenistan OSM PBF}"
: "${MAP_RELEASE_DIR:?Set a NEW absolute basemap release directory}"
[[ "$PLANETILER_IMAGE" =~ @sha256:[a-f0-9]{64}$ ]] || { echo 'Pin Planetiler image digest'; exit 1; }
[[ "$LOCAL_PBF" = /* && -s "$LOCAL_PBF" && "$MAP_RELEASE_DIR" = /* ]] || exit 1
[[ ! -e "$MAP_RELEASE_DIR" ]] || { echo 'Map release already exists; choose a NEW directory.'; exit 1; }
mkdir -p "$MAP_RELEASE_DIR"/styles "$MAP_RELEASE_DIR"/fonts
cp "$base/config.json" "$MAP_RELEASE_DIR/config.json"
cp "$base/hyzmat.json" "$MAP_RELEASE_DIR/styles/hyzmat.json"
# Planetiler may download its natural-earth and water polygons during preparation only.
docker run --rm -e JAVA_TOOL_OPTIONS="-Xmx${PLANETILER_HEAP:-4g}" \
  --user "$(id -u):$(id -g)" \
  -v "$MAP_RELEASE_DIR:/data" -v "$LOCAL_PBF:/input/turkmenistan.osm.pbf:ro" \
  "$PLANETILER_IMAGE" --download --area=turkmenistan \
  --osm-path=/input/turkmenistan.osm.pbf --output=/data/turkmenistan.mbtiles --maxzoom=14
# Download public licensed glyph assets on YOUR server. No fonts are shipped in the project.
fontdir="$MAP_RELEASE_DIR/fonts/Noto Sans Regular"
mkdir -p "$fontdir"
for start in 0 256 512 768 1024 1280 8192; do
  end=$((start+255))
  curl --fail --location --proto '=https' --proto-redir '=https' --retry 3 --connect-timeout 15 --max-time 90 \
    "https://fonts.openmaptiles.org/Noto%20Sans%20Regular/$start-$end.pbf" -o "$fontdir/$start-$end.pbf"
done
export MAP_RELEASE_DIR LOCAL_PBF PLANETILER_IMAGE
python3 - <<'PY'
import hashlib,json,os,sqlite3
from datetime import datetime,timezone
from pathlib import Path
root=Path(os.environ['MAP_RELEASE_DIR'])
with sqlite3.connect((root/'turkmenistan.mbtiles').as_uri()+'?mode=ro',uri=True) as db:
    meta=dict(db.execute('SELECT name,value FROM metadata'))
    if meta.get('format') not in {'pbf','mvt'}: raise SystemExit('Expected vector OpenMapTiles MBTiles')
    if not db.execute('SELECT 1 FROM tiles LIMIT 1').fetchone(): raise SystemExit('Empty map')
def digest(path):
    with path.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
(root/'manifest.json').write_text(json.dumps({
    'dataset_version':root.name,'created_at':datetime.now(timezone.utc).isoformat(),
    'pbf_sha256':digest(Path(os.environ['LOCAL_PBF'])),'planetiler_image':os.environ['PLANETILER_IMAGE'],
    'files_sha256':{str(p.relative_to(root)):digest(p) for p in sorted(root.rglob('*')) if p.is_file() and (p.suffix in {'.mbtiles','.json','.pbf'} and 'sources' not in p.parts)},
    'license':'OSM ODbL 1.0; OpenMapTiles BSD/CC-BY; Noto Sans OFL',
    'visual_acceptance':'NOT_RUN'},indent=2)+'\n')
PY
chmod -R a+rX "$MAP_RELEASE_DIR"
printf 'Basemap candidate: %s\nTest street labels, tile rendering and attribution before launch.\n' "$MAP_RELEASE_DIR"
