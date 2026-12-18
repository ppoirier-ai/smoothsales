-- Idempotent owner seed. Do not put a real client email in this file.
-- Pass the values at run time (deploy/seed_dashboard_owner.sh does that):
--   psql -d sales_ops \
--     -v client_id=acme -v org_name='Acme' -v owner_email='owner@example.com' \
--     -v custom_domain='sales.example.com' \
--     -f sql/022_seed_dashboard_owner.sql
-- Always pass custom_domain (empty string is fine). An empty value does not
-- clear a hostname already stored for this org.
-- If the email is already a member, the role is left unchanged.
\set ON_ERROR_STOP on
INSERT INTO organizations (slug, name, custom_domain)
VALUES (
  lower(:'client_id'),
  :'org_name',
  NULLIF(lower(:'custom_domain'), '')
)
ON CONFLICT (slug) DO UPDATE
  SET name = EXCLUDED.name,
      custom_domain = CASE
        WHEN NULLIF(lower(:'custom_domain'), '') IS NULL THEN organizations.custom_domain
        ELSE NULLIF(lower(:'custom_domain'), '')
      END;

INSERT INTO users (org_id, email, role)
SELECT o.id, lower(:'owner_email'), 'owner'
FROM organizations o
WHERE o.slug = lower(:'client_id')
ON CONFLICT (org_id, email) DO NOTHING;
