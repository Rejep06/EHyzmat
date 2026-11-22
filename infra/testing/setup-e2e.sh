#!/usr/bin/env bash
# Run locally (WSL/Linux) as your normal user, never on the production host.
# Creates a fresh random Compose project; does not touch existing lab projects or fixtures.
set -euo pipefail
base=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$base/../.." && pwd)
stage=${1:-stage12}
[[ "$stage" == a1 || "$stage" == stage12 ]] || { echo 'Usage: setup-e2e.sh a1|stage12'; exit 1; }
for command in docker openssl python3 uv mkcert; do command -v "$command" >/dev/null || { echo "Missing $command"; exit 1; }; done
id="$(date -u +%Y%m%dT%H%M%SZ)-$(openssl rand -hex 4)"
project="hyzmat-e2e-${id,,}"
private="$HOME/hyzmat-e2e-private/$id"
umask 077
mkdir -p "$private"/{sms,kyc,cv,tls}
export HYZMAT_ENV=test HYZMAT_DB_NAME="hyzmat_admin_e2e_${stage}" HYZMAT_DB_USER=hyzmat
export HYZMAT_DB_PASSWORD=$(openssl rand -hex 32)
export HYZMAT_SECRET_KEY=$(openssl rand -hex 32)
export HYZMAT_ADMIN_MFA_KEY=$(openssl rand -hex 32)
export HYZMAT_SMS_BACKEND=disabled HYZMAT_PAYMENT_BACKEND=disabled HYZMAT_INSURANCE_BACKEND=disabled
export HYZMAT_ROUTING_BACKEND=disabled HYZMAT_PUSH_BACKEND=disabled HYZMAT_MANUAL_SMS_ACK_RISK=false
printf 'HYZMAT_DB_NAME=%s\nHYZMAT_DB_USER=hyzmat\nHYZMAT_DB_PASSWORD=%s\nHYZMAT_SECRET_KEY=%s\n' \
  "$HYZMAT_DB_NAME" "$HYZMAT_DB_PASSWORD" "$HYZMAT_SECRET_KEY" > "$private/compose.env"
args=(-p "$project" --env-file "$private/compose.env" -f "$repo/infra/compose.yaml" -f "$base/e2e.compose.yaml")
docker compose "${args[@]}" up -d --wait db redis
# Persist teardown before further work; failed setup leaves only this isolated project.
printf '%q ' docker compose "${args[@]}" down -v --remove-orphans > "$private/cleanup.sh"
printf '\n' >> "$private/cleanup.sh"
export HYZMAT_DB_HOST=127.0.0.1
export HYZMAT_DB_PORT=$(docker compose "${args[@]}" port db 5432 | awk -F: '{print $NF}')
redis_port=$(docker compose "${args[@]}" port redis 6379 | awk -F: '{print $NF}')
export HYZMAT_REDIS_URL="redis://127.0.0.1:$redis_port/0"
export HYZMAT_ALLOWED_HOSTS=localhost,127.0.0.1,testserver
export HYZMAT_SMS_BACKEND=file HYZMAT_SMS_DIRECTORY="$private/sms"
[[ "$stage" == stage12 ]] && export HYZMAT_SMS_BACKEND=manual_operator HYZMAT_MANUAL_SMS_ACK_RISK=true
export HYZMAT_KYC_LOCAL_STORAGE=true HYZMAT_KYC_ROOT="$private/kyc"
export HYZMAT_JOBS_CV_LOCAL_STORAGE=true HYZMAT_JOBS_CV_ROOT="$private/cv"
export HYZMAT_COMMUNICATIONS_LOCAL_STORAGE=true HYZMAT_CASE_EVIDENCE_LOCAL_STORAGE=true
export HYZMAT_PRIVATE_FILES_BACKEND=disabled HYZMAT_PRIVATE_IMAGES_BACKEND=disabled
export ADMIN_E2E_FIXTURE="$private/fixture.json" HYZMAT_E2E_FIXTURE="$private/fixture.json"
export ADMIN_TLS_CERT="$private/tls/localhost.pem" ADMIN_TLS_KEY="$private/tls/localhost-key.pem"
export ADMIN_API_TARGET=https://localhost:4443
export ADMIN_API_CA="$(mkcert -CAROOT)/rootCA.pem" NODE_EXTRA_CA_CERTS="$(mkcert -CAROOT)/rootCA.pem"
mkcert -cert-file "$ADMIN_TLS_CERT" -key-file "$ADMIN_TLS_KEY" localhost 127.0.0.1 ::1
export REPO="$repo"
export ADMIN_E2E_DATABASE_CONTROL=$(python3 -c 'import json,os; r=os.environ["REPO"]; print(json.dumps([r+"/backend/.venv/bin/python",r+"/backend/manage.py","shell"]))')
export HYZMAT_E2E_STAGE12=0 HYZMAT_E2E_REAL_GEO=0
[[ "$stage" == stage12 ]] && export HYZMAT_E2E_STAGE12=1
export E2E_DIR="$private"
python3 - "$private/load-env.sh" <<'PY'
import os, shlex, sys
names = '''REPO E2E_DIR HYZMAT_ENV HYZMAT_DB_NAME HYZMAT_DB_USER HYZMAT_DB_PASSWORD
HYZMAT_SECRET_KEY HYZMAT_ADMIN_MFA_KEY HYZMAT_DB_HOST HYZMAT_DB_PORT HYZMAT_REDIS_URL
HYZMAT_ALLOWED_HOSTS HYZMAT_SMS_BACKEND HYZMAT_MANUAL_SMS_ACK_RISK HYZMAT_SMS_DIRECTORY
HYZMAT_KYC_LOCAL_STORAGE HYZMAT_KYC_ROOT HYZMAT_JOBS_CV_LOCAL_STORAGE HYZMAT_JOBS_CV_ROOT
HYZMAT_COMMUNICATIONS_LOCAL_STORAGE HYZMAT_CASE_EVIDENCE_LOCAL_STORAGE HYZMAT_PAYMENT_BACKEND
HYZMAT_INSURANCE_BACKEND HYZMAT_ROUTING_BACKEND HYZMAT_PUSH_BACKEND
HYZMAT_PRIVATE_FILES_BACKEND HYZMAT_PRIVATE_IMAGES_BACKEND ADMIN_E2E_FIXTURE HYZMAT_E2E_FIXTURE
ADMIN_TLS_CERT ADMIN_TLS_KEY ADMIN_API_TARGET ADMIN_API_CA NODE_EXTRA_CA_CERTS ADMIN_E2E_DATABASE_CONTROL
HYZMAT_E2E_STAGE12 HYZMAT_E2E_REAL_GEO'''.split()
with open(sys.argv[1], 'x') as f:
    f.write('# Private test configuration; do not publish. Source in API/worker/test terminals.\n')
    f.write('unset HYZMAT_OSRM_URL HYZMAT_NOMINATIM_URL HYZMAT_MAP_TILE_URL_TEMPLATE\n')
    f.write('unset HYZMAT_PAYMENT_TEST_SECRET HYZMAT_PAYMENT_TEST_PAYEE\n')
    for name in names:
        f.write(f'export {name}={shlex.quote(os.environ[name])}\n')
PY
cd "$repo/backend"
uv sync --locked
uv run --no-sync python manage.py migrate --noinput
seed=seed_stage9x.py
[[ "$stage" == stage12 ]] && seed=seed_stage12.py
uv run --no-sync python manage.py shell -c "import runpy; runpy.run_path('../admin/tests/integration/$seed', run_name='__main__')"
printf '\nCreated isolated %s environment. In EACH terminal:\nsource %q\n' "$stage" "$private/load-env.sh"
printf 'Remove ONLY this disposable project after stopping its API/worker:\nbash %q\n' "$private/cleanup.sh"
