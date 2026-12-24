# smoothsales

An open-source sales-process engine built on self-hosted [n8n](https://n8n.io). It keeps a B2B pipeline honest: the CRM (Attio) stays the single source of truth, n8n is the glue and the watchdog, and every event is written to an append-only Postgres log before anything acts on it.

- **One instance, many clients.** Each client has its own config (`clients/<id>/client.jsonc`), its own n8n credentials, its own Postgres role (row-level security) and its own rendered workflows.
- **Humans approve outbound.** Follow-ups are created as Gmail drafts. Sales email is not sent automatically. Sign-in links are the exception: one shared workflow sends those.
- **Model-agnostic AI.** LLM steps call any OpenAI-compatible `/chat/completions` endpoint configured per client.
- **No community nodes.** Attio and Apollo are called with the core HTTP Request node.

## Features

- Eight per-client n8n workflows, generated from `workflows/templates/`: an append-only event logger, a Slack error handler, calendar booking into Discovery call, follow-up drafts and nurture, Meet transcript to a CRM note, nightly reconciliation, a CRM stage-change guard, and the dashboard data API. One extra instance-wide workflow (`workflows/08-magic-link-email.json`) sends dashboard sign-in links.
- An idempotent Postgres log (`sql/001_event_log.sql`). A retried trigger with the same `(client_id, idempotency_key)` is a no-op.
- The stage guard logs the change, checks the transition and required fields, and posts violations to Slack. It does not undo a human edit.
- A flowchart KPI dashboard (`dashboard/`): hover a stage or arrow for counts, click for the deal list and any customer-facing message templates, and switch period (30 days, 90 days, YTD by default).
- One Compose stack in `deploy/docker-compose.yml`: n8n, Postgres 16, a small magic-link auth service, and Caddy with automatic HTTPS. Postgres, n8n, and the auth service are not published on the host.

## Multiple clients

One n8n instance serves every client. A client is a folder, `clients/<id>/`, made by copying `clients/example/` and editing `client.jsonc`. That folder is not committed.

Each client gets its own config, its own n8n credentials, its own rendered workflows, a Postgres role `ss_<id>` that row-level security limits to that client's rows, and a dashboard at `https://<your-domain>/<id>/` (or at `https://<custom-domain>/` when you set one). Access is a magic-link session for that client. Workflows read only `/files/clients/<id>/client.json` and call only that client's credentials.

Only `clients/README.md` and `clients/example/` are tracked. Real client folders, the workflows `tools/build_workflows.py` writes for them, and the generated Caddy snippets stay on the machine that runs them. See [clients/README.md](clients/README.md).

## Repository

| Path | What |
| --- | --- |
| `SPEC.md` | Design: every stage transition, event-log schema, error handling, reconciliation, security, costs |
| `workflows/templates/` | n8n workflow templates (valid JSON with `__TOKENS__`) |
| `tools/build_workflows.py` | Regenerates templates; renders a client's workflows from its config |
| `tools/dashboard_preview.py` | Local dashboard preview with sample data |
| `tools/validate.py` | Structural, token, secret and leak checks |
| `sql/` | Event-log schema (`001_event_log.sql`), per-client role script (`010_add_client.sql`), dashboard auth (`020`/`021`/`022`), and outreach ops (`030_dashboard_ops.sql`) |
| `deploy/` | Compose file (n8n + Postgres + Caddy), `.env.example`, `Caddyfile`, [DEPLOY.md](deploy/DEPLOY.md), backups |
| `dashboard/` | Shared KPI page (`index.html`, `app.js`, `messages.js`, `ops.js`, `styles.css`) |
| `clients/example/` | Fully commented sample client config |

## Deploy

Self-host on a fresh Ubuntu VPS (the steps in [deploy/DEPLOY.md](deploy/DEPLOY.md) assume Ubuntu 24.04 or Debian 12; a small Hetzner Cloud box is enough). This section is the path from an empty server to a running instance. Host firewall, smoke tests, the Attio webhook, and rollback are in [deploy/DEPLOY.md](deploy/DEPLOY.md).

### Prerequisites

- Docker Engine and the Compose plugin, so that `docker compose` works. Install from [Docker's Ubuntu guide](https://docs.docker.com/engine/install/ubuntu/).
- A DNS **A record** for a hostname such as `n8n.example.com` pointing at the server. Add an AAAA record as well if the server has IPv6. That hostname is `N8N_DOMAIN`.
- Ports **80** and **443** free for Caddy. It is the only service that publishes host ports (`80`, `443`, and `443/udp` in `deploy/docker-compose.yml`). n8n and Postgres stay on Docker networks and are not bound on the host. If another web server already uses 80/443, [deploy/DEPLOY.md](deploy/DEPLOY.md) explains how to skip the `caddy` service and proxy to n8n yourself.
- Python 3 for `tools/build_workflows.py` and `tools/dashboard_preview.py`. Both use the standard library only. Install it with `sudo apt install python3` if the image does not include it.
- SSH key access with sudo. API tokens (Attio, Apollo, Slack, Google OAuth, the LLM) are created later inside n8n, not in this repo.

`deploy/DEPLOY.md` also covers `ufw` (OpenSSH, 80/tcp, 443/tcp, 443/udp) and unattended upgrades. Docker-published ports bypass ufw, which is why only Caddy publishes ports.

### Clone

```bash
sudo mkdir -p /opt/smoothsales && sudo chown "$USER" /opt/smoothsales
git clone https://github.com/ppoirier-ai/smoothsales.git /opt/smoothsales
cd /opt/smoothsales
```

### Configure `.env`

```bash
cd /opt/smoothsales/deploy
cp .env.example .env
chmod 600 .env
openssl rand -base64 32
```

Run `openssl rand -base64 32` once per secret and edit `.env`:

| Variable | Set it to |
| --- | --- |
| `N8N_DOMAIN` | The hostname on the A record, for example `n8n.example.com` |
| `ACME_EMAIL` | Address Caddy gives to Let's Encrypt |
| `N8N_VERSION` | An n8n image tag you have tested. `.env.example` leaves this as `REPLACE_WITH_TESTED_VERSION` |
| `GENERIC_TIMEZONE` | IANA timezone for the instance. Each workflow also uses the client's timezone from `client.jsonc` |
| `POSTGRES_USER` | Admin role used for the first-boot init and for `sql/010_add_client.sql`. Default in the example is `ss_admin` |
| `POSTGRES_PASSWORD`, `N8N_DB_PASSWORD`, `N8N_ENCRYPTION_KEY` | Three different values from `openssl rand -base64 32` |

`N8N_ENCRYPTION_KEY` encrypts n8n's credential store. Keep a copy in a password manager. A restored database cannot decrypt credentials without the same key. Leave `EDITOR_BASIC_AUTH_USER` and `EDITOR_BASIC_AUTH_HASH` empty until you want the optional second lock in front of the editor (`deploy/Caddyfile`).

### Start the stack

The client role script in the next sections runs inside the Postgres container, so start the stack before it. From `deploy/`:

```bash
docker compose up -d
docker compose logs -f caddy n8n
```

Wait until Caddy has a certificate and n8n logs that the editor is accessible.

On the first start of an empty Postgres volume, `deploy/initdb/00-init.sh` creates the `n8n` database (owned by `N8N_DB_USER`) and the `sales_ops` database, then applies `sql/001_event_log.sql`.

### First n8n login

Open `https://<N8N_DOMAIN>` immediately and create the owner account. The first visitor becomes the owner. To put HTTP basic auth in front of the editor as well, set `EDITOR_BASIC_AUTH_USER` and `EDITOR_BASIC_AUTH_HASH` in `.env` (hash with `docker run --rm caddy:2 caddy hash-password --plaintext 'your-password'`), uncomment the `basic_auth` block in `deploy/Caddyfile`, and run `docker compose up -d` again. Webhook paths stay open; `/webhook-test/*` stays blocked.

### Add a client

Real client folders are gitignored, so this happens on the server (or on a workstation, after which you copy the folder to the server). From the repo root:

```bash
cp -r clients/example clients/<client_id>
```

`<client_id>` is lowercase and must equal the `client_id` field in the file. Do not use a name reserved in `tools/build_workflows.py` (`webhook`, `rest`, `api`, and the others listed there); the dashboard is served at `/<client_id>/` and those names collide with n8n.

Edit `clients/<client_id>/client.jsonc`:

- **Branding** (`branding`): `name`, `dashboard_title`, colours, arrow colours, and an optional logo. Put the logo file in `clients/<client_id>/public/` and point `branding.logo` at `assets/<filename>`. `null` shows the name as text. The page has no other colour source; see [dashboard/README.md](dashboard/README.md).
- **Stages** (`stages`): `title` must match the Attio status title exactly. Set each `crm_status_id`, plus `stuck_after_days`, `required_fields`, and `required_values` for the checks you want.
- **CRM IDs** (`crm`): `deal_object_id` and `stage_attribute_id` from Attio. Generate `crm.webhook_path_token` with `openssl rand -hex 16`. The Attio webhook URL is `https://<N8N_DOMAIN>/webhook/ss/<client_id>/<token>/attio`.
- Leave `n8n.event_logger_workflow_id`, `n8n.error_workflow_id`, and every `n8n.credentials.*.id` as placeholders until after the first import. Set each `n8n.credentials.*.name` to the name you will type in n8n. The example uses names like `example · Attio API`; replace the `example` prefix with this client's id.

Do not put API keys, OAuth tokens, or passwords in `client.jsonc`. It only names credentials.

Render the workflows:

```bash
python3 tools/build_workflows.py render <client_id>
```

That writes `clients/<client_id>/client.json` (comments stripped; this is the file n8n reads at `/files/clients/<client_id>/client.json`, with the dashboard layout embedded) and `clients/<client_id>/workflows/*.json` with this client's tokens filled in. `python3 tools/build_workflows.py templates` rewrites `workflows/templates/` from the builder; run it only when you change `tools/build_workflows.py`.

### Database role

From `deploy/`, with the stack already up:

```bash
PW=$(openssl rand -base64 24); echo "$PW"
docker compose exec -T postgres psql -U "$(grep ^POSTGRES_USER .env | cut -d= -f2)" -d sales_ops \
  -v client=<client_id> -v pw="$PW" -f /smoothsales-sql/010_add_client.sql
unset PW
```

`sql/010_add_client.sql` records the client in `ss_clients` and creates the login role `ss_<client_id>` with `SELECT` and `INSERT` on the event tables (no update or delete). The password is passed on the command line, goes into that client's n8n Postgres credential in the next step, and is not written into the repo. `compose` mounts `sql/` at `/smoothsales-sql` inside the Postgres container.

### Import workflows and create credentials

In n8n, open **Settings → Credentials** and create one set per client, named exactly as `n8n.credentials` in `client.jsonc`. Create them in n8n. Never commit them, and never paste the secret values into `client.jsonc`.

- **Postgres** (`<id> · Postgres sales_ops`): host `postgres`, database `sales_ops`, user `ss_<client_id>`, password from the previous step.
- **Attio API**: Header Auth, name `Authorization`, value `Bearer <Attio token>`.
- **Apollo API**: Header Auth, name `X-Api-Key`, value `<Apollo key>`.
- **LLM API**: Header Auth, name `Authorization`, value `Bearer <LLM key>`. The base URL and model names stay in `client.jsonc` under `llm`.
- **Agent webhook**: Header Auth for `agent.webhook_url`, or any placeholder if you leave that URL empty.
- **Slack**: Slack API, bot token with `chat:write`. Invite the bot to the channel in `notifications.slack_channel_id`.
- **Gmail, Google Calendar, Google Drive, Google Docs**: Google OAuth2, signed in as that client's mailbox. Redirect URL: `https://<N8N_DOMAIN>/rest/oauth2-credential/callback`.

Import `clients/<client_id>/workflows/00-event-logger.json` and `01-error-handler.json` (**Workflows → Import from file**). Copy both workflow ids from the browser URL, and every credential id, into `client.jsonc` → `n8n`. Render again:

```bash
python3 tools/build_workflows.py render <client_id>
```

Re-import all eight files under `clients/<client_id>/workflows/` so the nodes reference those credentials and the error workflow. Activate workflows 02 through 06. Leave 00 and 01 inactive: the others call them; they are not triggers. Workflow 07 is activated with the dashboard below. The smoke-test list (duplicate event, Slack error, stage change, booking, Gmail draft that must not be sent) is in [deploy/DEPLOY.md](deploy/DEPLOY.md).

### Dashboard

Each client is served at `https://<N8N_DOMAIN>/<client_id>/` from the same files in `dashboard/` (mounted read-only at `/srv/dashboard`). Branding and data differ per client. Access is a magic-link session for that client (any email domain). Optionally set `dashboard.custom_domain` (for example `sales.example.com`) so the same page is also served at `https://<custom-domain>/`. DNS, cookies, and link hosts are in [deploy/DEPLOY.md](deploy/DEPLOY.md).

1. In `client.jsonc` → `dashboard`, set `webhook_path_token` (`openssl rand -hex 16`). Leave `custom_domain` null until the hostname points at this server. Do not set it to the n8n hostname.
2. Render again. When the token is set, `tools/build_workflows.py` writes `deploy/dashboards/<client_id>.caddy`, `clients/<client_id>/workflows/07-dashboard-data-api.json`, and, if `custom_domain` is set, `deploy/dashboards/hosts/<client_id>.caddy`. Import workflow 07 and activate it. Import `workflows/08-magic-link-email.json` once for the instance (not per client) and seed the first owner with `deploy/seed_dashboard_owner.sh`.
3. If you rendered on another machine, copy `clients/<client_id>/` and the generated snippets to the server, then reload Caddy from `deploy/`:

   ```bash
   docker compose exec caddy caddy validate --config /etc/caddy/Caddyfile
   docker compose exec caddy caddy reload --config /etc/caddy/Caddyfile
   ```

Open `https://<N8N_DOMAIN>/<client_id>/` and request a sign-in link. The page calls `./api/data`. The generated snippet checks the session and adds the path token before forwarding to workflow 07, so the browser never sees the token. `deploy/Caddyfile` answers `/webhook/ss/<client_id>/dashboard` with 404. Snippets contain the token; `deploy/dashboards/*` is gitignored except the READMEs and `hosts/zz-empty.caddy`.

Owners and admins invite teammates from the dashboard. Members cannot. A session for one client is rejected on another client's path or hostname.

### Local dashboard preview

No Docker, n8n, or CRM:

```bash
python3 tools/dashboard_preview.py <client_id> --out dashboard-preview --serve 8800
```

Open `http://127.0.0.1:8800/<client_id>/`. The script writes sample deals that follow that client's stages and transitions, and the page shows a **Sample data** badge (`"sample": true`). `dashboard-preview/` is gitignored. Pass `--payload saved-api-response.json` to preview a real workflow 07 response. Browsers block `fetch` on `file://`, so use `--serve` rather than opening `index.html` directly. Schema and theming notes are in [dashboard/README.md](dashboard/README.md).

### Backups

`deploy/backup.sh` loads `deploy/.env`, runs `pg_dump -Fc` for the `n8n` and `sales_ops` databases, and writes the dumps to `/var/backups/smoothsales` (override with `BACKUP_DIR`). Files matching `*.dump` older than 14 days are deleted. The directory is created mode `700`.

```bash
sudo crontab -e
# 30 3 * * * /opt/smoothsales/deploy/backup.sh >> /var/log/smoothsales-backup.log 2>&1
```

Copy `/var/backups/smoothsales` off the server, and keep `N8N_ENCRYPTION_KEY` with that copy. `deploy/DEPLOY.md` describes restoring with `pg_restore` using the same `.env`.

### Updating

- **This repo.** `git pull` in `/opt/smoothsales`. If `deploy/docker-compose.yml` or `deploy/Caddyfile` changed, run `docker compose up -d` from `deploy/`.
- **n8n.** Read the release notes, set `N8N_VERSION` in `deploy/.env`, then `docker compose pull && docker compose up -d`. After import, re-check node parameters that differ between n8n versions (Google Calendar time range, Gmail draft thread id); `deploy/DEPLOY.md` calls these out in the smoke tests.
- **A client.** Edit `client.jsonc` and run `python3 tools/build_workflows.py render <client_id>` again. Copy the folder to the server if you rendered somewhere else. Stages, fields, prompts, and the other values the workflows read from `client.json` at runtime are picked up on the next run. Values baked in at render time — credential ids and names, the event-logger and error-workflow ids, cron expressions, the calendar id, and the webhook tokens — need that re-render and a re-import of `clients/<client_id>/workflows/`. So does any change under `workflows/templates/`.

To remove a client, deactivate its workflows, delete its credentials in n8n, and run `ALTER ROLE ss_<id> NOLOGIN`. Existing log rows stay. The log is append-only.

### Security

API keys, OAuth tokens, database passwords, and `N8N_ENCRYPTION_KEY` live only in `deploy/.env` (mode 600, not committed) and in n8n's credential store. `client.jsonc` stores credential names and ids, not the secrets. `deploy/docker-compose.yml` sets `N8N_BLOCK_ENV_ACCESS_IN_NODE=true`, so a workflow cannot read those environment variables, and it mounts `clients/` read-only at `/files/clients`. Do not commit `.env`, `clients/<your_id>/`, `deploy/dashboards/*.caddy`, `credentials/`, or `secrets/`.

Webhook path tokens are written only into the gitignored client folder and the generated Caddy snippets. Treat them as secrets as well: they are not in git, and the dashboard token is added by Caddy rather than sent to the browser. Do not commit real client emails; the owner seed takes the address as an argument.

License: Apache-2.0 (see `LICENSE`).
