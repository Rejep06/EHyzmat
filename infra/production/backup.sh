#!/usr/bin/env bash
set -euo pipefail
umask 077
: "${AGE_RECIPIENT:?Supply the public age backup recipient; keep its private key OFF this server}"
: "${BACKUP_DIR:?Set an encrypted backup destination outside the application directory}"
command -v age >/dev/null || { echo 'Install age before backup' >&2; exit 1; }
base=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$BACKUP_DIR"
file="$BACKUP_DIR/hyzmat-$(date -u +%Y%m%dT%H%M%SZ).dump.age"
[[ ! -e "$file" ]] || exit 1
trap 'rm -f -- "$file.partial"' EXIT
docker compose --env-file "$base/.env" -f "$base/compose.yaml" exec -T db \
  pg_dump -U postgres -d hyzmat --format=custom --no-owner --no-acl \
  | age -r "$AGE_RECIPIENT" > "$file.partial"
mv -- "$file.partial" "$file"
sha256sum "$file" > "$file.sha256"
printf 'Encrypted database backup created. Verify, copy offsite, and perform an isolated restore drill: %s\n' "$file"
