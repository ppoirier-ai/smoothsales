# Deploying smoothsales

Target: one Linux VPS (Ubuntu 24.04 or Debian 12 tested assumptions), Docker, a subdomain such as `n8n.example.com`. One instance serves any number of clients.

## 0. What you need first

- Server IP, SSH access with a key (no passwords), sudo.
- A DNS **A record** for the n8n subdomain pointing at the server (and AAAA if you use IPv6).
- Ports **80 and 443 free**. If another web server already uses them, skip the `caddy` service and add the site block from `Caddyfile` to your existing proxy, pointing at `127.0.0.1:5678` (then publish n8n as `127.0.0.1:5678:5678`).
- Per client: Attio API token, Apollo API key (master key for contacts search), Slack bot token and channel ID, Google OAuth client (Gmail, Calendar, Drive, Docs) for the client's mailbox, LLM API key and base URL.

## 1. Prepare the server

```bash
ssh <user>@<server>
sudo apt update && sudo apt -y upgrade && sudo apt -y install ca-certificates curl git ufw unattended-upgrades
# Docker Engine + compose plugin: follow https://docs.docker.com/engine/install/
sudo ufw allow OpenSSH && sudo ufw allow 80/tcp && sudo ufw allow 443/tcp && sudo ufw allow 443/udp && sudo ufw enable
# SSH hardening (keys only): set PasswordAuthentication no in /etc/ssh/sshd_config, then
sudo systemctl reload ssh
```

Note: Docker-published ports bypass ufw rules; that is why only Caddy publishes ports here.

## 2. Get the code and create .env

```bash
sudo mkdir -p /opt/smoothsales && sudo chown $USER /opt/smoothsales
git clone https://github.com/<org>/smoothsales.git /opt/smoothsales
cd /opt/smoothsales/deploy
cp .env.example .env && chmod 600 .env
openssl rand -base64 32   # run once per secret; paste into POSTGRES_PASSWORD, N8N_DB_PASSWORD, N8N_ENCRYPTION_KEY
nano .env                 # set N8N_DOMAIN, ACME_EMAIL, N8N_VERSION (a tested stable tag), GENERIC_TIMEZONE
```

Store `N8N_ENCRYPTION_KEY` offline (password manager). Without it, stored credentials cannot be decrypted after a restore.

## 3. Copy client configs (never via git)

From your workstation, for each client:
```bash
python3 tools/build_workflows.py render <client_id>
scp -r clients/<client_id> <user>@<server>:/opt/smoothsales/clients/
```

## 4. Start

```bash
cd /opt/smoothsales/deploy
docker compose up -d
docker compose logs -f caddy n8n   # wait for the certificate and "Editor is now accessible"
```

**Immediately** open `https://<N8N_DOMAIN>` and create the owner account (the first visitor becomes owner). Optionally enable the `basic_auth` block in `Caddyfile` and `docker compose restart caddy`. That lock is only for the n8n editor. Dashboard access is magic-link, described in section 7.

On first start Postgres runs `initdb/00-init.sh`, which creates the `n8n` and `sales_ops` databases, applies `sql/001_event_log.sql`, creates the `ss_auth` role when `AUTH_DB_PASSWORD` is set, and applies `sql/020_dashboard_auth.sql` plus `sql/030_dashboard_ops.sql`. An existing volume does not re-run initdb; apply `sql/021_auth_role.sql`, `sql/020_dashboard_auth.sql`, and `sql/030_dashboard_ops.sql` yourself (section 7).

## 5. Add a client

1. Database role (password generated on the spot, used once):
   ```bash
   PW=$(openssl rand -base64 24); echo "$PW"   # copy it for step 2
   docker compose exec -T postgres psql -U "$(grep ^POSTGRES_USER .env | cut -d= -f2)" -d sales_ops \
     -v client=<client_id> -v pw="$PW" -f /smoothsales-sql/010_add_client.sql
   unset PW
   ```
2. n8n credentials (Settings → Credentials), named exactly as in `client.jsonc` → `n8n.credentials`:
   - `<id> · Postgres sales_ops`: host `postgres`, db `sales_ops`, user `ss_<client_id>`, the password from step 1.
   - `<id> · Attio API`: Header Auth, name `Authorization`, value `Bearer <Attio token>`.
   - `<id> · Apollo API`: Header Auth, name `X-Api-Key`, value `<Apollo key>`.
   - `<id> · LLM API`: Header Auth, name `Authorization`, value `Bearer <LLM key>`.
   - `<id> · Agent webhook`: Header Auth for the agent endpoint (or any placeholder if unused).
   - `<id> · Slack`: Slack API (bot token with `chat:write`; invite the bot to the channel).
   - `<id> · Gmail`, `· Google Calendar`, `· Google Drive`, `· Google Docs`: Google OAuth2, signed in as the client mailbox. Redirect URL: `https://<N8N_DOMAIN>/rest/oauth2-credential/callback`.
3. Import `clients/<id>/workflows/00-event-logger.json` and `01-error-handler.json` (Workflows → Import from file). Copy their workflow IDs from the URL.
4. Put the two IDs and every credential ID (from the credential URL) into `client.jsonc` → `n8n`, set `crm.webhook_path_token` (`openssl rand -hex 16`), re-render, copy to the server again, and re-import all seven workflows (replace 00/01 too so they reference the right credentials).
5. Attio webhook: Attio → Workspace settings → Developers → Webhooks → new webhook to `https://<N8N_DOMAIN>/webhook/ss/<client_id>/<webhook_path_token>/attio` for `record.created` and `record.updated` on Deals. (Or `POST https://api.attio.com/v2/webhooks`.)
6. Smoke tests, with automation off for real deals (tick `automation_paused` on everything except one test deal):
   - Run 00 manually with a pinned item → a row in `sales_events`; run again → `duplicate = true`.
   - Throw an error in a copy of any workflow → Slack alert + row in `automation_errors`.
   - Change the test deal's stage in Attio → `06` logs `stage_changed` with the KPI label.
   - Book a test call on the booking page from an outside address → test deal moves to Discovery call.
   - Run `03` and `05` manually; check the Gmail draft (it must not be sent) and the Slack digest.
   - Check node parameters that differ between n8n versions (Google Calendar *Get many* time range, Gmail draft thread ID) after import.
7. Activate 02–06. Keep 00 and 01 inactive (they are called, not triggered).

## 6. Operations

- Backups: `sudo crontab -e` → `30 3 * * * /opt/smoothsales/deploy/backup.sh >> /var/log/smoothsales-backup.log 2>&1`. Copy `/var/backups/smoothsales` off the server.
- Upgrade n8n: read release notes, bump `N8N_VERSION`, `docker compose pull && docker compose up -d`, rerun smoke tests.
- Update a client: edit `client.jsonc`, re-render, `scp` the folder; config changes are picked up on the next run (no re-import), template changes need a re-import.
- Remove a client: deactivate its workflows, delete its credentials, `ALTER ROLE ss_<id> NOLOGIN;` (log rows stay; the log is append-only).
- Rollback: `docker compose down`, restore the dumps with `pg_restore`, start again with the same `.env`.

## 7. KPI dashboard

Each client gets a dashboard at `https://<N8N_DOMAIN>/<client_id>/`. The same page can also live at a hostname you choose, such as `https://sales.example.com/`. All clients share `dashboard/` (mounted read-only at `/srv/dashboard`). Branding and data differ. Access is a magic-link session for that client only. Any email domain is allowed. There is no per-client password list.

Optional customer-facing copy (emails, replies, and similar templates) lives in `client.jsonc` under `dashboard.messages`, keyed by flowchart node id. Re-render to copy those arrays onto the layout nodes inside `client.json`. Workflow 07 already returns the layout, so this is a config change: copy the folder to the server and let the dashboard cache expire. No workflow re-import. The page shows an envelope mark on those nodes and a Messages tab in the drill-down. Schema: `dashboard/README.md`.

The n8n editor (`/`, `/rest/*`) and webhooks (`/webhook/*`, `/webhook-waiting/*`) are unchanged. `/webhook/ss/*/dashboard` stays 404, so the data webhook is only reached through the dashboard.

### Auth schema and the first owner

Set `AUTH_DB_PASSWORD` in `deploy/.env` before the first boot (`openssl rand -base64 24`). Initdb creates role `ss_auth` and the tables. On a volume that already exists:

```bash
cd /opt/smoothsales/deploy
docker compose exec -T postgres psql -q -U "$(grep ^POSTGRES_USER .env | cut -d= -f2)" -d postgres \
  -v pw="$(grep ^AUTH_DB_PASSWORD .env | cut -d= -f2-)" -f /smoothsales-sql/021_auth_role.sql
docker compose exec -T postgres psql -U "$(grep ^POSTGRES_USER .env | cut -d= -f2)" -d sales_ops \
  -f /smoothsales-sql/020_dashboard_auth.sql
docker compose exec -T postgres psql -U "$(grep ^POSTGRES_USER .env | cut -d= -f2)" -d sales_ops \
  -f /smoothsales-sql/030_dashboard_ops.sql
```

`021` does not rotate a password that is already set. Re-run `020` any time; it only adds missing objects. Then seed the owner (the email is an argument, never a line in git):

```bash
./seed_dashboard_owner.sh <client_id> 'Example Co' owner@example.com
# optional hostname, lowercase, no scheme or path:
./seed_dashboard_owner.sh <client_id> 'Example Co' owner@example.com sales.example.com
```

An empty custom domain leaves a hostname that is already stored. Seeding again does not change an existing member's role. Invite teammates from the dashboard after that (owners and admins only).

### Mail

`MAILER_PROVIDER` selects how sign-in links are sent:

| Value | Use |
|---|---|
| `n8n_webhook` | Production default. POST `{to, subject, html, text}` to the workflow below. |
| `smtp` | STARTTLS (`SMTP_TLS=starttls`), implicit TLS (`ssl`), or `none`. |
| `resend` | `RESEND_API_KEY` and `MAIL_FROM`. |
| `console` | Writes the link to the auth container logs. Private machines only. |

Import `workflows/08-magic-link-email.json` **once** for the whole instance (it is not rendered per client). Create two n8n credentials and attach them before activating it:

- Header Auth, name `smoothsales · Magic link webhook`. The header value is the same secret as `MAILER_WEBHOOK_TOKEN` (`openssl rand -hex 32`).
- Gmail OAuth2, name `smoothsales · Gmail (magic links)`, on a mailbox that is allowed to send.

Set `MAILER_WEBHOOK_URL=http://n8n:5678/webhook/ss/mailer/magic-link`. This workflow sends mail. Sales follow-ups stay Gmail drafts.

`MAGIC_LINK_ORIGIN` controls the link host:

- `auto` (default): a login on `https://<N8N_DOMAIN>/<client_id>/` links back there. A login on the custom hostname links to `https://<custom_domain>/`.
- `custom`: always `https://<custom_domain>/` when the org has one. Use this to send the new host before you stop using the path URL.
- `base`: always `PUBLIC_BASE_URL` (`https://<N8N_DOMAIN>`).

Links last 15 minutes, work once, and are stored only as a SHA-256 hash. The session cookie is host-only (`HttpOnly`, `Secure`, `SameSite=Lax`, no `Domain` attribute), so a session for one hostname is not sent to another.

### Path on the n8n host

1. In `clients/<client_id>/client.jsonc` → `dashboard`, set `webhook_path_token` (`openssl rand -hex 16`). Leave `custom_domain` null until DNS is ready.
2. `python3 tools/build_workflows.py render <client_id>` writes `deploy/dashboards/<client_id>.caddy` and `clients/<client_id>/workflows/07-dashboard-data-api.json`. Import 07 into n8n and activate it.
3. Copy the client folder and `deploy/dashboards/<client_id>.caddy` to the server, then
   `docker compose exec caddy caddy validate --config /etc/caddy/Caddyfile && docker compose exec caddy caddy reload --config /etc/caddy/Caddyfile`.
4. Open `https://<N8N_DOMAIN>/<client_id>/`. The browser calls `./api/data` and `/auth/*` on that host. Caddy checks the session (`X-Auth-Org` is that client) and adds the webhook token, so the browser never sees it.

The generated snippet contains the webhook token and is gitignored.

### Custom hostname

When you want `https://sales.example.com/` (or `sales.<client>.com`) as well as the path above:

1. Set `dashboard.custom_domain` in `client.jsonc` to that hostname. Do not set it to `N8N_DOMAIN`. Two site blocks for the same name keep Caddy from starting.
2. Re-render. That also writes `deploy/dashboards/hosts/<client_id>.caddy`, a separate site block imported outside the n8n site. Copy it to the server with the path snippet and reload Caddy.
3. Seed the same hostname (`CUSTOM_DOMAIN` or the fourth argument of `seed_dashboard_owner.sh`) so the auth service recognizes the `Host` header. The value in Postgres and the Caddy site block must match. If they disagree, requests fail closed.
4. DNS: an A record (and AAAA if you use IPv6) for `sales.example.com` pointing at this server. Caddy requests a certificate when the name resolves here. Until then, keep using `https://<N8N_DOMAIN>/<client_id>/`.
5. Open `https://sales.example.com/`. The dashboard is at `/`. `/auth/*` is proxied to the auth service. `/api/data` and `/assets/*` require a session for that client. A session minted for another org, or for this org on the n8n host, is not accepted here.

`deploy/dashboards/hosts/zz-empty.caddy` is a comment-only placeholder so the import matches before any client has a custom domain. Do not delete it. Generated host files are gitignored.

To drop a hostname, set `custom_domain` back to null, re-render, remove the host file on the server, and reload Caddy. Clear the column in Postgres if you want the name free for another org (`UPDATE organizations SET custom_domain = NULL WHERE slug = '<client_id>'`).

Logo files go in `clients/<client_id>/public/`.
Local preview with sample data has no auth service: `python3 tools/dashboard_preview.py <client_id> --serve` (see `dashboard/README.md`). `/auth/me` failing there hides the account bar.
