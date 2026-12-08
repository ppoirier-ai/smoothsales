-- smoothsales event log. Run once against the sales_ops database as the admin role.
-- Append-only: rows are never updated or deleted (enforced by trigger and grants).
-- Multi-client: every row carries client_id; row-level security limits each
-- client's database role to its own rows.
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS ss_clients (
  client_id   text PRIMARY KEY CHECK (client_id ~ '^[a-z0-9][a-z0-9_-]{1,40}$'),
  db_role     text UNIQUE NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS sales_events (
  event_id        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  client_id       text NOT NULL REFERENCES ss_clients(client_id),
  occurred_at     timestamptz NOT NULL,              -- when it happened in the source system
  received_at     timestamptz NOT NULL DEFAULT now(),-- when n8n logged it (before acting)
  event_type      text NOT NULL,                     -- meeting_booked, stage_changed, reply_detected, ...
  source          text,                              -- google_calendar, gmail, attio:webhook, n8n:followup, ...
  workflow        text,
  execution_id    text,
  idempotency_key text NOT NULL,                     -- dedupe key from the source (event id, message id, ...)
  deal_id         text,
  company_id      text,
  person_email    text,
  from_stage      text,
  to_stage        text,
  kpi             text,                              -- flowchart KPI label for this transition
  payload         jsonb NOT NULL DEFAULT '{}'::jsonb,
  UNIQUE (client_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS sales_events_deal_idx ON sales_events (client_id, deal_id, occurred_at DESC);
CREATE INDEX IF NOT EXISTS sales_events_type_idx ON sales_events (client_id, event_type, occurred_at DESC);

CREATE TABLE IF NOT EXISTS sales_event_outcomes (
  outcome_id   bigserial PRIMARY KEY,
  client_id    text NOT NULL REFERENCES ss_clients(client_id),
  event_id     uuid NOT NULL REFERENCES sales_events(event_id),
  outcome      text NOT NULL CHECK (outcome IN ('done','failed','skipped')),
  detail       text,
  workflow     text,
  execution_id text,
  recorded_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS sales_event_outcomes_event_idx ON sales_event_outcomes (event_id);

CREATE TABLE IF NOT EXISTS automation_errors (
  error_id      bigserial PRIMARY KEY,
  client_id     text NOT NULL REFERENCES ss_clients(client_id),
  occurred_at   timestamptz NOT NULL DEFAULT now(),
  workflow_id   text, workflow_name text, execution_id text, execution_url text,
  last_node     text, message text, stack text
);

-- Append-only guard (applies to every role, including table owners).
CREATE OR REPLACE FUNCTION ss_block_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'smoothsales log tables are append-only (% blocked)', TG_OP; END $$;
DO $$ DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['sales_events','sales_event_outcomes','automation_errors'] LOOP
    EXECUTE format('DROP TRIGGER IF EXISTS %I_append_only ON %I', t, t);
    EXECUTE format('CREATE TRIGGER %I_append_only BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION ss_block_mutation()', t, t);
  END LOOP; END $$;

-- Row-level security: a client role sees and writes only its own client_id.
CREATE OR REPLACE FUNCTION ss_current_client() RETURNS text LANGUAGE sql STABLE SECURITY DEFINER
  SET search_path = public AS $$ SELECT client_id FROM ss_clients WHERE db_role = current_user $$;
DO $$ DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['sales_events','sales_event_outcomes','automation_errors'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('DROP POLICY IF EXISTS %I_client ON %I', t, t);
    EXECUTE format('CREATE POLICY %I_client ON %I USING (client_id = ss_current_client()) WITH CHECK (client_id = ss_current_client())', t, t);
  END LOOP; END $$;

-- Reporting views (respect RLS for client roles).
CREATE OR REPLACE VIEW ss_stage_history WITH (security_invoker = true) AS
  SELECT client_id, deal_id, from_stage, to_stage, kpi, occurred_at, event_type, source
  FROM sales_events WHERE event_type LIKE 'stage_changed%';

CREATE OR REPLACE VIEW ss_kpi_monthly WITH (security_invoker = true) AS
  SELECT client_id, date_trunc('month', occurred_at) AS month, kpi, from_stage, to_stage,
         count(DISTINCT deal_id) AS deals
  FROM sales_events WHERE kpi IS NOT NULL GROUP BY 1,2,3,4,5;
