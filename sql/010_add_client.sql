-- Add one client. Run as the admin role:
--   psql -v client=acme -v pw="$(openssl rand -base64 24)" -f sql/010_add_client.sql
-- (The password is passed on the command line at run time and is never stored in the repo.
--  Put the same password into that client's n8n Postgres credential, then discard it.)
\set role 'ss_' :client
INSERT INTO ss_clients (client_id, db_role) VALUES (:'client', :'role') ON CONFLICT DO NOTHING;
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS', :'role', :'pw')
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'role') \gexec
GRANT CONNECT ON DATABASE sales_ops TO :"role";
GRANT USAGE ON SCHEMA public TO :"role";
GRANT SELECT, INSERT ON sales_events, sales_event_outcomes, automation_errors TO :"role";
GRANT USAGE ON SEQUENCE sales_event_outcomes_outcome_id_seq, automation_errors_error_id_seq TO :"role";
GRANT SELECT ON ss_stage_history, ss_kpi_monthly TO :"role";
GRANT EXECUTE ON FUNCTION ss_current_client() TO :"role";
