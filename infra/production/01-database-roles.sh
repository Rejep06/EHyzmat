#!/bin/sh
set -eu
# Runs only for a new PostgreSQL data volume. No passwords interpolated into shell SQL.
psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" --set ON_ERROR_STOP=1 <<'SQL'
\getenv owner_password HYZMAT_DB_OWNER_PASSWORD
\getenv app_password HYZMAT_DB_APP_PASSWORD
CREATE ROLE hyzmat_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'owner_password';
CREATE ROLE hyzmat_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'app_password';
ALTER DATABASE hyzmat OWNER TO hyzmat_owner;
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS btree_gist;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
ALTER SCHEMA public OWNER TO hyzmat_owner;
GRANT USAGE ON SCHEMA public TO hyzmat_app;
ALTER DEFAULT PRIVILEGES FOR ROLE hyzmat_owner IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO hyzmat_app;
ALTER DEFAULT PRIVILEGES FOR ROLE hyzmat_owner IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO hyzmat_app;
SQL
