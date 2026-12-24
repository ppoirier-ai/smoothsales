#!/bin/bash
# Runs once, on the first start of an empty Postgres volume.
# Creates the n8n database/user and the sales_ops database with the event-log schema.
set -euo pipefail
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<SQL
CREATE ROLE ${N8N_DB_USER} LOGIN PASSWORD '${N8N_DB_PASSWORD}';
CREATE DATABASE n8n OWNER ${N8N_DB_USER};
CREATE DATABASE sales_ops OWNER ${POSTGRES_USER};
REVOKE ALL ON DATABASE sales_ops FROM PUBLIC;
SQL
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname sales_ops -f /smoothsales-sql/001_event_log.sql
# Dashboard auth role + tables. Skip role creation when the password is unset;
# sql/020 still applies and notices that grants were skipped.
if [ -n "${AUTH_DB_PASSWORD:-}" ]; then
  psql -q -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    -v pw="${AUTH_DB_PASSWORD}" -f /smoothsales-sql/021_auth_role.sql
fi
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname sales_ops -f /smoothsales-sql/020_dashboard_auth.sql
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname sales_ops -f /smoothsales-sql/030_dashboard_ops.sql
