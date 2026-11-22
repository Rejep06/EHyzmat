#!/usr/bin/env bash
# Run as root after Certbot issuance/renewal on this dedicated application host.
set -euo pipefail
base=$(cd "$(dirname "$0")" && pwd)
set -a; source "${HYZMAT_DEPLOY_ENV:-$base/.env}"; set +a
: "${HYZMAT_PUBLIC_HOST:?}" "${HYZMAT_TLS_DIR:?}"
[[ "$HYZMAT_PUBLIC_HOST" =~ ^[a-z0-9][a-z0-9.-]+$ && "$HYZMAT_TLS_DIR" = /* ]] || exit 1
source_dir="/etc/letsencrypt/live/$HYZMAT_PUBLIC_HOST"
openssl x509 -in "$source_dir/fullchain.pem" -noout -checkhost "$HYZMAT_PUBLIC_HOST"
cert_key=$(openssl x509 -in "$source_dir/fullchain.pem" -pubkey -noout | openssl pkey -pubin -outform DER | sha256sum)
private_key=$(openssl pkey -in "$source_dir/privkey.pem" -pubout -outform DER | sha256sum)
[[ "$cert_key" = "$private_key" ]] || { echo 'TLS key/certificate mismatch'; exit 1; }
install -d -o 101 -g 101 -m 0750 "$HYZMAT_TLS_DIR"
install -o 101 -g 101 -m 0644 "$source_dir/fullchain.pem" "$HYZMAT_TLS_DIR/fullchain.pem.new"
install -o 101 -g 101 -m 0600 "$source_dir/privkey.pem" "$HYZMAT_TLS_DIR/privkey.pem.new"
mv "$HYZMAT_TLS_DIR/fullchain.pem.new" "$HYZMAT_TLS_DIR/fullchain.pem"
mv "$HYZMAT_TLS_DIR/privkey.pem.new" "$HYZMAT_TLS_DIR/privkey.pem"
echo 'TLS files installed; reload or start the web container.'
