-- Dashboard magic-link auth. Safe to re-run.
-- Apply against sales_ops as the admin role, after sql/021_auth_role.sql if that role
-- does not exist yet (a fresh initdb does this for you). Example:
--   psql -d sales_ops -f sql/020_dashboard_auth.sql
--
-- Tenants are organizations. slug is the dashboard client_id (/<slug>/).
-- custom_domain is an optional lowercase hostname (sales.example.com) that
-- serves the same dashboard at https://<custom_domain>/.
-- Emails are stored lowercased. Magic-link and session tokens are stored as
-- SHA-256 hex digests only; the raw token is never written here.
-- A session is valid for one org. Callers must also check that org against the
-- request host or the URL client_id (the auth service does).

CREATE OR REPLACE FUNCTION ss_touch_updated_at() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  NEW.updated_at = now();
  RETURN NEW;
END $$;

CREATE TABLE IF NOT EXISTS organizations (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  slug          text NOT NULL,
  name          text NOT NULL,
  custom_domain text,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT organizations_slug_chk CHECK (slug ~ '^[a-z0-9][a-z0-9_-]{1,40}$'),
  CONSTRAINT organizations_name_chk CHECK (length(btrim(name)) > 0 AND length(name) <= 80),
  CONSTRAINT organizations_domain_chk CHECK (
    custom_domain IS NULL
    OR (
      custom_domain = lower(custom_domain)
      AND length(custom_domain) BETWEEN 4 AND 253
      AND custom_domain ~ '^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$'
      AND custom_domain ~ '\.[a-z]{2,63}$'
    )
  )
);
CREATE UNIQUE INDEX IF NOT EXISTS organizations_slug_idx ON organizations (slug);

-- Tables created before custom_domain existed still need the column and check.
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS custom_domain text;
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname = 'organizations_domain_chk'
  ) THEN
    ALTER TABLE organizations
      ADD CONSTRAINT organizations_domain_chk CHECK (
        custom_domain IS NULL
        OR (
          custom_domain = lower(custom_domain)
          AND length(custom_domain) BETWEEN 4 AND 253
          AND custom_domain ~ '^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$'
          AND custom_domain ~ '\.[a-z]{2,63}$'
        )
      );
  END IF;
END $$;
CREATE UNIQUE INDEX IF NOT EXISTS organizations_custom_domain_idx
  ON organizations (custom_domain)
  WHERE custom_domain IS NOT NULL;

CREATE TABLE IF NOT EXISTS users (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id      uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
  email       text NOT NULL,
  role        text NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT users_role_chk CHECK (role IN ('owner', 'admin', 'member')),
  CONSTRAINT users_email_chk CHECK (
    email = lower(email)
    AND length(email) <= 254
    AND email ~ '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$'
  )
);
CREATE UNIQUE INDEX IF NOT EXISTS users_org_email_idx ON users (org_id, email);
CREATE INDEX IF NOT EXISTS users_email_idx ON users (email);

CREATE TABLE IF NOT EXISTS magic_link_tokens (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  token_hash  text NOT NULL,
  user_id     uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  org_id      uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
  purpose     text NOT NULL,
  expires_at  timestamptz NOT NULL,
  used_at     timestamptz,
  created_at  timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT magic_link_purpose_chk CHECK (purpose IN ('login', 'invite')),
  CONSTRAINT magic_link_hash_chk CHECK (token_hash ~ '^[0-9a-f]{64}$')
);
CREATE UNIQUE INDEX IF NOT EXISTS magic_link_tokens_hash_idx ON magic_link_tokens (token_hash);
CREATE INDEX IF NOT EXISTS magic_link_tokens_user_idx ON magic_link_tokens (user_id);

CREATE TABLE IF NOT EXISTS sessions (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  token_hash  text NOT NULL,
  user_id     uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  org_id      uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
  expires_at  timestamptz NOT NULL,
  revoked_at  timestamptz,
  created_at  timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT sessions_hash_chk CHECK (token_hash ~ '^[0-9a-f]{64}$')
);
CREATE UNIQUE INDEX IF NOT EXISTS sessions_hash_idx ON sessions (token_hash);
CREATE INDEX IF NOT EXISTS sessions_user_idx ON sessions (user_id);

DROP TRIGGER IF EXISTS organizations_touch ON organizations;
CREATE TRIGGER organizations_touch BEFORE UPDATE ON organizations
  FOR EACH ROW EXECUTE FUNCTION ss_touch_updated_at();
DROP TRIGGER IF EXISTS users_touch ON users;
CREATE TRIGGER users_touch BEFORE UPDATE ON users
  FOR EACH ROW EXECUTE FUNCTION ss_touch_updated_at();

COMMENT ON TABLE organizations IS 'Dashboard tenant. slug equals the client_id in /<client_id>/. custom_domain is an optional hostname.';
COMMENT ON COLUMN organizations.custom_domain IS 'Optional lowercase hostname. Unique. NULL means the dashboard is only at /<slug>/.';
COMMENT ON COLUMN users.email IS 'Lowercase mailbox. Unique per org, not globally, so one person can belong to several tenants.';
COMMENT ON COLUMN magic_link_tokens.token_hash IS 'SHA-256 hex of the single-use token. purpose is login or invite.';
COMMENT ON COLUMN sessions.token_hash IS 'SHA-256 hex of the session cookie. Revoke by setting revoked_at.';

-- Grants run only after sql/021_auth_role.sql (or initdb) has created ss_auth.
-- Re-run this file after creating the role; GRANT is a no-op when the privilege is already held.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ss_auth') THEN
    RAISE NOTICE 'role ss_auth does not exist yet; run sql/021_auth_role.sql and apply this file again';
    RETURN;
  END IF;
  EXECUTE 'GRANT CONNECT ON DATABASE sales_ops TO ss_auth';
  EXECUTE 'GRANT USAGE ON SCHEMA public TO ss_auth';
  EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE organizations, users, magic_link_tokens, sessions TO ss_auth';
  EXECUTE 'ALTER ROLE ss_auth SET search_path = public';
END $$;
