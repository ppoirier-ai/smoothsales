# KPI dashboard

A flowchart-style sales KPI dashboard: one page (`index.html`, `app.js`, `styles.css`) shared by every client.
Each client gets its own data, layout and branding from its config, and is served at `/<client_id>/`.

- **Hover** a stage or arrow to see its tooltip (deals now, value, avg days in stage, stuck, entered/left; conversion and moved deals for arrows).
- **Click** a stage or arrow to open the drill-down drawer: the list of deals, with search, sorting and a CRM link.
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
                   "lines": ["Contacted"], "metric": { "type": "stage", "stage": "Contacted" } } ],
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

**Metrics.** A node's `metric.type` is `stage` (current deals in that stage), `attribute` (deals whose field is one of
`values`, e.g. lead source channels), `transitions` (deals that made any of a set of moves in the period) or `none`.
An edge's `metric.type` is `transition` / `transitions`: conversion = distinct deals that moved `from_stage → to_stage`
in the period ÷ distinct deals that left `from_stage` in the period. Stage counts are current snapshots, so they do
not change with the period; conversions, entered/left and the header win rate / new leads do.

## Theming (per client)

The default look is the token set in `styles.css` (`:root`). A client can replace it in two ways.

**Named theme.** Set `branding.theme` to a folder under `dashboard/themes/`. The page loads `themes/<id>/theme.css` and `themes/<id>/theme.json` from the shared dashboard files (the same mount production already serves). The pack supplies type, color, motion, corner radius, and chart colors. `branding.colors`, `roles`, `arrows`, and `font_family` are ignored while a theme is active, unless `branding.customize` is `true`.

KineticArc is `dashboard/themes/kineticarc/`. The default surface is dark Concrete (`#1F1F1F`) with Mill White type. Set `"surface": "light"` for the Mill White surface. On a sample payload, `?surface=light` does the same switch. The official orange lockup and monogram ship in that folder and are used unmodified. A `branding.logo` string still replaces the lockup. `null` shows the name as text.

On the dark flowchart, Site visit and Paying customer are solid Orange with Concrete type. The main path is Mill White with Concrete type. Channels, side paths, and loss or churn stay Concrete with a light outline, and loss or churn keeps a dashed border. The light surface keeps the Orange heroes, uses a Concrete rule on the main path, and outlines the rest in Steel or Furnace Red.

```jsonc
"branding": {
  "theme": "kineticarc",
  "name": "KineticArc",
  "dashboard_title": "Pipeline counts.",
  "kicker": "Sales",
  "logo_alt": "KineticArc"
}
```

Preview when `clients/kineticarc/` is not present (the committed file holds no secrets). That preview config uses `America/New_York`:

```bash
python3 tools/dashboard_preview.py kineticarc --out dashboard-preview --serve 8800
# open http://127.0.0.1:8800/kineticarc/
```

**Inline branding.** With no `theme`, the payload's `branding` block is the whole look:

```jsonc
"branding": {
  "name": "Example Co",
  "dashboard_title": "Customer lifecycle",
  "logo": "assets/logo.png",          // file in clients/<id>/public/; null = show the name as text
  "logo_alt": "Example Co",
  "font_family": "ui-sans-serif, system-ui, sans-serif",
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
