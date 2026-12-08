# deploy/dashboards/

One generated Caddy snippet per client: `<client_id>.caddy`. Created by

```bash
python3 tools/build_workflows.py render <client_id>
```

when `client.jsonc` has `dashboard.webhook_path_token` set and at least one `dashboard.auth.users` entry with a bcrypt hash.
`deploy/Caddyfile` imports every file here with `import /etc/caddy/dashboards/*.caddy` (the folder is mounted read-only in `docker-compose.yml`).

Each snippet serves `https://<domain>/<client_id>/` behind that client's own basic-auth logins and forwards
`/<client_id>/api/data` to the client's workflow 07 webhook, adding the secret path token itself.

**Snippets contain password hashes and the webhook token: they are gitignored. Never commit them.** Only this README is committed.
Copy the snippet to the server together with the client folder, then reload Caddy:

```bash
docker compose exec caddy caddy validate --config /etc/caddy/Caddyfile
docker compose exec caddy caddy reload --config /etc/caddy/Caddyfile
```
