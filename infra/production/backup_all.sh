#!/usr/bin/env bash
# Coordinated DB + document snapshot. Briefly stops app writers, not the database.
set -euo pipefail
umask 077
: "${AGE_RECIPIENT:?Keep the private age recovery key OFF the server}"
: "${BACKUP_DIR:?Set encrypted backup destination}"
command -v age >/dev/null
[[ "$EUID" -eq 0 ]] || { echo "Run as root to read the UID10001 private volume." >&2; exit 1; }
base=$(cd "$(dirname "$0")" && pwd)
set -a; source "${HYZMAT_DEPLOY_ENV:-$base/.env}"; set +a
: "${HYZMAT_PRIVATE_HOST_DIR:?}"
[[ "$HYZMAT_PRIVATE_HOST_DIR" = /* && -d "$HYZMAT_PRIVATE_HOST_DIR" ]] || exit 1
mkdir -p "$BACKUP_DIR"
prefix="$BACKUP_DIR/hyzmat-$(date -u +%Y%m%dT%H%M%SZ)"
[[ ! -e "$prefix.db.age" ]] || exit 1
restart() { bash "$base/dc.sh" start api worker web >/dev/null || true; }
trap restart EXIT
bash "$base/dc.sh" stop web api worker
bash "$base/dc.sh" exec -T db pg_dump -U postgres -d hyzmat --format=custom --no-owner --no-acl \
  | age -r "$AGE_RECIPIENT" > "$prefix.db.age.partial"
tar -C "$HYZMAT_PRIVATE_HOST_DIR" -cf - . | age -r "$AGE_RECIPIENT" > "$prefix.private.tar.age.partial"
# Keys and .env are necessary for MFA/token restoration; encrypt, never store plaintext backups.
age -r "$AGE_RECIPIENT" "${HYZMAT_DEPLOY_ENV:-$base/.env}" > "$prefix.env.age.partial"
for suffix in db.age private.tar.age env.age; do mv "$prefix.$suffix.partial" "$prefix.$suffix"; done
sha256sum "$prefix.db.age" "$prefix.private.tar.age" "$prefix.env.age" > "$prefix.sha256"
restart
trap - EXIT
printf 'Backup set created. COPY OFFSITE and perform an isolated restore drill: %s\n' "$prefix"
