"""Idempotent owner seed.

  CLIENT_ID=acme ORG_NAME='Acme' OWNER_EMAIL=owner@example.com python -m auth.seed
  python -m auth.seed --client-id acme --org-name Acme --owner-email owner@example.com
  python -m auth.seed --client-id acme --org-name Acme --owner-email owner@example.com \\
      --custom-domain sales.example.com

An empty custom domain leaves the stored hostname unchanged.

Does not change the role of an email that is already a member. Does not print
the database password. The shell helper deploy/seed_dashboard_owner.sh runs the
same upsert through psql and is the usual path on a server.
"""
import argparse
import os
import sys

from auth.ids import clean_org_name, normalize_email, normalize_hostname, normalize_slug


def seed_owner(store, client_id, org_name, owner_email, custom_domain=None):
    slug = normalize_slug(client_id)
    name = clean_org_name(org_name)
    email = normalize_email(owner_email)
    domain = None
    if custom_domain is not None and str(custom_domain).strip() != "":
        domain = normalize_hostname(custom_domain)
    org, user, created = store.ensure_owner(slug, name, email, custom_domain=domain)
    return {
        "slug": org.slug,
        "org_name": org.name,
        "email": user.email,
        "role": user.role,
        "created": created,
        "custom_domain": org.custom_domain,
    }


def parse_args(argv, env):
    parser = argparse.ArgumentParser(prog="python -m auth.seed")
    parser.add_argument("--client-id", default=env.get("CLIENT_ID"))
    parser.add_argument("--org-name", default=env.get("ORG_NAME"))
    parser.add_argument("--owner-email", default=env.get("OWNER_EMAIL"))
    parser.add_argument("--custom-domain", default=env.get("CUSTOM_DOMAIN"))
    args = parser.parse_args(argv)
    missing = [name for name, value in (
        ("CLIENT_ID", args.client_id),
        ("ORG_NAME", args.org_name),
        ("OWNER_EMAIL", args.owner_email),
    ) if not value]
    if missing:
        parser.error("set %s (flag or environment)" % ", ".join(missing))
    return args


def main(argv=None, env=None, store=None):
    env = os.environ if env is None else env
    args = parse_args(list(sys.argv[1:] if argv is None else argv), env)
    if store is None:
        from auth.server import postgres_store_from_env
        store = postgres_store_from_env(env)
        store.wait_until_ready()
    try:
        result = seed_owner(
            store, args.client_id, args.org_name, args.owner_email, args.custom_domain,
        )
    except ValueError as exc:
        print("seed failed: %s" % exc, file=sys.stderr)
        return 2
    print(
        "seeded slug=%s email=%s role=%s created=%s custom_domain=%s"
        % (
            result["slug"],
            result["email"],
            result["role"],
            "true" if result["created"] else "false",
            result["custom_domain"] or "",
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
