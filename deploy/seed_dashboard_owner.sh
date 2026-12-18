#!/usr/bin/env bash
# Idempotent dashboard owner. Does not print the database password.
# An empty custom domain leaves a hostname that is already stored.
#
#   ./seed_dashboard_owner.sh acme 'Acme' owner@example.com
#   ./seed_dashboard_owner.sh acme 'Acme' owner@example.com sales.example.com
#   CLIENT_ID=acme ORG_NAME='Acme' OWNER_EMAIL=owner@example.com \
#     CUSTOM_DOMAIN=sales.example.com ./seed_dashboard_owner.sh
set -euo pipefail
cd "$(dirname "$0")"
if [[ -f .env ]]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi
if [[ $# -ge 1 ]]; then CLIENT_ID="$1"; fi
if [[ $# -ge 2 ]]; then ORG_NAME="$2"; fi
if [[ $# -ge 3 ]]; then OWNER_EMAIL="$3"; fi
if [[ $# -ge 4 ]]; then CUSTOM_DOMAIN="$4"; fi
: "${CLIENT_ID:?set CLIENT_ID or pass the client id}"
: "${ORG_NAME:?set ORG_NAME or pass the organization name}"
: "${OWNER_EMAIL:?set OWNER_EMAIL or pass the owner email}"
: "${POSTGRES_USER:?POSTGRES_USER is missing from deploy/.env}"
CUSTOM_DOMAIN="${CUSTOM_DOMAIN:-}"
REPO_ROOT="$(cd .. && pwd)"

eval "$(
  REPO_ROOT="$REPO_ROOT" CLIENT_ID="$CLIENT_ID" ORG_NAME="$ORG_NAME" \
    OWNER_EMAIL="$OWNER_EMAIL" CUSTOM_DOMAIN="$CUSTOM_DOMAIN" \
  python3 - <<'PY'
import os, shlex, sys
sys.path.insert(0, os.environ["REPO_ROOT"])
from auth.ids import clean_org_name, normalize_email, normalize_hostname, normalize_slug
try:
    slug = normalize_slug(os.environ.get("CLIENT_ID", ""))
    name = clean_org_name(os.environ.get("ORG_NAME", ""))
    email = normalize_email(os.environ.get("OWNER_EMAIL", ""))
    raw = (os.environ.get("CUSTOM_DOMAIN") or "").strip()
    domain = normalize_hostname(raw) if raw else ""
except ValueError as exc:
    print("seed failed: %s" % exc, file=sys.stderr)
    sys.exit(2)
print("CLIENT_ID=%s" % shlex.quote(slug))
print("ORG_NAME=%s" % shlex.quote(name))
print("OWNER_EMAIL=%s" % shlex.quote(email))
print("CUSTOM_DOMAIN=%s" % shlex.quote(domain))
PY
)"

exists="$(docker compose exec -T postgres psql -q -tA -U "$POSTGRES_USER" -d sales_ops \
  -c "SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'organizations'")"
if [[ "$exists" != "1" ]]; then
  echo "organizations is missing. On an existing volume apply sql/021_auth_role.sql then sql/020_dashboard_auth.sql." >&2
  exit 1
fi

docker compose exec -T postgres psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d sales_ops \
  -v client_id="$CLIENT_ID" \
  -v org_name="$ORG_NAME" \
  -v owner_email="$OWNER_EMAIL" \
  -v custom_domain="$CUSTOM_DOMAIN" \
  -f /smoothsales-sql/022_seed_dashboard_owner.sql

echo "seeded slug=${CLIENT_ID} custom_domain=${CUSTOM_DOMAIN:-<unchanged>}"
