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

**Immediately** open `https://<N8N_DOMAIN>` and create the owner account (the first visitor becomes owner). Optionally enable the `basic_auth` block in `Caddyfile` and `docker compose restart caddy`.

On first start Postgres runs `initdb/00-init.sh`, which creates the `n8n` and `sales_ops` databases and applies `sql/001_event_log.sql`.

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

Each client gets its own dashboard at `https://<N8N_DOMAIN>/<client_id>/`, behind its own basic-auth logins.
All clients share the same page files (`dashboard/`, mounted read-only at `/srv/dashboard`); only the data and branding differ.

1. In `clients/<client_id>/client.jsonc` → `dashboard`: set `webhook_path_token` (`openssl rand -hex 16`) and add logins under
   `auth.users`. Store bcrypt **hashes only**, made with `docker run --rm caddy:2 caddy hash-password --plaintext 'your-password'`.
2. `python3 tools/build_workflows.py render <client_id>` writes `deploy/dashboards/<client_id>.caddy` and
   `clients/<client_id>/workflows/07-dashboard-data-api.json`. Import 07 into n8n and activate it.
3. Copy both generated files to the server (`clients/<client_id>/` and `deploy/dashboards/`), then
   `docker compose exec caddy caddy validate --config /etc/caddy/Caddyfile && docker compose exec caddy caddy reload --config /etc/caddy/Caddyfile`.
4. Open `https://<N8N_DOMAIN>/<client_id>/` and log in. The browser calls `/<client_id>/api/data`; Caddy adds the secret token and
   forwards to workflow 07, so the token never reaches the browser. The direct webhook path `/webhook/ss/*/dashboard` returns 404.

The generated snippets contain password hashes and the webhook token: they are gitignored, never commit them.
To change or revoke a login, edit `auth.users`, re-render, copy and reload. Custom logo files go in `clients/<client_id>/public/`.

To use a shipped theme instead of per-client colours, set `branding.theme` in `client.jsonc`. `"kineticarc"` selects `dashboard/themes/kineticarc/` (Concrete background and Mill White type by default). `"surface": "light"` selects the Mill White surface of that same pack. The official lockup ships in the theme folder, which is part of the dashboard mount, so it does not go in the gitignored client folder. Set `branding.customize` to `true` only when this client's own `colors`, `roles`, and `arrows` should replace the pack.

Local preview with sample data: `python3 tools/dashboard_preview.py <client_id> --serve` (see `dashboard/README.md`). If `clients/kineticarc/` is not on the machine, `python3 tools/dashboard_preview.py kineticarc --out dashboard-preview` uses the committed preview config.
