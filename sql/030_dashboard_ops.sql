-- Dashboard outreach ops: per-org template overrides, node settings, and lead ownership.
-- Safe to re-run. Apply against sales_ops as the admin role, after sql/020_dashboard_auth.sql.
--   psql -d sales_ops -f sql/030_dashboard_ops.sql
--
-- Tenant key is organizations.id (the same org as the magic-link session).
-- Defaults for templates and node settings live in client config; this schema stores
-- overrides only. Resetting a template deletes the override row.
-- Lead claims are atomic: a row is taken only when owner_user_id is still NULL.

CREATE TABLE IF NOT EXISTS org_template_overrides (
  org_id        uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
  node_id       text NOT NULL,
  template_id   text NOT NULL,
  label         text NOT NULL,
  channel       text NOT NULL,
  trigger       text NOT NULL,
  touchpoint    integer,
  day_offset    integer,
  subject       text,
  body          text NOT NULL,
  notes         text,
  active        boolean NOT NULL DEFAULT true,
  updated_by    uuid REFERENCES users (id) ON DELETE SET NULL,
  updated_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, node_id, template_id),
  CONSTRAINT org_template_node_chk CHECK (node_id ~ '^[a-z][a-z0-9_]{0,40}$'),
  CONSTRAINT org_template_id_chk CHECK (template_id ~ '^[a-z0-9][a-z0-9_-]{0,62}$'),
  CONSTRAINT org_template_label_chk CHECK (length(btrim(label)) > 0 AND length(label) <= 120),
  CONSTRAINT org_template_channel_chk CHECK (channel IN ('email', 'linkedin', 'sms', 'calendar', 'call', 'slack', 'voice')),
  CONSTRAINT org_template_trigger_chk CHECK (length(btrim(trigger)) > 0 AND length(trigger) <= 240),
  CONSTRAINT org_template_touch_chk CHECK (touchpoint IS NULL OR (touchpoint BETWEEN 1 AND 20)),
  CONSTRAINT org_template_day_chk CHECK (day_offset IS NULL OR (day_offset BETWEEN 0 AND 365)),
  CONSTRAINT org_template_subject_chk CHECK (subject IS NULL OR length(subject) <= 240),
  CONSTRAINT org_template_body_chk CHECK (length(btrim(body)) > 0 AND length(body) <= 8000),
  CONSTRAINT org_template_notes_chk CHECK (notes IS NULL OR length(notes) <= 1000)
);
CREATE INDEX IF NOT EXISTS org_template_overrides_org_idx ON org_template_overrides (org_id);

CREATE TABLE IF NOT EXISTS org_node_settings (
  org_id          uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
  node_id         text NOT NULL,
  handling        text NOT NULL DEFAULT 'manual',
  test_share_pct  integer,
  live_dialing    boolean NOT NULL DEFAULT false,
  updated_by      uuid REFERENCES users (id) ON DELETE SET NULL,
  updated_at      timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, node_id),
  CONSTRAINT org_node_id_chk CHECK (node_id ~ '^[a-z][a-z0-9_]{0,40}$'),
  CONSTRAINT org_node_handling_chk CHECK (handling IN ('manual', 'automated')),
  CONSTRAINT org_node_share_chk CHECK (test_share_pct IS NULL OR (test_share_pct BETWEEN 0 AND 100)),
  CONSTRAINT org_node_dial_chk CHECK (live_dialing = false)
);
CREATE INDEX IF NOT EXISTS org_node_settings_org_idx ON org_node_settings (org_id);

CREATE TABLE IF NOT EXISTS lead_ownership (
  org_id         uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
  deal_id        text NOT NULL,
  owner_user_id  uuid REFERENCES users (id) ON DELETE SET NULL,
  claimed_at     timestamptz,
  updated_at     timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (org_id, deal_id),
  CONSTRAINT lead_ownership_deal_chk CHECK (length(btrim(deal_id)) > 0 AND length(deal_id) <= 80)
);
CREATE INDEX IF NOT EXISTS lead_ownership_owner_idx ON lead_ownership (org_id, owner_user_id);

COMMENT ON TABLE org_template_overrides IS 'Per-org edits of dashboard message templates. Missing row means the client.jsonc default.';
COMMENT ON TABLE org_node_settings IS 'Per-org node handling flags. live_dialing stays false until a telephony provider is wired.';
COMMENT ON TABLE lead_ownership IS 'Org-scoped lead owner. NULL owner_user_id means unassigned and claimable.';
COMMENT ON COLUMN org_node_settings.test_share_pct IS 'Hypothesis share for optional AI voice pre-screen. Default in config is 20.';
COMMENT ON COLUMN org_node_settings.live_dialing IS 'Always false in this release. Live dialing needs an external telephony/voice provider.';

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ss_auth') THEN
    RAISE NOTICE 'role ss_auth does not exist yet; run sql/021_auth_role.sql and apply this file again';
    RETURN;
  END IF;
  EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE org_template_overrides, org_node_settings, lead_ownership TO ss_auth';
END $$;
