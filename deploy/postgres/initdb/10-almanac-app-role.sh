#!/bin/sh
# Runs once, when the postgres container initialises an empty data directory.
#
# Creates the application role almanac_app with LOGIN and the password from ALMANAC_APP_DB_PASSWORD.
# Migration 0002 creates the role only if it is missing and then grants it what it needs, so the role must
# exist with its credentials before migrations run. Later password changes are made with ALTER ROLE
# (docs/operations/RUNBOOK.md).
set -eu

: "${ALMANAC_APP_DB_PASSWORD:?ALMANAC_APP_DB_PASSWORD must be set}"

# The password is passed as a psql variable and quoted by psql (:'app_password'), never spliced into SQL.
psql --no-psqlrc -v ON_ERROR_STOP=1 \
    --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    --set app_password="$ALMANAC_APP_DB_PASSWORD" <<'SQL'
SELECT format(
    'CREATE ROLE almanac_app LOGIN PASSWORD %L NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE',
    :'app_password'
)
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'almanac_app')
\gexec
SELECT format('ALTER ROLE almanac_app LOGIN PASSWORD %L', :'app_password')
\gexec
SQL
