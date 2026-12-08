#!/usr/bin/env bash
# Create the ERP databases, roles and apply migrations.
#   scripts/setup_db.sh            -> erp_dev + erp_test
#   scripts/setup_db.sh --reset    -> drop and recreate both
#   ERP_DB_NAMES="erp_test" scripts/setup_db.sh --reset   -> only the listed DBs
# Env:
#   ERP_DB_APP_PASSWORD  password for the LOGIN role erp_app_login (default: dev-only value)
#   PSQL_SUPER           command used to run psql as a superuser (default: "sudo -u postgres psql")
#                        e.g. in docker: PSQL_SUPER="psql -h db -U postgres"
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MIGRATIONS_DIR="${ERP_MIGRATIONS_DIR:-$HERE/../../db/migrations}"
DBS="${ERP_DB_NAMES:-erp_dev erp_test}"
APP_PW="${ERP_DB_APP_PASSWORD:-erp_app_dev_password}"
PSQL_SUPER="${PSQL_SUPER:-sudo -u postgres psql}"
RESET=0
[[ "${1:-}" == "--reset" ]] && RESET=1
if [[ -z "${ERP_DB_APP_PASSWORD:-}" ]]; then
  echo "WARNING: ERP_DB_APP_PASSWORD not set, using the dev-only default password" >&2
fi

psql_super() { $PSQL_SUPER -v ON_ERROR_STOP=1 -X -q "$@"; }

# --- cluster-wide roles (idempotent) -------------------------------------
psql_super -d postgres -v app_pw="$APP_PW" <<'SQL'
SELECT 'CREATE ROLE erp_owner NOLOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='erp_owner') \gexec
SELECT 'CREATE ROLE erp_app NOLOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='erp_app') \gexec
SELECT 'CREATE ROLE erp_report NOLOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='erp_report') \gexec
-- owns the 3 SECURITY DEFINER resolver functions of migration 005 (see that file)
SELECT 'CREATE ROLE erp_resolver NOLOGIN BYPASSRLS' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='erp_resolver') \gexec
SELECT 'CREATE ROLE erp_app_login LOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='erp_app_login') \gexec
ALTER ROLE erp_app_login WITH LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE INHERIT PASSWORD :'app_pw';
ALTER ROLE erp_app NOBYPASSRLS;
GRANT erp_app TO erp_app_login;
GRANT erp_resolver TO erp_owner;
SQL

for DB in $DBS; do
  if [[ $RESET == 1 ]]; then
    echo "Dropping $DB"
    psql_super -d postgres -c "DROP DATABASE IF EXISTS \"$DB\" WITH (FORCE)"
  fi
  if ! psql_super -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='$DB'" | grep -q 1; then
    echo "Creating database $DB"
    psql_super -d postgres -c "CREATE DATABASE \"$DB\" OWNER erp_owner"
  fi
  psql_super -d "$DB" -c "REVOKE CONNECT ON DATABASE \"$DB\" FROM PUBLIC; REVOKE CREATE ON SCHEMA public FROM PUBLIC; GRANT CONNECT ON DATABASE \"$DB\" TO erp_app, erp_report;
    CREATE TABLE IF NOT EXISTS public.schema_migrations (filename text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now());
    ALTER TABLE public.schema_migrations OWNER TO erp_owner;"
  for f in $(ls "$MIGRATIONS_DIR"/*.sql | sort); do
    name="$(basename "$f")"
    if psql_super -d "$DB" -tAc "SELECT 1 FROM public.schema_migrations WHERE filename='$name'" | grep -q 1; then
      continue
    fi
    echo "[$DB] applying $name"
    # Run as the owner role inside one transaction; record it in the same transaction.
    { echo "SET ROLE erp_owner;"; cat "$f"; echo; echo "INSERT INTO public.schema_migrations(filename) VALUES ('$name');"; } \
      | psql_super -d "$DB" -1
  done
  # Grants for objects created after 003 (idempotent)
  psql_super -d "$DB" <<'SQL'
SET ROLE erp_owner;
GRANT USAGE ON SCHEMA fnd, sec, wf, ntf, api, imp, gl TO erp_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA fnd, sec, wf, ntf, api, imp, gl TO erp_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA fnd, sec, wf, ntf, api, imp, gl TO erp_app;
REVOKE UPDATE, DELETE ON fnd.audit_log FROM erp_app;
REVOKE ALL ON fnd.audit_log_default FROM erp_app, erp_report;
SQL
  echo "[$DB] ready"
done
# Sanity: the login role must not bypass RLS
$PSQL_SUPER -X -tAc "SELECT 'erp_app_login: superuser='||rolsuper||' bypassrls='||rolbypassrls FROM pg_roles WHERE rolname='erp_app_login'" -d postgres
