#!/bin/sh
set -eu
: "${HYZMAT_PUBLIC_HOST:?Set one public DNS hostname}"
# No arbitrary nginx directives can be injected through environment substitution.
case "$HYZMAT_PUBLIC_HOST" in *[!a-zA-Z0-9.-]*|'') echo 'Invalid public hostname' >&2; exit 1;; esac
# Fixed private tile service, never an implicit proxy to public OSM infrastructure.
mkdir -p /tmp/nginx/client /tmp/nginx/proxy /tmp/nginx/fastcgi /tmp/nginx/uwsgi /tmp/nginx/scgi
envsubst '${HYZMAT_PUBLIC_HOST}' < /etc/nginx/hyzmat.conf.template > /tmp/nginx.conf
exec nginx -c /tmp/nginx.conf -g 'daemon off;'
