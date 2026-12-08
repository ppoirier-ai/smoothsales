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
