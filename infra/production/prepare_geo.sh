#!/usr/bin/env bash
# Resolve images first. Separate immutable graph and basemap candidates, no activation.
set -euo pipefail
base=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$base/../.." && pwd)
envfile=${HYZMAT_DEPLOY_ENV:-$base/.env}
# Generated env contains simple trusted assignments. Never source untrusted user uploads.
set -a
source "$envfile"
set +a
: "${HYZMAT_OSRM_IMAGE:?Resolve images first}"
: "${HYZMAT_PLANETILER_IMAGE:?Resolve images first}"
export OUTPUT_ROOT=${OUTPUT_ROOT:-/srv/hyzmat/data/graphs}
export DATASET_VERSION=${DATASET_VERSION:-tm-$(date -u +%Y%m%dT%H%M%SZ)}
export OSRM_IMAGE="$HYZMAT_OSRM_IMAGE"
bash "$repo/infra/geo/build-graph.sh"
export LOCAL_PBF="$OUTPUT_ROOT/$DATASET_VERSION/turkmenistan.osm.pbf"
export MAP_RELEASE_DIR=${MAP_RELEASE_DIR:-/srv/hyzmat/data/basemaps/$DATASET_VERSION}
export PLANETILER_IMAGE="$HYZMAT_PLANETILER_IMAGE"
bash "$repo/infra/maps/build-basemap.sh"
# No automatic edit/activation. Operator promotes only after manifest and smoke checks.
printf '\nSet these nonsecret entries in your private deployment env:\n'
printf 'HYZMAT_OSRM_DATA_DIR=%s/%s\nHYZMAT_ROUTING_DATASET_VERSION=%s\nHYZMAT_MAP_RELEASE_DIR=%s\n' \
  "$OUTPUT_ROOT" "$DATASET_VERSION" "$DATASET_VERSION" "$MAP_RELEASE_DIR"
