-- Create the dashboard auth login. The password is passed at run time and is never stored in git.
--   psql -d postgres -v pw="$(openssl rand -base64 24)" -f sql/021_auth_role.sql
-- Then re-apply sql/020_dashboard_auth.sql so the role receives grants.
-- Re-running this does not rotate an existing password. To rotate:
--   psql -d postgres -c "ALTER ROLE ss_auth PASSWORD '...'";
\set ON_ERROR_STOP on
\if :{?pw}
\else
\echo 'sql/021_auth_role.sql needs -v pw=... (openssl rand -base64 24)'
\quit 1
\endif
-- \gexec runs the CREATE statement. psql does not echo the statement text unless -e is set.
SELECT format(
  'CREATE ROLE ss_auth LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS',
  :'pw')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ss_auth')
\gexec
