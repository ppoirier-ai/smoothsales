# deploy/dashboards/hosts/

One generated Caddy **site block** per client that sets `dashboard.custom_domain`: `<client_id>.caddy`.
Created by:

```bash
python3 tools/build_workflows.py render <client_id>
```

`deploy/Caddyfile` imports these at the top level (`import /etc/caddy/dashboards/hosts/*.caddy`), outside the n8n site.
Each file serves that hostname at `/` (magic-link session for that client) and proxies `/auth/*` to the auth service.
`zz-empty.caddy` is a comment-only placeholder so the glob still matches when no client has a custom domain.

**Generated files contain the dashboard webhook token: they are gitignored. Never commit them.**
Copy `<client_id>.caddy` to the server with the path snippet in `deploy/dashboards/`, then reload Caddy.
Point DNS for the hostname at this server before relying on it. Setup steps are in `deploy/DEPLOY.md`.
