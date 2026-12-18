# deploy/dashboards/

One generated Caddy snippet per client: `<client_id>.caddy`. Created by

```bash
python3 tools/build_workflows.py render <client_id>
```

when `client.jsonc` has `dashboard.webhook_path_token` set.
`deploy/Caddyfile` imports every file in this directory with `import /etc/caddy/dashboards/*.caddy` inside the n8n site (the folder is mounted read-only in `docker-compose.yml`). The glob does not include `hosts/`.

Each snippet serves `https://<n8n-host>/<client_id>/` behind a magic-link session for that client and forwards
`/<client_id>/api/data` to the client's workflow 07 webhook, adding the secret path token itself.

A client that sets `dashboard.custom_domain` also gets `hosts/<client_id>.caddy`, a site block for that hostname. See `hosts/README.md` and `deploy/DEPLOY.md`.

**Snippets contain the webhook token: they are gitignored. Never commit them.** This README and the `hosts/` placeholder are the committed files.
Copy the snippet to the server together with the client folder, then reload Caddy:

```bash
docker compose exec caddy caddy validate --config /etc/caddy/Caddyfile
docker compose exec caddy caddy reload --config /etc/caddy/Caddyfile
```
