#!/usr/bin/env python3
"""Validate the private .env without printing its values. Does not claim deployment readiness."""
import json
import hashlib
import os
import re
import stat
import sys
from pathlib import Path


def main() -> int:
    path = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).with_name('.env'))
    if not path.is_file():
        print('BLOCKED: production .env is missing.', file=sys.stderr)
        return 1
    if os.name == 'posix' and stat.S_IMODE(path.stat().st_mode) & 0o077:
        print('BLOCKED: chmod 600 the .env file.', file=sys.stderr)
        return 1
    values = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        key, separator, value = line.partition('=')
        if not separator or key in values:
            print('BLOCKED: invalid or duplicate .env key.', file=sys.stderr)
            return 1
        values[key] = value
    problems = []
    secrets = ['HYZMAT_SECRET_KEY', 'HYZMAT_ADMIN_MFA_KEY', 'HYZMAT_DB_BOOTSTRAP_PASSWORD',
               'HYZMAT_DB_OWNER_PASSWORD', 'HYZMAT_DB_APP_PASSWORD', 'HYZMAT_REDIS_PASSWORD',
               'HYZMAT_GEOCODER_PASSWORD']
    for key in secrets:
        value = values.get(key, '')
        if len(value) < (50 if key == 'HYZMAT_SECRET_KEY' else 32) or len(set(value)) < 8 or not re.fullmatch('[a-fA-F0-9]+', value):
            problems.append(key + ': use an independently generated openssl rand -hex 32 value')
    if len({values.get(key) for key in secrets}) != len(secrets):
        problems.append('Every secret must be distinct')
    for name in ('PYTHON', 'UV', 'POSTGIS', 'REDIS', 'OSRM', 'NODE', 'NGINX', 'TILESERVER', 'NOMINATIM', 'PLANETILER'):
        key = f'HYZMAT_{name}_IMAGE'
        if not re.fullmatch(r'[^\s]+@sha256:[a-f0-9]{64}', values.get(key, '')):
            problems.append(key + ': a scanned digest-pinned image is required')
    host = values.get('HYZMAT_PUBLIC_HOST', '')
    if not re.fullmatch(r'[a-zA-Z0-9](?:[a-zA-Z0-9.-]*[a-zA-Z0-9])?', host) or host.endswith('.invalid'):
        problems.append('HYZMAT_PUBLIC_HOST: replace the example hostname')
    if host not in values.get('HYZMAT_ALLOWED_HOSTS', '').split(',') or '127.0.0.1' not in values.get('HYZMAT_ALLOWED_HOSTS', '').split(','):
        problems.append('Allowed hosts must include the public host and the local health probe')
    graph = Path(values.get('HYZMAT_OSRM_DATA_DIR') or '/nonexistent')
    manifest_path = graph / 'manifest.json'
    try:
        manifest = json.loads(manifest_path.read_text())
        if manifest['dataset_version'] != values.get('HYZMAT_ROUTING_DATASET_VERSION') or manifest['osrm_image'] != values.get('HYZMAT_OSRM_IMAGE'):
            problems.append('Graph manifest does not match runtime dataset/image')
        hashes = manifest.get('files_sha256', {})
        if not isinstance(hashes, dict) or not hashes:
            problems.append('Graph manifest has no file checksums')
        else:
            for name, expected in hashes.items():
                if not re.fullmatch(r'turkmenistan\.osrm(?:\.[a-zA-Z0-9_-]+)*', name):
                    problems.append('Invalid graph filename in manifest')
                    continue
                with (graph / name).open('rb') as source:
                    actual = hashlib.file_digest(source, 'sha256').hexdigest()
                if actual != expected:
                    problems.append('Graph checksum mismatch: ' + name)
        if not graph.is_absolute():
            problems.append('Graph directory must be absolute')
        if not (graph / 'turkmenistan.osrm.partition').is_file():
            problems.append('MLD road graph is not prepared')
    except (OSError, ValueError, KeyError, TypeError):
        problems.append('A valid versioned OSRM graph manifest and readable files are required')
    for filename in ('fullchain.pem', 'privkey.pem'):
        if not (Path(values.get('HYZMAT_TLS_DIR') or '/nonexistent') / filename).is_file():
            problems.append('TLS certificate/key file missing')
    if not re.fullmatch(r'[^\s]+@sha256:[a-f0-9]{64}', values.get('HYZMAT_CLAMAV_IMAGE', '')):
        problems.append('HYZMAT_CLAMAV_IMAGE: reviewed official digest is required')
    private = Path(values.get('HYZMAT_PRIVATE_HOST_DIR') or '/nonexistent')
    try:
        metadata = private.lstat()
        if (not private.is_absolute() or not stat.S_ISDIR(metadata.st_mode)
                or metadata.st_uid != 10001 or stat.S_IMODE(metadata.st_mode) != 0o700):
            problems.append('Private host directory must be an absolute real directory, UID 10001, mode 0700')
    except OSError:
        problems.append('Private host directory is missing (prepare an encrypted host volume first)')
    sms = values.get('HYZMAT_SMS_BACKEND')
    if sms == 'manual_operator':
        if values.get('HYZMAT_MANUAL_SMS_ACK_RISK') != 'true':
            problems.append('Manual SMS requires explicit risk acknowledgement and a staffed operator queue')
    elif sms == 'http':
        if not values.get('HYZMAT_SMS_HTTP_URL', '').startswith('https://') or not values.get('HYZMAT_SMS_HTTP_TOKEN'):
            problems.append('HTTP SMS requires a real HTTPS gateway and token')
    else:
        problems.append('Choose manual_operator or a tested HTTP SMS gateway, never file/test/manual')
    if values.get('HYZMAT_MAP_TILE_URL_TEMPLATE') != '/maps/tiles/{z}/{x}/{y}.png':
        problems.append('Use the same-origin PNG tile template for this deployment topology')
    if values.get('HYZMAT_NOMINATIM_URL') != 'http://geocoder:8080':
        problems.append('This topology uses the private geocoder service at http://geocoder:8080')
    maps = Path(values.get('HYZMAT_MAP_RELEASE_DIR') or '/nonexistent')
    try:
        map_manifest = json.loads((maps / 'manifest.json').read_text())
        graph_manifest = json.loads(manifest_path.read_text())
        if not maps.is_absolute() or map_manifest['pbf_sha256'] != graph_manifest['pbf_sha256']:
            problems.append('Basemap and OSRM must use the same reviewed OSM PBF')
        if map_manifest['planetiler_image'] != values.get('HYZMAT_PLANETILER_IMAGE'):
            problems.append('Basemap manifest/build image mismatch')
        hashes = map_manifest.get('files_sha256', {})
        required = {'turkmenistan.mbtiles', 'config.json', 'styles/hyzmat.json',
                    'fonts/Noto Sans Regular/0-255.pbf', 'fonts/Noto Sans Regular/1024-1279.pbf'}
        if not required <= hashes.keys():
            problems.append('Basemap manifest lacks vector tiles, style, config or glyph assets')
        for name, expected in hashes.items():
            relative = Path(name)
            if relative.is_absolute() or '..' in relative.parts or (maps / relative).is_symlink():
                problems.append('Invalid relative basemap manifest path')
                continue
            with (maps / relative).open('rb') as source:
                actual = hashlib.file_digest(source, 'sha256').hexdigest()
            if actual != expected:
                problems.append('Basemap checksum mismatch: ' + name)
        with (graph / 'turkmenistan.osm.pbf').open('rb') as source:
            pbf_hash = hashlib.file_digest(source, 'sha256').hexdigest()
        if pbf_hash != graph_manifest['pbf_sha256']:
            problems.append('Geocoder PBF does not match the OSRM manifest')
    except (OSError, ValueError, KeyError, TypeError):
        problems.append('Build a versioned vector basemap using infra/maps/build-basemap.sh')
    archive = values.get('HYZMAT_PNG_ARCHIVE_CONTAINER_PATH', '')
    if archive and (archive != '/data/map.png.mbtiles' or not (maps / 'map.png.mbtiles').is_file()):
        problems.append('Optional PNG archive must be /data/map.png.mbtiles in the map release')
    for issue in problems:
        print('BLOCKED: ' + issue)
    if problems:
        return 1
    print('Configuration files passed preflight. SMS, tiles, devices, road QA, security scans and backup/restore acceptance remain mandatory.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
