#!/usr/bin/env bash
# Stage 12 server topology: same flags for every command, including the private-file overlay.
set -euo pipefail
base=$(cd "$(dirname "$0")" && pwd)
envfile=${HYZMAT_DEPLOY_ENV:-$base/.env}
[[ -r "$envfile" ]] || { echo 'Missing private deployment .env' >&2; exit 1; }
exec docker compose --env-file "$envfile" -f "$base/compose.yaml" \
  -f "$base/private-files.compose.yaml" -f "$base/maps.compose.yaml" -f "$base/../maps/bake.compose.yaml" --profile maps "$@"
