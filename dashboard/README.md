# KPI dashboard

A flowchart-style sales KPI dashboard: one page (`index.html`, `app.js`, `messages.js`, `ops.js`, `styles.css`) shared by every client.
Each client gets its own data, layout and branding from its config, and is served at `/<client_id>/` on the n8n host.
The same files also serve at `/` on a client hostname (`dashboard.custom_domain`). Data is always the relative URL `./api/data`.
Sign-in calls are host-root (`/auth/me`, `/auth/logout`, `/auth/members`, `/auth/invite`, `/auth/ops`), so they hit the auth service on either host.
A 401 from `./api/data` sends the browser to `/auth/login` and does not fall through to `data.json`.

- **Hover** a stage or arrow to see its tooltip (deals now, value, avg days in stage, stuck, entered/left; conversion and moved deals for arrows). A node with message templates adds one line, for example `2 message templates — click to view`.
- **Click** a stage or arrow to open the drill-down drawer: the list of deals, with search, sorting and a CRM link. If that node has message templates, a **Deals | Messages** switch sits under the stats. Nodes with no templates keep the deal list only. Click a deal row for contact intelligence, owner assignment, and Claim.
- **My Tasks** (left nav) lists leads assigned to the signed-in user and unassigned leads. **Grab next lead** claims the next open lead. Claims are org-scoped and atomic so two reps cannot take the same lead.
- A compact funnel strip above the flowchart shows happy-path conversion. Low conversion or stalled volume is highlighted on the strip and on the canvas.
- **Period selector** (top right): 30 days / 90 days / YTD by default. Sets `?period=<id>` in the URL.
- `?data=<url>` loads a payload from another URL; `?source=static` skips the API and reads `./data.json`; `?source=api` requires `./api/data`.

## Data sources

| Mode | Where the payload comes from |
|---|---|
| Production | `./api/data`: Caddy forwards to the client's n8n workflow 07 (`workflows/templates/07-dashboard-data-api.json`), which reads the CRM and the event log. |
| Static preview | `./data.json` next to the page, generated with sample data (below). The page tries `./api/data` first, then `./data.json`. |

## Static-file preview (no server, no CRM, no n8n)

```bash
python3 tools/dashboard_preview.py <client_id> --out dashboard-preview --serve 8800
# open http://127.0.0.1:8800/<client_id>/
```

This writes `dashboard-preview/<client_id>/` with the dashboard files, `assets/` (from `clients/<client_id>/public/`) and
`data.json` of random sample deals that follow the client's own stages and transitions. Sample payloads carry
`"sample": true`, which shows the **Sample data** badge. Use `--payload saved-api-response.json` to preview a real
workflow 07 response instead. `dashboard-preview/` is gitignored. Browsers block `fetch` on `file://`, so use the small
HTTP server (`--serve`) rather than opening `index.html` directly.

## Data JSON schema (schema_version 1)

```jsonc
{
  "schema_version": 1,
  "generated_at": "2026-12-08T02:02:46Z",   // "now" for period and days-in-stage maths
  "sample": true,                           // true = show the "Sample data" badge
  "source": "sample",                       // "sample" | "api"
  "client": { "id": "...", "display_name": "...", "timezone": "Asia/Makassar" },
  "branding": { ... },                      // copy of client.jsonc "branding" (see Theming)
  "dashboard": {
    "currency": "USD",
    "crm_link_label": "CRM",                // label of the per-deal CRM link in the drawer
    "periods": [ { "id": "30d", "label": "30 days" }, { "id": "90d", "label": "90 days" }, { "id": "ytd", "label": "YTD" } ],
    "default_period": "90d",
    "headline": {                           // the three header numbers
      "pipeline_stages": ["..."],           // stages counted as open pipeline (current snapshot)
      "won_stages": ["..."],                // win rate: deals that moved INTO these in the period
      "lost_stages": ["..."],
      "lead_stage": "...",
      "new_leads": "created"                // deals created in the period
    },
    "layout": {                             // the flowchart drawing (clients/<id>/dashboard-layout.json)
      "canvas": { "width": 1560, "height": 944 },
      "nodes": [ { "id": "contacted", "role": "presale", "x": 320, "y": 182, "w": 260, "h": 50,
                   "lines": ["Contacted"], "metric": { "type": "stage", "stage": "Contacted" },
                   "messages": [ { "id": "touch-1-intro", "label": "Touch 1 — Intro email", "channel": "email", "trigger": "Day 0", "subject": "Hello {{first_name}}", "body": "Hi {{first_name}}", "sample_values": { "first_name": "Jordan" } } ] } ],
      "edges": [ { "id": "lead__contacted", "points": [[390, 158], [450, 182]], "type": "happy",
                   "label": "List-to-contacted rate", "label_box": [600, 161, 709, 178],
                   "metric": { "type": "transition", "from_stage": "...", "to_stage": "..." } } ],
      "annotations": [], "legend_at": [0, 0], "legend": []
    }
  },
  "stages_config": [ { "title": "...", "stuck_after_days": 30 } ],   // stuck thresholds per stage
  "deals": [ {                               // one row per deal, current state
      "id": "...", "name": "...", "stage": "...",
      "stage_entered_at": "...Z", "created_at": "...Z",
      "owner": "...", "value": 25000,        // value may be null
      "next_step": "...", "next_step_date": "2026-12-14",
      "source_channel": "...", "deal_type": "...", "referral_status": "...",
      "crm_url": "https://..." } ],
  "stage_changes": [ {                       // one row per stage move (from the event log)
      "deal_id": "...", "from_stage": "...", "to_stage": "...",
      "occurred_at": "...Z", "kpi": "...", "event_type": "stage_changed" } ],
  "unmapped_stages": []                      // CRM stages not in the client config
}
```

**Message templates.** Optional. Author them in `clients/<client_id>/client.jsonc` under `dashboard.messages`, keyed by layout node id. `tools/build_workflows.py render` and `tools/dashboard_preview.py` copy each array onto that node's `messages` and drop the side map, so workflow 07 (which already returns `dashboard.layout`) and static `data.json` expose the same shape. A node with at least one template gets a small envelope mark on the flowchart and a Messages tab in the drawer. The drawer does not render template strings as HTML.

Each template object:

| Field | Required | Meaning |
|---|---|---|
| `id` | yes | Stable id, unique within the node |
| `label` | yes | Short name, for example `Touch 1 — Intro email` |
| `channel` | yes | `email`, `linkedin`, `sms`, `calendar`, `call`, `slack`, or `voice` |
| `trigger` | yes | Short timing note, for example `Day 3 if no reply` |
| `touchpoint` | no | Sequence number, 1–7 in the example contacted cadence |
| `day_offset` | no | Days after the sequence starts |
| `active` | no | `false` keeps the template visible but unused. Default `true` |
| `subject` | no | Email subject. Omit for channels that have none |
| `body` | yes | Plain text. Blank lines start paragraphs. `{{variable}}` is a placeholder |
| `sample_values` | no | Map of variable name → example string or number, used by the Example toggle |
| `notes` | no | One coaching line under the body |

Owners and admins can edit, activate, and reset templates. Overrides are stored per organization in Postgres (`sql/030_dashboard_ops.sql`) and served from `/auth/ops`. Members can view templates and work leads. Static preview (`tools/dashboard_preview.py`) is interactive in the browser and does not persist.

`dashboard.node_settings` holds per-node handling (`manual` / `automated`). Human steps such as Site visit show “no message template”. The optional `ai_voice` node defaults `test_share_pct` to 20. Live dialing stays off until an external telephony/voice provider is configured.

The Example toggle also fills a few generic defaults (`first_name` → Jordan, `company` → Acme, `booking_link` → `https://example.com/book`, and similar) when `sample_values` omits that name. See `clients/example/client.jsonc`.

**Metrics.** A node's `metric.type` is `stage` (current deals in that stage), `attribute` (deals whose field is one of
`values`, e.g. lead source channels), `transitions` (deals that made any of a set of moves in the period) or `none`.
An edge's `metric.type` is `transition` / `transitions`: conversion = distinct deals that moved `from_stage → to_stage`
in the period ÷ distinct deals that left `from_stage` in the period. Stage counts are current snapshots, so they do
not change with the period; conversions, entered/left and the header win rate / new leads do.

## Theming (per client)

All client-specific look lives in `clients/<client_id>/client.jsonc` → `"branding"`, which is copied into the payload:

```jsonc
"branding": {
  "name": "Example Co",
  "dashboard_title": "Customer lifecycle",
  "logo": "assets/logo.png",          // file in clients/<id>/public/; null = show the name as text
  "logo_alt": "Example Co",
  "font_family": "Inter, ui-sans-serif, system-ui, sans-serif",
  "font_css_url": null,               // optional hosted font stylesheet
  "colors": {                         // page chrome
    "primary": "#2563EB", "primary_contrast": "#FFFFFF", "primary_ink": "#1D4ED8",
    "ink": "#0F172A", "paper": "#FFFFFF", "background": "#F1F5F9",
    "header_bg": "#FFFFFF", "header_fg": "#0F172A", "muted": "#64748B", "caption": "#0F766E"
  },
  "roles": {                          // box colours per node "role": {bg, border, fg}
    "channel": {}, "lead": {}, "presale": {}, "progress": {}, "success": {}, "lost": {}, "former": {}
  },
  "arrows": { "happy": "...", "recovery": "...", "flow": "...", "loop": "...", "loss": "...", "churn": "..." }
}
```

The page maps these to CSS variables at load time; `styles.css` has no client colours. See `clients/example/client.jsonc`
for a commented neutral example. To preview another client's theme: `python3 tools/dashboard_preview.py <client_id> --serve`.

Serving and access control: see `deploy/DEPLOY.md` (KPI dashboard section) and `deploy/dashboards/README.md`.
