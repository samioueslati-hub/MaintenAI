#!/usr/bin/env bash
# Runs once, as the PostgreSQL superuser, when the data volume is first initialised.
# Creates the three MaintenAI database roles and the application database.
# For non-Docker environments run the equivalent statements from docs/database.md
# ("Bootstrapping roles") as a superuser.
set -euo pipefail

psql -v ON_ERROR_STOP=1 \
     --username "$POSTGRES_USER" --dbname postgres \
     -v owner_pw="$MAINTENAI_OWNER_PASSWORD" \
     -v app_pw="$MAINTENAI_APP_PASSWORD" \
     -v db_name="$MAINTENAI_DB_NAME" <<'EOSQL'
-- Schema owner: runs Alembic migrations and the seed script. Subject to RLS (tables use FORCE).
CREATE ROLE maintenai_owner LOGIN CREATEDB NOSUPERUSER NOBYPASSRLS NOCREATEROLE PASSWORD :'owner_pw';

-- Runtime role used by the FastAPI application. Never owns objects, never bypasses RLS.
CREATE ROLE maintenai_app LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE PASSWORD :'app_pw';

-- Owns the SECURITY DEFINER functions only. Cannot log in. BYPASSRLS so that the
-- tenant-resolution helpers used inside RLS policies do not recurse into those policies.
CREATE ROLE maintenai_security NOLOGIN NOSUPERUSER BYPASSRLS NOCREATEDB NOCREATEROLE;

-- Lets migrations (running as maintenai_owner) hand function ownership to maintenai_security.
-- INHERIT FALSE: the owner does not silently gain maintenai_security's table privileges.
GRANT maintenai_security TO maintenai_owner WITH INHERIT FALSE, SET TRUE;

CREATE DATABASE :"db_name" OWNER maintenai_owner;
EOSQL
