#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
python -m unittest discover -s checks/production -p 'test_*.py' -v
python -m compileall -q backend infra/geo infra/maps infra/production checks/production contracts/tools
python contracts/tools/build_checkout.py --check
node admin/scripts/generate-geo.mjs --check
BUILD="$(mktemp -d)"
trap 'rm -rf "$BUILD"' EXIT
tsc --target ES2022 --module commonjs --strict --noUncheckedIndexedAccess \
  --outDir "$BUILD/geo" admin/src/geo/model.ts admin/src/geo/contract.ts
HYZMAT_GEO_JS="$BUILD/geo" node --test checks/production/test_geo_model.cjs
tsc --target ES2022 --module commonjs --strict --noUncheckedIndexedAccess \
  --outDir "$BUILD/checkout" admin/src/catalog/taxi-pricing-model.ts integrations/customer-taxi/taxi-client.ts
HYZMAT_CHECKOUT_JS="$BUILD/checkout" node --test checks/production/test_checkout_client.cjs
HYZMAT_GLOBAL_NODE_MODULES="$(npm root -g)" node checks/production/transpile_ts.cjs
for script in infra/production/*.sh infra/geo/*.sh infra/maps/*.sh infra/testing/*.sh; do bash -n "$script"; done
printf '%s\n' 'Offline checks passed. Full Django/PostGIS/Redis, UI, Docker and local field acceptance are NOT implied.'
