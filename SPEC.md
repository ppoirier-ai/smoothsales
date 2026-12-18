# smoothsales design spec

Status: phase 1 (draft for review). Applies to every client; client values come from `clients/<client_id>/client.json`.

## 1. Principles

1. **CRM is the source of truth.** One deals pipeline whose stage (status) options match the process. n8n never keeps its own copy of deal state beyond the event log.
2. **Log before acting.** Every trigger first writes an event to `sales_events` through the `00 Event logger` sub-workflow. The insert is idempotent on `(client_id, idempotency_key)`, so a retried or duplicated trigger becomes a no-op (`duplicate = true`) and the workflow stops.
3. **Human-in-the-loop for outbound.** The engine creates drafts and Slack prompts. It never sends email.
4. **Flag, don't revert.** Rule violations (skipped stage, missing required field) are logged and posted to Slack. The engine does not undo human edits.
5. **Model-agnostic.** LLM calls use an OpenAI-compatible HTTP endpoint whose base URL, model and key are per client.
6. **Multi-client isolation.** Each workflow is rendered for exactly one `client_id`, uses only that client's credentials, reads only `/files/clients/<client_id>/client.json`, and writes to Postgres as role `ss_<client_id>`, which row-level security limits to its own rows.

## 2. Components

| Component | Role |
| --- | --- |
| Attio (REST API v2) | Deals, people, companies, notes. Stage = status attribute. Webhooks on stage change. |
| Apollo | Prospect finding/enrichment only. The engine reads saved contacts via `POST /api/v1/contacts/search` (0 credits per Apollo's API docs) for reconciliation. No enrichment calls. |
| Gmail | Source of truth for touches sent and replies received; follow-up drafts. |
| Google Calendar | Booking-page events (discovery calls). |
| Google Drive / Docs | Meet transcripts and Gemini notes. |
| Slack | Alerts, review prompts, nightly digest (one channel per client). |
| n8n (self-hosted, Community edition) | Triggers, rules, timers, retries. |
| Postgres `sales_ops` | Append-only event log, outcomes, errors, KPI views. |
| Agent webhook (optional) | Wakes an external agent (e.g. a Grok Bot routine) for agentic, draft-only work. |

## 3. Workflows

| File | Trigger | Summary |
| --- | --- | --- |
| `00-event-logger.json` | Called by other workflows | Validates the event, inserts it idempotently, returns `event_id` and `duplicate`. Also records outcomes (`done`/`failed`/`skipped`). |
| `01-error-handler.json` | n8n Error Trigger | Set as the error workflow of every other workflow. Stores the error and alerts Slack. |
| `02-calendar-booking-to-discovery.json` | Calendar "event created", polled every 5 min | Booking with an external attendee → find person → open deal in an allowed stage → move to Discovery call. Unknown bookers are flagged, not auto-created. |
| `03-followup-timer-and-nurture.json` | Weekday cron | For deals in the outreach stage: count real sent touches and replies in Gmail since the stage began; sync `touch_count` / `last_touch_date`. Reply → stop follow-ups and alert. Touch due → LLM draft in Gmail Drafts + Slack review prompt. Max touches with no reply → Nurture. |
| `04-meet-transcript-to-crm-note.json` | Cron (every 2 h) | New transcript Docs → match calendar event attendees → deal → LLM summary → CRM note (+ optional agent wake-up). Suggestions only; no field edits. |
| `05-nightly-reconciliation.json` | Nightly cron | Rules in §7; backfills stage changes the webhook missed; one Slack digest. |
| `06-crm-stage-change-guard.json` | Attio webhook | Logs every stage change with its KPI label, validates the transition and required fields, stamps `stage_entered_at`, alerts on violations, optionally wakes the agent. |

All HTTP, Gmail, Slack and Postgres nodes retry 3 times, 5 s apart. Workflows run in the client's timezone.

## 4. Reference lifecycle: every transition

Required fields are checked on entering the **To** stage (configurable per client in `stages[].required_fields` / `required_values`). "Guard" = `06` logs it and validates; "Recon" = `05` catches it if the webhook was missed. KPI = label written to `sales_events.kpi`.

| From | To | Trigger | Tool | Required on entry | n8n action | KPI logged | LLM |
| --- | --- | --- | --- | --- | --- | --- | --- |
| (channel) | Target list | Rep adds deal / list import | Attio, Apollo | lead source | Recon: first sighting is not logged as a change | – | Optional ICP pre-score (agent) |
| Target list | Contacted | First personal touch sent by the rep | Gmail → Attio stage edit | contact person | Guard logs; `03` starts counting touches | List-to-contacted rate | No |
| Contacted | Discovery call | Booking-page event created | Google Calendar | contact, `discovery_call_at` | `02` moves stage, sets call time and next step | Meeting-booked rate | No |
| Target list / Nurture | Discovery call | Direct booking (inbound, referral, reactivated) | Google Calendar | same | `02`; allowed shortcut | Shortcut | No |
| Contacted | (stay) | Reply detected | Gmail | – | `03` logs `reply_detected`, sets `last_reply_date`, next step, Slack | Reply rate | No (regex filters auto-replies) |
| Contacted | (stay) | Touch due (N business days since last touch) | Gmail | – | `03` LLM draft → Gmail Drafts → Slack review | Touches drafted | **Yes** (draft) |
| Contacted | Nurture | Max touches sent, no reply, gap elapsed | Gmail | loss reason, `nurture_since` | `03` moves stage, sets reason | No reply (3 touches) | No |
| Discovery call | Qualification | Call held; rep moves stage | Attio | contact | Guard; `04` posts call note | Qualification rate | **Yes** (call summary, ICP signals) |
| Qualification | Site visit | ICP confirmed by rep | Attio | all ICP checkboxes, `qualification_result = Qualified` | Guard validates; optional agent prep | Qualified to site visit | Suggests ICP checks; human ticks |
| Qualification | Nurture | Timing not right | Attio | loss reason, `nurture_since` | Guard | Timing / not ready | No |
| Qualification | Disqualified | Not ICP | Attio | loss reason | Guard | Not ICP | No |
| Site visit | Proposal sent | Visit passed, heads of terms sent | Attio | visit date, `site_visit_result = Pass`, proposal date | Guard | Site visit pass rate | Optional (agent drafts terms) |
| Site visit | Disqualified | Not feasible | Attio | loss reason | Guard | Not feasible | No |
| Site visit | Nurture | Needs an unsupported platform | Attio | loss reason, `nurture_since` | Guard | Needs unsupported platform | No |
| Proposal sent | Proposal sent | Modifications requested | Attio | – | Rep increments `proposal_revision_count` (not a stage change) | – | Optional |
| Proposal sent | Contract sent | Terms accepted | Attio | contract sent date, value | Guard | Proposal acceptance rate | No |
| Proposal sent | Former prospect | Proposal lost | Attio | loss reason | Guard | Proposal lost | No |
| Contract sent | Paid PoC | Contract signed | Attio | signed date, PoC start | Guard; optional agent kickoff checklist | Contract signature rate | No |
| Contract sent | Former prospect | Not signed | Attio | loss reason | Guard | Contract not signed | No |
| Paid PoC | Paying customer | PoC passed, license signed | Attio | `poc_result = Pass`, license start, renewal, value | Guard | PoC-to-license rate | No |
| Paid PoC | PoC retry | PoC failed, retry agreed | Attio | `poc_result = Fail - retry`, attempts | Guard | PoC fail - retry | No |
| PoC retry | Paid PoC | Retry started | Attio | signed date, PoC start | Guard | Retry | No |
| Paid PoC | Former prospect | PoC failed, closed | Attio | loss reason | Guard | PoC fail - close | No |
| Disqualified | Former prospect | Closed lost | Attio | loss reason | Guard; Recon flags after `stuck_after_days` | Closed lost | No |
| Nurture | Former prospect | Stale nurture | Attio | loss reason | Recon flags after `stuck_after_days` | Stale nurture | No |
| Nurture | Contacted | Reactivated, re-enters outreach | Attio | contact | Guard; `03` counts touches again from the new stage date | Reactivation rate | Optional (agent reactivation draft) |
| Paying customer | Disengaged | Usage/engagement drop | Attio | next step date | Guard | Disengagement | No |
| Paying customer | Dissatisfied | Support issues | Attio | next step date | Guard | Support issues | No |
| Disengaged | Paying customer | Re-engaged | Attio | – | Guard | Reactivation rate (customer) | No |
| Dissatisfied | Resolution | Support path | Attio | next step date | Guard | Support path | No |
| Resolution | Paying customer | Resolved | Attio | – | Guard | Resolved | No |
| Disengaged | Former customer | Churned | Attio | loss reason | Guard | Paid churn rate | No |
| Dissatisfied | Former customer | Unresolved | Attio | loss reason | Guard | Unresolved | No |
| Paying customer | (attributes) | Referral / case study, expansion | Attio | `referral_status`, `deal_type = Expansion` on a new deal | Recon reports counts | Referral rate, Expansion rate (from views) | No |

## 5. Event log (Postgres, `sql/001_event_log.sql`)

```sql
sales_events(
  event_id uuid PK, client_id text NOT NULL, occurred_at timestamptz, received_at timestamptz DEFAULT now(),
  event_type text, source text, workflow text, execution_id text,
  idempotency_key text NOT NULL, deal_id text, company_id text, person_email text,
  from_stage text, to_stage text, kpi text, payload jsonb,
  UNIQUE (client_id, idempotency_key))
sales_event_outcomes(outcome_id, client_id, event_id FK, outcome IN ('done','failed','skipped'), detail, workflow, execution_id, recorded_at)
automation_errors(error_id, client_id, occurred_at, workflow_id, workflow_name, execution_id, execution_url, last_node, message, stack)
ss_clients(client_id PK, db_role UNIQUE)
views: ss_stage_history, ss_kpi_monthly
```

- **Append-only:** a `BEFORE UPDATE OR DELETE` trigger rejects every change, and client roles only get `SELECT, INSERT`. Outcomes are new rows, never updates.
- **Isolation:** RLS policy `client_id = ss_current_client()` (role → client via `ss_clients`). A client role cannot read or write another client's rows, even if a workflow were misconfigured.
- **Idempotency keys:** `gcal:<event id>`, `reply:<gmail message id>`, `draft:<deal>:<stage start>:touch<N>`, `nurture:<deal>:<stage start>`, `stage:<deal>:<stage>:<active_from>`, `transcript:<drive file id>`, `recon:<deal>:<stage>:<active_from>`.
- **Event types:** `meeting_booked`, `stage_changed`, `stage_changed_reconciled`, `reply_detected`, `followup_draft_created`, `transcript_found`, `reconciliation_run`.

## 6. Error handling

1. Node level: retry 3×, 5 s apart (HTTP, Gmail, Slack, Postgres, Google).
2. Workflow level: `settings.errorWorkflow` = the client's `01 Error handler`, which stores the error in `automation_errors` and posts to the client's Slack channel with a link to the execution.
3. Idempotency means a failed run can simply be re-run (or wait for the next schedule): events already logged are skipped, missing ones are logged.
4. Webhook loss: the nightly reconciliation compares each deal's current Attio stage (with Attio's `active_from`) to the last logged stage and backfills `stage_changed_reconciled` events, flagging any that were not allowed transitions.
5. Events with no outcome after 1 hour (for types that need one) and any error in the last 24 h appear in the nightly digest.
6. Executions are pruned after 30 days (`EXECUTIONS_DATA_MAX_AGE=720`); the event log is the permanent record.

## 7. Nightly reconciliation rules

| Rule | Logic |
| --- | --- |
| Stuck in stage | days since Attio `active_from` of current stage > `stages[].stuck_after_days` |
| Missing required fields | `required_fields` empty/false/0, or `required_values` not equal, for the current stage |
| Skipped stage / unlogged change | current stage ≠ last logged stage; backfilled; flagged if the move is not in `transitions` or `allowed_shortcuts` |
| Overdue next step | `next_step_date` < today on a non-terminal stage |
| Open deal with no contact | non-terminal, beyond the first stage, no associated person |
| In Apollo, not in CRM | Apollo saved-contact email not on any Attio person |
| Stage not in config | e.g. legacy statuses still in use |
| Automation gaps | events missing an outcome, workflow errors in the last 24 h |

## 8. LLM steps

| Step | Model need | Why |
| --- | --- | --- |
| Call summary + ICP signals from transcript (`04`) | **Strong, long-context** | 30–60 min transcripts, must not hallucinate commitments or numbers; output drives qualification |
| Follow-up drafting (`03`) | Mid | Short, template-bound, human-reviewed |
| ICP pre-score / research (agent) | Strong if it browses or reasons over sparse data | Judgement from thin evidence |
| Proposal / heads-of-terms drafting (agent) | Strong | Commercial accuracy; human-reviewed |
| Auto-reply detection (`03`) | None (regex) | Cheap model could replace it if needed |

All prompts tell the model to use only provided facts and return JSON. Any provider with an OpenAI-compatible API works; switch by editing `llm.base_url` / `llm.models` and the n8n credential.

## 9. Security

- n8n only behind Caddy (automatic Let's Encrypt HTTPS, HSTS). n8n and Postgres are not published on host ports; Postgres is on an internal-only Docker network.
- n8n owner account created immediately after first start (the first visitor becomes owner). Optional Caddy `basic_auth` on the editor, with `/webhook/*` left open; `/webhook-test/*` is blocked publicly.
- Dashboard access is a magic-link session scoped to one organization (any email domain). The same page is served at `/<client_id>/` and, when `organizations.custom_domain` is set, at `https://<custom_domain>/`. A session for one org is rejected on another org's path or hostname.
- Secrets live only in n8n's credential store (encrypted with `N8N_ENCRYPTION_KEY`) and in the server's `deploy/.env` (mode 600). Neither is in git. Config files hold credential **names/IDs** only.
- `N8N_BLOCK_ENV_ACCESS_IN_NODE=true`: workflows cannot read environment secrets. `N8N_COMMUNITY_PACKAGES_ENABLED=false`. File access restricted to `/files`; `clients/` is mounted read-only.
- Attio webhooks use an unguessable per-client path token, and the payload is treated as a hint: the guard re-reads the deal from the Attio API, so a forged call can only cause a re-read and a log line. (Phase 2: verify Attio's webhook signature in a Code node.)
- Per-client credentials and DB roles; least-privilege API scopes (Attio: records/list entries/notes read-write, object configuration read; Slack: `chat:write` to one channel; Google: Gmail read + compose, Calendar read, Drive/Docs read).
- Host: SSH keys only, firewall open on 22/80/443, unattended security upgrades, nightly `pg_dump` backups (`deploy/backup.sh`), and an offline copy of `N8N_ENCRYPTION_KEY`.

## 10. Costs (list prices, checked 2026-12-08; confirm before buying)

| Item | Price | Source |
| --- | --- | --- |
| n8n Community edition, self-hosted | $0 licence, no execution limit (Sustainable Use License: internal business use is allowed) | docs.n8n.io/n8n-community-license/community-license/license-faq ; n8n.io/pricing |
| n8n Cloud (alternative) | Starter €20/mo billed annually (2,500 executions), Pro €50/mo | n8n.io/pricing |
| Hetzner Cloud VPS (if a new one is needed) | CX23 (2 vCPU / 4 GB) €5.49/mo + €0.50 IPv4, excl. VAT, new orders since 15 Jun 2026; Hetzner's page shows €5.99 incl. IPv4; often sold out | hetzner.com/cloud/cost-optimized ; trackvps.com/hetzner-cloud-pricing (checked 2026-12-07) |
| Attio Free | $0, up to 3 seats, API and webhooks included, no sequences | attio.com/pricing ; startupcredits.fyi/blog/attio-pricing (Dec 2026) |
| Attio Plus | $40/mo annual or $50 monthly incl. 1 seat (+$35/$44 per seat); no sequences | attio.com/pricing |
| Attio Pro (needed for Attio sequences) | $100/mo annual or $125 monthly incl. 1 seat (+$79/$99 per seat) | attio.com/pricing |
| Apollo Free | $0: 2 sequences, 250 sends/day, 75 credits/mo, Gmail only | apollo.io/pricing via reachly.co/blogs/apollo-pricing (checked 2026-09-30) and marketintelligencetools.com (2026-11-09) |
| Apollo Basic | $49/seat/mo annual or $65 monthly; unlimited sequences, 250 sends/day | same |
| Apollo Professional | $79/seat/mo annual or $99 monthly; unlimited sends | same |
| LLM API | Usage-based, depends on provider and model; not estimated here | provider pricing page |

For founder-led volume (tens of emails a week), the engine's draft-only follow-ups plus Gmail avoid paying for a sequencer. If automated sending is approved later, Apollo Free/Basic sequences are the cheapest option found here; Attio sequences require Pro.

## 11. Known limits / phase 2

- Required fields per stage are enforced by the engine (flag), not natively by Attio, because Attio's `is_required` applies to the whole object.
- Gmail-based touch counting sees one mailbox per client credential. LinkedIn/phone touches must be logged manually.
- Calendar matching for transcripts uses title + time window; ambiguous matches are flagged in Slack.
- Some node parameter names (Google Calendar `getAll` options, Gmail draft `threadId`) vary between n8n versions; check after import (see DEPLOY.md, step "Smoke tests").
- Attio webhook signature verification; outcome rows for every branch of `03`; KPI dashboard on top of `ss_kpi_monthly`.
