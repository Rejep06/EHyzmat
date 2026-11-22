#!/usr/bin/env bash
# Disposable CI only. Never uses the existing lab/production project or .env.
set -euo pipefail
base=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$base/../.." && pwd)
project="hyzmat-ci-$(date -u +%Y%m%d%H%M%S)-$(openssl rand -hex 4)"
tmp=$(mktemp -d)
chmod 700 "$tmp"
export HYZMAT_SMS_BACKEND=disabled HYZMAT_PUSH_BACKEND=disabled
export HYZMAT_MANUAL_SMS_ACK_RISK=false
export HYZMAT_ROUTING_BACKEND=disabled HYZMAT_PAYMENT_BACKEND=disabled HYZMAT_INSURANCE_BACKEND=disabled
export HYZMAT_DB_NAME=hyzmat HYZMAT_DB_USER=hyzmat HYZMAT_ALLOWED_HOSTS=localhost,127.0.0.1,testserver
unset HYZMAT_OSRM_URL HYZMAT_NOMINATIM_URL HYZMAT_ROUTING_DATASET_VERSION HYZMAT_MAP_TILE_URL_TEMPLATE
unset HYZMAT_ADMIN_MFA_KEY HYZMAT_PAYMENT_TEST_SECRET HYZMAT_PAYMENT_TEST_PAYEE
export HYZMAT_KYC_LOCAL_STORAGE=false HYZMAT_JOBS_CV_LOCAL_STORAGE=false
export HYZMAT_COMMUNICATIONS_LOCAL_STORAGE=false HYZMAT_CASE_EVIDENCE_LOCAL_STORAGE=false
export HYZMAT_SECRET_KEY=$(openssl rand -hex 32)
export HYZMAT_DB_PASSWORD=$(openssl rand -hex 32)
# Do not inherit an existing .env, provider token, DB host or MFA key.
cat > "$tmp/empty.env" <<EOF
HYZMAT_SECRET_KEY=$HYZMAT_SECRET_KEY
HYZMAT_DB_PASSWORD=$HYZMAT_DB_PASSWORD
HYZMAT_SMS_BACKEND=disabled
HYZMAT_PUSH_BACKEND=disabled
EOF
ci() { docker compose -p "$project" --env-file "$tmp/empty.env" -f "$repo/infra/compose.yaml" -f "$base/compose.yaml" "$@"; }
cleanup() { ci down -v --remove-orphans >/dev/null 2>&1 || true; rm -rf "$tmp"; }
trap cleanup EXIT
ci build api migrate
ci up -d --wait db redis
ci run --rm --no-deps migrate
ci run --rm --no-deps -e HYZMAT_ENV=test api python manage.py makemigrations --check --dry-run
ci run --rm --no-deps -e HYZMAT_ENV=test api python manage.py export_openapi --check
ci run --rm --no-deps -e HYZMAT_ENV=test api python manage.py test --noinput -v 2
printf 'Disposable backend integration tests passed; production resources were not used.\n'
