#!/usr/bin/env python3
"""smoothsales workflow builder.

1. `python3 tools/build_workflows.py templates`
   Regenerates workflows/templates/*.json. Templates are valid n8n JSON with
   __TOKEN__ placeholders and no client values.
2. `python3 tools/build_workflows.py render <client_id>`
   Reads clients/<client_id>/client.jsonc, strips comments, writes
   clients/<client_id>/client.json (the runtime config the workflows read, with the
   dashboard layout file embedded and optional dashboard.messages copied onto layout
   nodes), renders clients/<client_id>/workflows/*.json with
   that client's tokens and writes clients/<client_id>/dashboard.caddy (forward_auth
   snippet for /<client_id>/) when a webhook token is configured. If
   dashboard.custom_domain is set, it also writes a hostname site block under
   deploy/dashboards/hosts/.
   Real client folders are gitignored; only clients/example is committed.

No secrets are ever written: credentials are referenced by n8n credential
name/id only, and the secrets themselves live in n8n's encrypted store.
"""
import json, re, sys, uuid, pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
TPL = ROOT / "workflows" / "templates"
NS = uuid.UUID("6f1c5a52-7b8e-4c1e-9a43-5e0c2d7f9b11")

# ---------------------------------------------------------------- helpers
class WF:
    def __init__(self, name):
        self.name, self.nodes, self.conn, self.x = name, [], {}, 0

    def add(self, name, ntype, ver, params, creds=None, pos=None, **extra):
        n = {"id": str(uuid.uuid5(NS, self.name + "/" + name)), "name": name,
             "type": ntype, "typeVersion": ver,
             "position": pos or [self.x, 0], "parameters": params}
        if creds: n["credentials"] = creds
        n.update(extra)
        self.x += 240
        self.nodes.append(n)
        return name

    def link(self, a, b, out=0, inp=0):
        o = self.conn.setdefault(a, {"main": []})["main"]
        while len(o) <= out: o.append([])
        o[out].append({"node": b, "type": "main", "index": inp})

    def chain(self, *names):
        for a, b in zip(names, names[1:]): self.link(a, b)

    def dump(self, fname, description):
        wf = {"name": "smoothsales · __CLIENT_ID__ · " + self.name,
              "nodes": self.nodes, "connections": self.conn, "pinData": {},
              "active": False,
              "settings": {"executionOrder": "v1", "timezone": "__TIMEZONE__",
                           "errorWorkflow": "__ERROR_WORKFLOW_ID__",
                           "saveDataErrorExecution": "all",
                           "saveDataSuccessExecution": "all",
                           "saveManualExecutions": True},
              "meta": {"templateCredsSetupCompleted": False,
                       "smoothsales": {"template": fname, "description": description,
                                       "client_id": "__CLIENT_ID__"}},
              "tags": []}
        if self.name == "01 Error handler":
            wf["settings"].pop("errorWorkflow")
        (TPL / fname).write_text(json.dumps(wf, indent=2, ensure_ascii=False) + "\n")

CRED = {
    "attio": {"httpHeaderAuth": {"id": "__CRED_ATTIO_ID__", "name": "__CRED_ATTIO_NAME__"}},
    "apollo": {"httpHeaderAuth": {"id": "__CRED_APOLLO_ID__", "name": "__CRED_APOLLO_NAME__"}},
    "llm": {"httpHeaderAuth": {"id": "__CRED_LLM_ID__", "name": "__CRED_LLM_NAME__"}},
    "grokbot": {"httpHeaderAuth": {"id": "__CRED_AGENT_ID__", "name": "__CRED_AGENT_NAME__"}},
    "slack": {"slackApi": {"id": "__CRED_SLACK_ID__", "name": "__CRED_SLACK_NAME__"}},
    "gmail": {"gmailOAuth2": {"id": "__CRED_GMAIL_ID__", "name": "__CRED_GMAIL_NAME__"}},
    "gcal": {"googleCalendarOAuth2Api": {"id": "__CRED_GCAL_ID__", "name": "__CRED_GCAL_NAME__"}},
    "gdrive": {"googleDriveOAuth2Api": {"id": "__CRED_GDRIVE_ID__", "name": "__CRED_GDRIVE_NAME__"}},
    "gdocs": {"googleDocsOAuth2Api": {"id": "__CRED_GDOCS_ID__", "name": "__CRED_GDOCS_NAME__"}},
    "pg": {"postgres": {"id": "__CRED_PG_ID__", "name": "__CRED_PG_NAME__"}},
}
RETRY = dict(retryOnFail=True, maxTries=3, waitBetweenTries=5000)

def http(wf, name, method, url, body=None, cred="attio", pagination=None, **extra):
    p = {"method": method, "url": url, "authentication": "genericCredentialType",
         "genericAuthType": "httpHeaderAuth", "options": {"timeout": 30000}}
    if body is not None:
        p.update({"sendBody": True, "specifyBody": "json", "jsonBody": body})
    if pagination: p["options"]["pagination"] = {"pagination": pagination}
    kw = dict(RETRY); kw.update(extra)
    return wf.add(name, "n8n-nodes-base.httpRequest", 4.2, p, CRED[cred], **kw)

def code(wf, name, js, each=False, **extra):
    p = {"jsCode": js}
    if each: p["mode"] = "runOnceForEachItem"
    return wf.add(name, "n8n-nodes-base.code", 2, p, **extra)

def cond(left, op, right=None, typ="string"):
    c = {"id": str(uuid.uuid5(NS, "cond|%s|%s|%s|%s" % (left, op, right, typ))), "leftValue": left,
         "operator": {"type": typ, "operation": op}}
    if right is None: c["operator"]["singleValue"] = True; c["rightValue"] = ""
    else: c["rightValue"] = right
    return c

def conds(*cs):
    return {"options": {"caseSensitive": True, "leftValue": "", "typeValidation": "loose", "version": 2},
            "conditions": list(cs), "combinator": "and"}

def iff(wf, name, *cs):
    return wf.add(name, "n8n-nodes-base.if", 2.2, {"conditions": conds(*cs), "options": {}})

def slack(wf, name, text):
    return wf.add(name, "n8n-nodes-base.slack", 2.3,
                  {"select": "channel",
                   "channelId": {"__rl": True, "mode": "id",
                                 "value": "={{ $('Load config').first().json.cfg.notifications.slack_channel_id }}"},
                   "text": text, "otherOptions": {"includeLinkToWorkflow": True}},
                  CRED["slack"], **RETRY)

def log_event(wf, name):
    """Calls this client's 00 Event logger sub-workflow (append-only log)."""
    return wf.add(name, "n8n-nodes-base.executeWorkflow", 1.2,
                  {"source": "database",
                   "workflowId": {"__rl": True, "mode": "id", "value": "__EVENT_LOGGER_WORKFLOW_ID__"},
                   "mode": "each", "options": {"waitForSubWorkflow": True}})

def load_config(wf, after_trigger):
    """Trigger -> read clients/<id>/client.json once -> re-emit trigger items."""
    r = wf.add("Read client config", "n8n-nodes-base.readWriteFile", 1,
               {"operation": "read", "fileSelector": "/files/clients/__CLIENT_ID__/client.json", "options": {}},
               executeOnce=True)
    e = wf.add("Parse client config", "n8n-nodes-base.extractFromFile", 1,
               {"operation": "fromJson", "options": {}}, executeOnce=True)
    c = code(wf, "Load config", LOAD_CONFIG_JS.replace("__TRIGGER__", after_trigger))
    wf.chain(after_trigger, r, e, c)
    return c

LOAD_CONFIG_JS = r"""// Loads this client's config and re-emits the trigger items unchanged.
// Every downstream node reads config with $('Load config').first().json.cfg
const cfg = $('Parse client config').first().json.data;
if (!cfg || cfg.client_id !== '__CLIENT_ID__') {
  throw new Error('client.json missing or client_id mismatch (expected __CLIENT_ID__)');
}
const trig = $('__TRIGGER__').all();
return trig.map(i => ({ json: { ...i.json, cfg } }));"""

# Shared JS: read Attio values (record -> plain value)
ATTIO_JS = r"""
const attr = (rec, slug) => {
  const a = ((rec && rec.values) || {})[slug];
  if (!a || !a.length) return null;
  const x = a[0];
  if (x.status) return x.status.title;
  if (x.option) return x.option.title;
  if ('target_record_id' in x) return x.target_record_id;
  if ('currency_value' in x) return x.currency_value;
  if ('email_address' in x) return x.email_address;
  if ('value' in x) return x.value;
  return null;
};
const attrs = (rec, slug) => (((rec && rec.values) || {})[slug] || [])
  .map(x => x.target_record_id ?? x.option?.title ?? x.email_address ?? x.value);
const stageSince = (rec, cfg) => {
  const a = ((rec && rec.values) || {})[cfg.crm.stage_attribute] || [];
  return a.length ? a[0].active_from : null;
};
const today = () => new Date().toISOString().slice(0, 10);
"""

def build_event_js(body):
    return ATTIO_JS + "\nconst cfg = $('Load config').first().json.cfg;\n" + body

# ================================================================ 00 logger
def wf_logger():
    wf = WF("00 Event logger")
    t = wf.add("When called by another workflow", "n8n-nodes-base.executeWorkflowTrigger", 1.1,
               {"inputSource": "passthrough"})
    n = code(wf, "Normalise", r"""// Contract: callers pass { op?: 'log'|'outcome', event_type, idempotency_key,
// source, deal_id, company_id, person_email, from_stage, to_stage, kpi, occurred_at, payload }
// or { op: 'outcome', event_id, outcome: 'done'|'failed'|'skipped', detail }.
// client_id is fixed per rendered workflow, so one client can never write another's rows.
const j = $json;
const op = j.op || 'log';
const out = { ...j, op, client_id: '__CLIENT_ID__',
  workflow: j.workflow || $workflow.name, execution_id: String($execution.id) };
if (op === 'log') {
  for (const k of ['event_type', 'idempotency_key']) if (!j[k]) throw new Error('event missing ' + k);
  out.occurred_at = j.occurred_at || new Date().toISOString();
  out.payload = JSON.stringify(j.payload || {});
} else {
  if (!j.event_id || !j.outcome) throw new Error('outcome needs event_id and outcome');
}
delete out.cfg;
return { json: out };""", each=True)
    i = iff(wf, "Is outcome?", cond("={{ $json.op }}", "equals", "outcome"))
    ins = wf.add("Insert event (idempotent)", "n8n-nodes-base.postgres", 2.5,
        {"operation": "executeQuery",
         "query": "WITH ins AS (\n  INSERT INTO sales_events (client_id, occurred_at, event_type, source, workflow, execution_id,\n    idempotency_key, deal_id, company_id, person_email, from_stage, to_stage, kpi, payload)\n  VALUES ($1, $2::timestamptz, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14::jsonb)\n  ON CONFLICT (client_id, idempotency_key) DO NOTHING\n  RETURNING event_id)\nSELECT COALESCE((SELECT event_id FROM ins),\n  (SELECT event_id FROM sales_events WHERE client_id = $1 AND idempotency_key = $7)) AS event_id,\n  NOT EXISTS (SELECT 1 FROM ins) AS duplicate;",
         "options": {"queryBatching": "independently",
                     "queryReplacement": "={{ [$json.client_id, $json.occurred_at, $json.event_type, $json.source || null, $json.workflow, $json.execution_id, $json.idempotency_key, $json.deal_id || null, $json.company_id || null, $json.person_email || null, $json.from_stage || null, $json.to_stage || null, $json.kpi || null, $json.payload] }}"}},
        CRED["pg"], **RETRY)
    ret = code(wf, "Return event", r"""const src = $('Normalise').item.json;
return { json: { ...src, event_id: $json.event_id, duplicate: $json.duplicate === true || $json.duplicate === 't' } };""", each=True)
    outc = wf.add("Insert outcome", "n8n-nodes-base.postgres", 2.5,
        {"operation": "executeQuery",
         "query": "INSERT INTO sales_event_outcomes (client_id, event_id, outcome, detail, workflow, execution_id)\nVALUES ($1, $2::uuid, $3, $4, $5, $6) RETURNING outcome_id;",
         "options": {"queryBatching": "independently",
                     "queryReplacement": "={{ [$json.client_id, $json.event_id, $json.outcome, $json.detail || null, $json.workflow, $json.execution_id] }}"}},
        CRED["pg"], **RETRY)
    wf.chain(t, n, i); wf.link(i, outc, 0); wf.link(i, ins, 1); wf.link(ins, ret)
    wf.dump("00-event-logger.json", "Append-only event log. Every other workflow calls this before it acts. Idempotent on (client_id, idempotency_key).")

# ================================================================ 01 error
def wf_error():
    wf = WF("01 Error handler")
    t = wf.add("Error Trigger", "n8n-nodes-base.errorTrigger", 1, {})
    c = load_config(wf, t)
    f = code(wf, "Format error", r"""const e = $('Error Trigger').first().json;
const ex = e.execution || {}; const w = e.workflow || {};
return [{ json: {
  client_id: '__CLIENT_ID__', workflow_id: w.id || null, workflow_name: w.name || null,
  execution_id: ex.id ? String(ex.id) : null, execution_url: ex.url || null,
  last_node: ex.lastNodeExecuted || null,
  message: (ex.error && ex.error.message) || 'unknown error',
  stack: ((ex.error && ex.error.stack) || '').slice(0, 4000),
  mode: ex.mode || null } }];""")
    pg = wf.add("Store error", "n8n-nodes-base.postgres", 2.5,
        {"operation": "executeQuery",
         "query": "INSERT INTO automation_errors (client_id, workflow_id, workflow_name, execution_id, execution_url, last_node, message, stack)\nVALUES ($1,$2,$3,$4,$5,$6,$7,$8);",
         "options": {"queryReplacement": "={{ [$json.client_id, $json.workflow_id, $json.workflow_name, $json.execution_id, $json.execution_url, $json.last_node, $json.message, $json.stack] }}"}},
        CRED["pg"], onError="continueRegularOutput")
    s = slack(wf, "Alert owner in Slack",
        "=:rotating_light: *smoothsales [__CLIENT_ID__] workflow failed* after retries\n*Workflow:* {{ $('Format error').first().json.workflow_name }}\n*Node:* {{ $('Format error').first().json.last_node }}\n*Error:* {{ $('Format error').first().json.message }}\n<{{ $('Format error').first().json.execution_url }}|Open execution> · Nothing was retried after this; check the event log for events with no outcome.")
    wf.chain(c, f, pg, s)
    wf.dump("01-error-handler.json", "Global error workflow for this client: stores the failure and alerts the owner in Slack.")

# ================================================================ 02 booking
def wf_booking():
    wf = WF("02 Calendar booking to Discovery")
    t = wf.add("New calendar event", "n8n-nodes-base.googleCalendarTrigger", 1,
               {"pollTimes": {"item": [{"mode": "everyX", "value": 5, "unit": "minutes"}]},
                "calendarId": {"__rl": True, "mode": "id", "value": "__CALENDAR_ID__"},
                "triggerOn": "eventCreated", "options": {}}, CRED["gcal"])
    c = load_config(wf, t)
    pick = code(wf, "Filter bookings", r"""// Keep events that look like a prospect booking: at least one attendee outside
// the client's own domains, optionally matching the booking title pattern.
const cfg = $('Load config').first().json.cfg;
const own = (cfg.booking.internal_email_domains || []).map(d => d.toLowerCase());
const titleRe = cfg.booking.title_regex ? new RegExp(cfg.booking.title_regex, 'i') : null;
const out = [];
for (const it of $input.all()) {
  const ev = it.json;
  if (!ev.id || ev.status === 'cancelled') continue;
  if (titleRe && !titleRe.test(ev.summary || '')) continue;
  const ext = (ev.attendees || []).map(a => (a.email || '').toLowerCase())
    .filter(e => e && !own.includes(e.split('@')[1]) && !e.endsWith('calendar.google.com'));
  if (!ext.length) continue;
  out.push({ json: { op: 'log', event_type: 'meeting_booked', source: 'google_calendar',
    idempotency_key: 'gcal:' + ev.id, person_email: ext[0], occurred_at: ev.created,
    payload: { calendar_event_id: ev.id, summary: ev.summary, start: ev.start, attendees: ext, htmlLink: ev.htmlLink } } });
}
return out;""")
    lg = log_event(wf, "Log booking event")
    new = iff(wf, "New event?", cond("={{ $json.duplicate }}", "false", typ="boolean"))
    person = http(wf, "Find person by email", "POST",
        "=https://api.attio.com/v2/objects/people/records/query",
        "={{ JSON.stringify({ filter: { email_addresses: $json.person_email }, limit: 1 }) }}")
    deals = http(wf, "Find person's deals", "POST",
        "=https://api.attio.com/v2/objects/{{ $('Load config').first().json.cfg.crm.deal_object }}/records/query",
        "={{ JSON.stringify({ filter: { associated_people: { target_object: 'people', target_record_id: ($json.data[0] || {id:{}}).id.record_id || '00000000-0000-0000-0000-000000000000' } }, limit: 50 }) }}")
    dec = code(wf, "Choose deal", build_event_js(r"""const ev = $('Log booking event').item.json;
const deals = ($json.data || []);
const from = cfg.booking.from_stages;
const d = deals.find(r => from.includes(attr(r, cfg.crm.stage_attribute)));
if (!d) return { json: { matched: false, ev } };
const fromStage = attr(d, cfg.crm.stage_attribute);
const tr = cfg.transitions.find(t => t.from === fromStage && t.to === cfg.booking.to_stage);
return { json: { matched: true, ev, deal_id: d.id.record_id, deal_name: attr(d, 'name'), from_stage: fromStage,
  kpi: tr ? tr.kpi : 'Shortcut: ' + fromStage + ' -> ' + cfg.booking.to_stage } };"""), each=True)
    m = iff(wf, "Deal found?", cond("={{ $json.matched }}", "true", typ="boolean"))
    se = code(wf, "Build stage event", r"""const j = $json; const cfg = $('Load config').first().json.cfg;
return { json: { op: 'log', event_type: 'stage_changed', source: 'n8n:booking',
  idempotency_key: 'stage:' + j.deal_id + ':' + cfg.booking.to_stage + ':' + j.ev.payload.calendar_event_id,
  deal_id: j.deal_id, person_email: j.ev.person_email, from_stage: j.from_stage, to_stage: cfg.booking.to_stage,
  kpi: j.kpi, payload: { booking_event_id: j.ev.event_id, deal_name: j.deal_name, start: j.ev.payload.start } } };""", each=True)
    lg2 = log_event(wf, "Log stage change")
    new2 = iff(wf, "Stage change new?", cond("={{ $json.duplicate }}", "false", typ="boolean"))
    up = http(wf, "Move deal to Discovery", "PATCH",
        "=https://api.attio.com/v2/objects/{{ $('Load config').first().json.cfg.crm.deal_object }}/records/{{ $json.deal_id }}",
        "={{ JSON.stringify({ data: { values: { [$('Load config').first().json.cfg.crm.stage_attribute]: $json.to_stage, [$('Load config').first().json.cfg.fields.discovery_call_at]: ($json.payload ? JSON.parse($json.payload).start : {}).dateTime || null, [$('Load config').first().json.cfg.fields.stage_entered_at]: new Date().toISOString(), [$('Load config').first().json.cfg.fields.next_step]: 'Hold discovery call', [$('Load config').first().json.cfg.fields.last_automation_event_id]: $json.event_id } } }) }}")
    od = code(wf, "Outcome done", r"""return { json: { op: 'outcome', event_id: $('Log stage change').item.json.event_id, outcome: 'done', detail: 'deal moved to ' + $('Log stage change').item.json.to_stage } };""", each=True)
    lg3 = log_event(wf, "Log outcome")
    ok = slack(wf, "Notify booking", "=:calendar: Discovery call booked: *{{ $('Log stage change').item.json.payload ? JSON.parse($('Log stage change').item.json.payload).deal_name : '' }}* ({{ $('Log stage change').item.json.person_email }}) moved {{ $('Log stage change').item.json.from_stage }} → {{ $('Log stage change').item.json.to_stage }}.")
    un = slack(wf, "Ask about unknown booker", "=:grey_question: Calendar booking from *{{ $json.ev.person_email }}* ({{ $json.ev.payload.summary }}) has no open deal in {{ $('Load config').first().json.cfg.booking.from_stages.join(', ') }}. Create or link the person and deal in the CRM; the next reconciliation will pick it up.")
    unl = code(wf, "Outcome skipped", r"""return { json: { op: 'outcome', event_id: $('Deal found?').item.json.ev.event_id, outcome: 'skipped', detail: 'no matching open deal' } };""", each=True)
    lg4 = log_event(wf, "Log skipped")
    wf.chain(c, pick, lg, new); wf.link(new, person, 0); wf.chain(person, deals, dec, m)
    wf.link(m, se, 0); wf.chain(se, lg2, new2); wf.link(new2, up, 0); wf.chain(up, od, lg3, ok)
    wf.link(m, un, 1); wf.chain(un, unl, lg4)
    wf.dump("02-calendar-booking-to-discovery.json", "Google Calendar booking -> find the person and their open deal in Attio -> move to Discovery call. Unknown bookers are flagged, never auto-created.")

# ================================================================ 03 follow-ups
def wf_followup():
    wf = WF("03 Follow-up timer and nurture")
    t = wf.add("Every weekday morning", "n8n-nodes-base.scheduleTrigger", 1.2,
               {"rule": {"interval": [{"field": "cronExpression", "expression": "__FOLLOWUP_CRON__"}]}})
    c = load_config(wf, t)
    q = http(wf, "Get deals in outreach stage", "POST",
        "=https://api.attio.com/v2/objects/{{ $json.cfg.crm.deal_object }}/records/query",
        "={{ JSON.stringify({ filter: { [$json.cfg.crm.stage_attribute]: $json.cfg.followup.stage }, limit: 500 }) }}")
    el = code(wf, "Eligible deals", build_event_js(r"""const out = [];
for (const r of ($json.data || [])) {
  if (attr(r, cfg.fields.automation_paused) === true) continue;
  const people = attrs(r, 'associated_people');
  if (!people.length) continue;            // reconciliation flags deals with no contact
  out.push({ json: { deal_id: r.id.record_id, deal_name: attr(r, 'name'), person_id: people[0],
    stage_since: stageSince(r, cfg) || attr(r, cfg.fields.stage_entered_at) || r.created_at,
    touch_count: attr(r, cfg.fields.touch_count) || 0 } });
}
return out;"""))
    loop = wf.add("One deal at a time", "n8n-nodes-base.splitInBatches", 3, {"batchSize": 1, "options": {}})
    gp = http(wf, "Get contact", "GET", "=https://api.attio.com/v2/objects/people/records/{{ $json.person_id }}")
    em = code(wf, "Contact email", ATTIO_JS + r"""
const d = $('One deal at a time').item.json;
const email = attr($json.data, 'email_addresses');
const after = Math.floor(new Date(d.stage_since).getTime() / 1000);
return { json: { ...d, email, first_name: (($json.data.values.name || [])[0] || {}).first_name || '', after } };""", each=True)
    sent = wf.add("Search sent touches", "n8n-nodes-base.gmail", 2.1,
        {"operation": "getAll", "returnAll": False, "limit": 50,
         "filters": {"q": "=to:{{ $json.email }} in:sent after:{{ $json.after }}"}},
        CRED["gmail"], alwaysOutputData=True, **RETRY)
    rep = wf.add("Search replies", "n8n-nodes-base.gmail", 2.1,
        {"operation": "getAll", "returnAll": False, "limit": 50,
         "filters": {"q": "=from:{{ $('Contact email').item.json.email }} after:{{ $('Contact email').item.json.after }}"}},
        CRED["gmail"], alwaysOutputData=True, executeOnce=True, **RETRY)
    dec = code(wf, "Decide next action", r"""// Touches are counted from what was actually sent from the mailbox, so the
// CRM touch count can never drift from reality. Drafts never count.
const cfg = $('Load config').first().json.cfg; const f = cfg.followup;
const d = $('Contact email').first().json;
const sent = $('Search sent touches').all().map(i => i.json).filter(m => m.id);
const auto = new RegExp(f.auto_reply_regex || 'out of office|automatic reply|auto-?reply|undeliverable', 'i');
const replies = $('Search replies').all().map(i => i.json).filter(m => m.id && !auto.test(m.Subject || m.subject || ''));
const ts = m => Number(m.internalDate || Date.parse(m.date || 0));
const bizDaysSince = (ms) => { let n = 0; const dt = new Date(ms); const now = new Date();
  while (dt < now) { dt.setDate(dt.getDate() + 1); const w = dt.getDay(); if (w && w !== 6 && dt <= now) n++; } return n; };
const touches = sent.length;
const last = sent.sort((a, b) => ts(b) - ts(a))[0];
let action = 'wait', reason = '';
if (replies.length) { action = 'reply'; reason = 'reply received'; }
else if (!touches) { action = 'wait'; reason = 'first touch is manual'; }
else {
  const gap = bizDaysSince(ts(last));
  if (gap < f.business_days_between_touches) { action = 'wait'; reason = gap + ' business days since last touch'; }
  else if (touches >= f.max_touches) { action = 'nurture'; reason = touches + ' touches, no reply'; }
  else { action = 'draft'; reason = 'touch ' + (touches + 1) + ' due'; }
}
return [{ json: { ...d, action, reason, touches,
  last_touch_date: last ? new Date(ts(last)).toISOString().slice(0, 10) : null,
  last_thread_id: last ? last.threadId : null, last_subject: last ? (last.Subject || last.subject || '') : '',
  last_snippet: last ? (last.snippet || '') : '',
  reply: replies[0] ? { id: replies[0].id, date: new Date(ts(replies[0])).toISOString().slice(0, 10), snippet: replies[0].snippet || '' } : null } }];""")
    sync = http(wf, "Sync touch count", "PATCH",
        "=https://api.attio.com/v2/objects/{{ $('Load config').first().json.cfg.crm.deal_object }}/records/{{ $json.deal_id }}",
        "={{ JSON.stringify({ data: { values: Object.assign({ [$('Load config').first().json.cfg.fields.touch_count]: $json.touches }, $json.last_touch_date ? { [$('Load config').first().json.cfg.fields.last_touch_date]: $json.last_touch_date } : {}) } }) }}")
    sw = wf.add("Route action", "n8n-nodes-base.switch", 3.2, {"rules": {"values": [
        {"conditions": conds(cond("={{ $('Decide next action').item.json.action }}", "equals", a)),
         "renameOutput": True, "outputKey": a} for a in ("reply", "nurture", "draft", "wait")]},
        "options": {}})
    # reply
    rb = code(wf, "Build reply event", r"""const d = $('Decide next action').item.json;
return { json: { op: 'log', event_type: 'reply_detected', source: 'gmail', idempotency_key: 'reply:' + d.reply.id,
  deal_id: d.deal_id, person_email: d.email, from_stage: $('Load config').first().json.cfg.followup.stage,
  kpi: 'Reply rate', payload: { deal_name: d.deal_name, reply: d.reply, touches: d.touches } } };""", each=True)
    rl = log_event(wf, "Log reply")
    rn = iff(wf, "Reply new?", cond("={{ $json.duplicate }}", "false", typ="boolean"))
    ru = http(wf, "Stop follow-ups on deal", "PATCH",
        "=https://api.attio.com/v2/objects/{{ $('Load config').first().json.cfg.crm.deal_object }}/records/{{ $json.deal_id }}",
        "={{ JSON.stringify({ data: { values: { [$('Load config').first().json.cfg.fields.last_reply_date]: JSON.parse($json.payload).reply.date, [$('Load config').first().json.cfg.fields.next_step]: 'Reply received: answer and book the discovery call', [$('Load config').first().json.cfg.fields.next_step_date]: new Date().toISOString().slice(0,10), [$('Load config').first().json.cfg.fields.last_automation_event_id]: $json.event_id } } }) }}")
    rs = slack(wf, "Notify reply", "=:incoming_envelope: *{{ JSON.parse($('Log reply').item.json.payload).deal_name }}* replied ({{ $('Log reply').item.json.person_email }}). Follow-ups stopped. Snippet: _{{ JSON.parse($('Log reply').item.json.payload).reply.snippet }}_")
    # nurture
    nb = code(wf, "Build nurture event", r"""const d = $('Decide next action').item.json; const f = $('Load config').first().json.cfg.followup;
return { json: { op: 'log', event_type: 'stage_changed', source: 'n8n:followup',
  idempotency_key: 'nurture:' + d.deal_id + ':' + d.stage_since, deal_id: d.deal_id, person_email: d.email,
  from_stage: f.stage, to_stage: f.nurture_stage, kpi: f.nurture_kpi, payload: { deal_name: d.deal_name, touches: d.touches, reason: d.reason } } };""", each=True)
    nl = log_event(wf, "Log nurture")
    nn = iff(wf, "Nurture new?", cond("={{ $json.duplicate }}", "false", typ="boolean"))
    nu = http(wf, "Move deal to Nurture", "PATCH",
        "=https://api.attio.com/v2/objects/{{ $('Load config').first().json.cfg.crm.deal_object }}/records/{{ $json.deal_id }}",
        "={{ JSON.stringify({ data: { values: { [$('Load config').first().json.cfg.crm.stage_attribute]: $json.to_stage, [$('Load config').first().json.cfg.fields.loss_reason]: $('Load config').first().json.cfg.followup.nurture_reason, [$('Load config').first().json.cfg.fields.nurture_since]: new Date().toISOString().slice(0,10), [$('Load config').first().json.cfg.fields.stage_entered_at]: new Date().toISOString(), [$('Load config').first().json.cfg.fields.last_automation_event_id]: $json.event_id } } }) }}")
    ns = slack(wf, "Notify nurture", "=:seedling: *{{ JSON.parse($('Log nurture').item.json.payload).deal_name }}* moved to {{ $('Log nurture').item.json.to_stage }} after {{ JSON.parse($('Log nurture').item.json.payload).touches }} touches with no reply.")
    # draft
    db = code(wf, "Build draft event", r"""const d = $('Decide next action').item.json;
return { json: { op: 'log', event_type: 'followup_draft_created', source: 'n8n:followup',
  idempotency_key: 'draft:' + d.deal_id + ':' + d.stage_since + ':touch' + (d.touches + 1), deal_id: d.deal_id,
  person_email: d.email, kpi: 'Touches drafted', payload: { deal_name: d.deal_name, touch: d.touches + 1 } } };""", each=True)
    dl = log_event(wf, "Log draft")
    dn = iff(wf, "Draft new?", cond("={{ $json.duplicate }}", "false", typ="boolean"))
    llm = http(wf, "LLM: draft follow-up", "POST",
        "={{ $('Load config').first().json.cfg.llm.base_url }}/chat/completions",
        "={{ JSON.stringify({ model: $('Load config').first().json.cfg.llm.models.drafting, temperature: 0.4, response_format: { type: 'json_object' }, messages: [ { role: 'system', content: $('Load config').first().json.cfg.prompts.followup_system }, { role: 'user', content: JSON.stringify({ touch_number: $('Decide next action').item.json.touches + 1, max_touches: $('Load config').first().json.cfg.followup.max_touches, first_name: $('Decide next action').item.json.first_name, deal: $('Decide next action').item.json.deal_name, previous_subject: $('Decide next action').item.json.last_subject, previous_snippet: $('Decide next action').item.json.last_snippet, templates: $('Load config').first().json.cfg.email_templates }) } ] }) }}",
        cred="llm")
    pd = code(wf, "Parse draft", r"""let o = {};
try { o = JSON.parse($json.choices[0].message.content); } catch (e) { throw new Error('LLM did not return JSON {subject, body}'); }
const d = $('Decide next action').item.json;
if (!o.body) throw new Error('LLM draft has no body');
return { json: { to: d.email, threadId: d.last_thread_id, subject: d.last_subject ? (d.last_subject.startsWith('Re:') ? d.last_subject : 'Re: ' + d.last_subject) : (o.subject || ''), body: o.body } };""", each=True)
    gd = wf.add("Create Gmail draft (never sends)", "n8n-nodes-base.gmail", 2.1,
        {"resource": "draft", "operation": "create", "emailType": "text",
         "subject": "={{ $json.subject }}", "message": "={{ $json.body }}",
         "options": {"sendTo": "={{ $json.to }}", "threadId": "={{ $json.threadId }}"}},
        CRED["gmail"], **RETRY)
    ds = slack(wf, "Ask owner to review draft", "=:memo: Follow-up #{{ JSON.parse($('Log draft').item.json.payload).touch }} for *{{ JSON.parse($('Log draft').item.json.payload).deal_name }}* ({{ $('Log draft').item.json.person_email }}) is in Gmail Drafts. Review and send it yourself; nothing is sent automatically.")
    wf.chain(c, q, el, loop); wf.link(loop, gp, 1)
    wf.chain(gp, em, sent, rep, dec, sync, sw)
    wf.link(sw, rb, 0); wf.chain(rb, rl, rn); wf.link(rn, ru, 0); wf.chain(ru, rs); wf.link(rs, loop); wf.link(rn, loop, 1)
    wf.link(sw, nb, 1); wf.chain(nb, nl, nn); wf.link(nn, nu, 0); wf.chain(nu, ns); wf.link(ns, loop); wf.link(nn, loop, 1)
    wf.link(sw, db, 2); wf.chain(db, dl, dn); wf.link(dn, llm, 0); wf.chain(llm, pd, gd, ds); wf.link(ds, loop); wf.link(dn, loop, 1)
    wf.link(sw, loop, 3)
    wf.dump("03-followup-timer-and-nurture.json", "Daily: count real sent touches and replies per deal in the outreach stage. Reply -> stop follow-ups. Touch due -> LLM draft in Gmail Drafts for human review. Max touches with no reply -> Nurture.")

# ================================================================ 04 transcripts
def wf_transcript():
    wf = WF("04 Meet transcript to CRM note")
    t = wf.add("Every 2 hours", "n8n-nodes-base.scheduleTrigger", 1.2,
               {"rule": {"interval": [{"field": "cronExpression", "expression": "__TRANSCRIPT_CRON__"}]}})
    c = load_config(wf, t)
    qb = code(wf, "Build Drive query", r"""const cfg = $('Load config').first().json.cfg.transcripts;
const since = new Date(Date.now() - cfg.lookback_hours * 3600e3).toISOString();
const names = cfg.file_name_contains.map(n => "name contains '" + n.replace(/'/g, "\\'") + "'").join(' or ');
return [{ json: { q: "(" + names + ") and mimeType = 'application/vnd.google-apps.document' and modifiedTime > '" + since + "' and trashed = false" } }];""")
    ds = wf.add("Find new transcripts", "n8n-nodes-base.googleDrive", 3,
        {"resource": "fileFolder", "searchMethod": "query", "queryString": "={{ $json.q }}",
         "returnAll": False, "limit": 50, "filter": {},
         "options": {"fields": ["id", "name", "createdTime", "modifiedTime", "webViewLink"]}},
        CRED["gdrive"], **RETRY)
    loop = wf.add("One transcript at a time", "n8n-nodes-base.splitInBatches", 3, {"batchSize": 1, "options": {}})
    be = code(wf, "Build transcript event", r"""return { json: { op: 'log', event_type: 'transcript_found', source: 'google_drive',
  idempotency_key: 'transcript:' + $json.id, occurred_at: $json.createdTime,
  payload: { file_id: $json.id, name: $json.name, url: $json.webViewLink, created: $json.createdTime } } };""", each=True)
    lg = log_event(wf, "Log transcript")
    nw = iff(wf, "Transcript new?", cond("={{ $json.duplicate }}", "false", typ="boolean"))
    doc = wf.add("Read transcript", "n8n-nodes-base.googleDocs", 2,
        {"operation": "get", "documentURL": "={{ JSON.parse($json.payload).file_id }}", "simple": True},
        CRED["gdocs"], **RETRY)
    cal = wf.add("Find calendar event", "n8n-nodes-base.googleCalendar", 1.3,
        {"operation": "getAll",
         "calendar": {"__rl": True, "mode": "id", "value": "__CALENDAR_ID__"},
         "returnAll": False, "limit": 20,
         "options": {"timeMin": "={{ new Date(new Date(JSON.parse($('Log transcript').item.json.payload).created).getTime() - 6*3600e3).toISOString() }}",
                     "timeMax": "={{ JSON.parse($('Log transcript').item.json.payload).created }}",
                     "singleEvents": True}},
        CRED["gcal"], alwaysOutputData=True, executeOnce=True, **RETRY)
    mt = code(wf, "Match attendees", r"""const cfg = $('Load config').first().json.cfg;
const own = cfg.booking.internal_email_domains.map(d => d.toLowerCase());
const ev = $('Log transcript').first().json; const p = JSON.parse(ev.payload);
const title = (p.name || '').split(' - ')[0].replace(/\s*\(.*?\)\s*$/, '').trim().toLowerCase();
const events = $input.all().map(i => i.json).filter(e => e.id);
const hit = events.find(e => (e.summary || '').toLowerCase().includes(title)) || null;
const emails = hit ? (hit.attendees || []).map(a => (a.email || '').toLowerCase())
  .filter(e => e && !own.includes(e.split('@')[1])) : [];
const text = ($('Read transcript').first().json.content || '').slice(0, cfg.transcripts.max_chars);
return [{ json: { event_id: ev.event_id, file: p, calendar_event: hit ? { id: hit.id, summary: hit.summary } : null, emails, text,
  attio_filter: { filter: emails.length ? { '$or': emails.map(e => ({ email_addresses: e })) } : { email_addresses: 'no-match@invalid' }, limit: 10 } } }];""")
    fp = http(wf, "Find attendees in CRM", "POST",
        "=https://api.attio.com/v2/objects/people/records/query", "={{ JSON.stringify($json.attio_filter) }}")
    pk = code(wf, "Pick deal", ATTIO_JS + r"""
const cfg = $('Load config').first().json.cfg; const m = $('Match attendees').first().json;
const people = $json.data || [];
const dealIds = people.flatMap(p => attrs(p, 'associated_deals'));
const companyIds = people.map(p => attr(p, 'company')).filter(Boolean);
return [{ json: { ...m, matched: dealIds.length > 0, deal_id: dealIds[0] || null, company_id: companyIds[0] || null,
  people: people.map(p => ({ id: p.id.record_id, email: attr(p, 'email_addresses') })) } }];""")
    ok = iff(wf, "Matched a deal?", cond("={{ $json.matched }}", "true", typ="boolean"))
    llm = http(wf, "LLM: summarise call", "POST",
        "={{ $('Load config').first().json.cfg.llm.base_url }}/chat/completions",
        "={{ JSON.stringify({ model: $('Load config').first().json.cfg.llm.models.summarising, temperature: 0.2, response_format: { type: 'json_object' }, messages: [ { role: 'system', content: $('Load config').first().json.cfg.prompts.call_summary_system + '\\n\\nICP rules: ' + JSON.stringify($('Load config').first().json.cfg.icp) }, { role: 'user', content: $json.text } ] }) }}",
        cred="llm")
    pn = code(wf, "Build note", r"""const m = $('Pick deal').first().json; let s;
try { s = JSON.parse($json.choices[0].message.content); } catch (e) { throw new Error('LLM summary was not JSON'); }
const list = a => (a || []).map(x => '- ' + x).join('\n') || '- none stated';
const md = '## Call summary (AI draft, check against transcript)\n' + (s.summary || '') +
  '\n\n### Pains\n' + list(s.pains) + '\n\n### ICP signals\n' + list(s.icp_signals) +
  '\n\n### Objections\n' + list(s.objections) + '\n\n### Next steps\n' + list(s.next_steps) +
  '\n\n### Suggested stage\n' + (s.suggested_stage || 'no change') +
  '\n\nTranscript: ' + m.file.url;
return [{ json: { note: { data: { parent_object: $('Load config').first().json.cfg.crm.deal_object, parent_record_id: m.deal_id,
  title: 'Call: ' + (m.calendar_event ? m.calendar_event.summary : m.file.name), format: 'markdown', content: md } }, summary: s, m } }];""")
    note = http(wf, "Attach note to deal", "POST", "=https://api.attio.com/v2/notes", "={{ JSON.stringify($json.note) }}")
    od = code(wf, "Outcome noted", r"""return [{ json: { op: 'outcome', event_id: $('Build note').first().json.m.event_id, outcome: 'done', detail: 'note ' + (($json.data || {}).id || {}).note_id } }];""")
    lo = log_event(wf, "Log note outcome")
    wk = iff(wf, "Agent webhook set?", cond("={{ $('Load config').first().json.cfg.agent.webhook_url }}", "notEmpty"))
    ag = http(wf, "Wake agent for follow-up", "POST", "={{ $('Load config').first().json.cfg.agent.webhook_url }}",
        "={{ JSON.stringify({ client_id: '__CLIENT_ID__', event: 'call_summarised', deal_id: $('Build note').first().json.m.deal_id, transcript_url: $('Build note').first().json.m.file.url, summary: $('Build note').first().json.summary, instructions: 'Draft follow-up email and CRM field updates for human approval. Do not send.' }) }}",
        cred="grokbot", onError="continueRegularOutput")
    sl = slack(wf, "Notify note", "=:clipboard: Call note added to the deal for *{{ $('Build note').first().json.note.data.title }}*. Suggested stage: {{ $('Build note').first().json.summary.suggested_stage || 'no change' }}. Field changes are suggestions only; update the CRM yourself.")
    us = slack(wf, "Flag unmatched transcript", "=:mag: Transcript *{{ $json.file.name }}* could not be matched to a deal (attendees: {{ $json.emails.join(', ') || 'none found' }}). <{{ $json.file.url }}|Open>")
    uo = code(wf, "Outcome unmatched", r"""return [{ json: { op: 'outcome', event_id: $('Pick deal').first().json.event_id, outcome: 'skipped', detail: 'no matching deal' } }];""")
    ul = log_event(wf, "Log unmatched")
    wf.chain(c, qb, ds, loop); wf.link(loop, be, 1); wf.chain(be, lg, nw)
    wf.link(nw, doc, 0); wf.link(nw, loop, 1)
    wf.chain(doc, cal, mt, fp, pk, ok)
    wf.link(ok, llm, 0); wf.chain(llm, pn, note, od, lo, wk); wf.link(wk, ag, 0); wf.link(ag, sl); wf.link(wk, sl, 1); wf.link(sl, loop)
    wf.link(ok, us, 1); wf.chain(us, uo, ul); wf.link(ul, loop)
    wf.dump("04-meet-transcript-to-crm-note.json", "Find new Meet transcripts in Drive, match attendees to a deal, LLM summary as a CRM note, optional agent wake-up. Never edits stage or fields.")

# ================================================================ 05 reconciliation
def wf_recon():
    wf = WF("05 Nightly reconciliation")
    t = wf.add("Nightly", "n8n-nodes-base.scheduleTrigger", 1.2,
               {"rule": {"interval": [{"field": "cronExpression", "expression": "__RECON_CRON__"}]}})
    c = load_config(wf, t)
    pag = lambda: {"paginationMode": "updateAParameterInEachRequest",
                   "parameters": {"parameters": [{"type": "body", "name": "offset", "value": "={{ $pageCount * 500 }}"}]},
                   "paginationCompleteWhen": "other",
                   "completeExpression": "={{ ($response.body.data || []).length < 500 }}",
                   "limitPagesFetched": True, "maxRequests": 40, "requestInterval": 250}
    d = http(wf, "All deals", "POST", "=https://api.attio.com/v2/objects/{{ $('Load config').first().json.cfg.crm.deal_object }}/records/query",
             "={{ JSON.stringify({ limit: 500, offset: 0 }) }}", pagination=pag(), executeOnce=True)
    p = http(wf, "All people", "POST", "=https://api.attio.com/v2/objects/people/records/query",
             "={{ JSON.stringify({ limit: 500, offset: 0 }) }}", pagination=pag(), executeOnce=True)
    a = http(wf, "Apollo saved contacts (0 credits)", "POST", "=https://api.apollo.io/api/v1/contacts/search",
             "={{ JSON.stringify({ page: 1, per_page: 100 }) }}", cred="apollo",
             pagination={"paginationMode": "updateAParameterInEachRequest",
                         "parameters": {"parameters": [{"type": "body", "name": "page", "value": "={{ $pageCount + 1 }}"}]},
                         "paginationCompleteWhen": "other",
                         "completeExpression": "={{ $response.body.pagination ? $response.body.pagination.page >= $response.body.pagination.total_pages : true }}",
                         "limitPagesFetched": True, "maxRequests": 20, "requestInterval": 1500},
             executeOnce=True, onError="continueRegularOutput")
    ls = wf.add("Last logged stage per deal", "n8n-nodes-base.postgres", 2.5,
        {"operation": "executeQuery",
         "query": "SELECT DISTINCT ON (deal_id) deal_id, to_stage, occurred_at\nFROM sales_events\nWHERE client_id = $1 AND event_type LIKE 'stage_changed%' AND deal_id IS NOT NULL\nORDER BY deal_id, occurred_at DESC;",
         "options": {"queryReplacement": "={{ ['__CLIENT_ID__'] }}"}}, CRED["pg"], executeOnce=True, alwaysOutputData=True, **RETRY)
    lo = wf.add("Events with no outcome", "n8n-nodes-base.postgres", 2.5,
        {"operation": "executeQuery",
         "query": "SELECT e.event_id, e.event_type, e.workflow, e.received_at FROM sales_events e\nWHERE e.client_id = $1 AND e.received_at < now() - interval '1 hour' AND e.received_at > now() - interval '7 days'\n  AND e.event_type NOT IN (SELECT unnest($2::text[]))\n  AND NOT EXISTS (SELECT 1 FROM sales_event_outcomes o WHERE o.event_id = e.event_id)\nUNION ALL\nSELECT NULL, 'workflow_error', workflow_name, occurred_at FROM automation_errors\nWHERE client_id = $1 AND occurred_at > now() - interval '24 hours';",
         "options": {"queryReplacement": "={{ ['__CLIENT_ID__', '{' + $('Load config').first().json.cfg.reconciliation.events_without_outcome_ok.join(',') + '}'] }}"}},
        CRED["pg"], executeOnce=True, alwaysOutputData=True, **RETRY)
    rules = code(wf, "Apply rules", build_event_js(r"""const R = cfg.reconciliation; const F = cfg.fields; const S = cfg.crm.stage_attribute;
const deals = $('All deals').all().flatMap(i => i.json.data || []);
const people = $('All people').all().flatMap(i => i.json.data || []);
const apollo = $('Apollo saved contacts (0 credits)').all().flatMap(i => i.json.contacts || []);
const logged = Object.fromEntries($('Last logged stage per deal').all().filter(i => i.json.deal_id).map(i => [i.json.deal_id, i.json.to_stage]));
const allowed = new Set(cfg.transitions.map(t => t.from + '>' + t.to).concat((cfg.allowed_shortcuts || []).map(t => t.from + '>' + t.to)));
const stageCfg = Object.fromEntries(cfg.stages.map(s => [s.title, s]));
const findings = { stuck: [], missing_fields: [], skipped_or_unlogged: [], overdue_next_step: [], no_contact: [], apollo_missing: [], legacy_stage: [], automation_gaps: [] };
const backfill = []; const now = Date.now();
for (const d of deals) {
  const id = d.id.record_id, name = attr(d, 'name'), stage = attr(d, S);
  const sc = stageCfg[stage];
  if (!sc) { findings.legacy_stage.push(name + ' is in "' + stage + '" (not in config)'); continue; }
  const since = stageSince(d, cfg); const days = since ? Math.floor((now - Date.parse(since)) / 864e5) : null;
  if (sc.stuck_after_days && days !== null && days > sc.stuck_after_days) findings.stuck.push(name + ': ' + days + 'd in ' + stage + ' (limit ' + sc.stuck_after_days + ')');
  const miss = (sc.required_fields || []).filter(f => { const v = f === 'associated_people' ? attrs(d, f).length : attr(d, f); return v === null || v === false || v === 0 || v === ''; });
  if (miss.length) findings.missing_fields.push(name + ' [' + stage + ']: ' + miss.join(', '));
  for (const [f, val] of Object.entries(sc.required_values || {})) if (attr(d, f) !== val) findings.missing_fields.push(name + ' [' + stage + ']: ' + f + ' must be "' + val + '"');
  const nsd = attr(d, F.next_step_date);
  if (nsd && nsd < today() && !sc.terminal) findings.overdue_next_step.push(name + ': next step due ' + nsd);
  if (!sc.terminal && stage !== cfg.stages[0].title && !attrs(d, 'associated_people').length) findings.no_contact.push(name + ' [' + stage + ']');
  const prev = logged[id] || null;
  if (prev !== stage) {
    if (prev === null && stage === cfg.stages[0].title) continue; // new lead, nothing to log
    const ok = prev !== null && allowed.has(prev + '>' + stage);
    if (!ok) findings.skipped_or_unlogged.push(name + ': ' + (prev || '(never logged)') + ' -> ' + stage);
    backfill.push({ op: 'log', event_type: 'stage_changed_reconciled', source: 'n8n:reconciliation',
      idempotency_key: 'recon:' + id + ':' + stage + ':' + (since || ''), deal_id: id, from_stage: prev, to_stage: stage,
      kpi: (cfg.transitions.find(t => t.from === prev && t.to === stage) || {}).kpi || null, occurred_at: since || new Date().toISOString(),
      payload: { deal_name: name, allowed: ok } });
  }
}
if (R.check_apollo) {
  const known = new Set(people.flatMap(p => attrs(p, 'email_addresses')).map(e => (e || '').toLowerCase()));
  for (const c of apollo) if (c.email && !known.has(c.email.toLowerCase())) findings.apollo_missing.push((c.name || c.first_name + ' ' + c.last_name) + ' <' + c.email + '> ' + (c.organization_name || ''));
}
for (const r of $('Events with no outcome').all().map(i => i.json).filter(j => j.event_type)) findings.automation_gaps.push(r.event_type + ' in ' + r.workflow + ' at ' + r.received_at);
const total = Object.values(findings).reduce((n, a) => n + a.length, 0);
return [{ json: { findings, total, backfill, deals: deals.length } }];"""))
    fm = code(wf, "Format digest", r"""const { findings, total, deals } = $json; const max = $('Load config').first().json.cfg.reconciliation.max_lines_per_section;
const titles = { stuck: 'Stuck in stage', missing_fields: 'Missing required fields', skipped_or_unlogged: 'Skipped stage or unlogged change',
  overdue_next_step: 'Overdue next step', no_contact: 'Open deal with no contact', apollo_missing: 'In Apollo but not in CRM',
  legacy_stage: 'Deal in a stage not in config', automation_gaps: 'Automation gaps (no outcome / errors)' };
let text = total ? ':mag: *Nightly pipeline check [__CLIENT_ID__]*: ' + total + ' issue(s) across ' + deals + ' deals\n' : ':white_check_mark: Nightly pipeline check [__CLIENT_ID__]: ' + deals + ' deals, no issues.';
for (const [k, arr] of Object.entries(findings)) if (arr.length) text += '\n*' + titles[k] + '* (' + arr.length + ')\n' + arr.slice(0, max).map(x => '• ' + x).join('\n') + (arr.length > max ? '\n• …' : '');
return [{ json: { text } }];""")
    s = slack(wf, "Post digest", "={{ $json.text }}")
    ev = code(wf, "Build run event", r"""const r = $('Apply rules').first().json;
return [{ json: { op: 'log', event_type: 'reconciliation_run', source: 'n8n:reconciliation', idempotency_key: 'recon-run:' + $execution.id,
  payload: { total: r.total, counts: Object.fromEntries(Object.entries(r.findings).map(([k, v]) => [k, v.length])) } } }];""")
    l1 = log_event(wf, "Log run")
    bf = code(wf, "Backfill missed stage changes", r"""return $('Apply rules').first().json.backfill.map(b => ({ json: b }));""")
    l2 = log_event(wf, "Log backfill")
    wf.chain(c, d, p, a, ls, lo, rules, fm, s, ev, l1)
    wf.link(rules, bf); wf.link(bf, l2)
    wf.dump("05-nightly-reconciliation.json", "Nightly: stuck deals, missing required fields, skipped/unlogged stage changes (backfilled into the log), overdue next steps, Apollo contacts missing from the CRM, automation gaps -> one Slack digest.")

# ================================================================ 06 stage guard
def wf_guard():
    wf = WF("06 CRM stage change guard")
    t = wf.add("Attio webhook", "n8n-nodes-base.webhook", 2,
               {"httpMethod": "POST", "path": "ss/__CLIENT_ID__/__WEBHOOK_TOKEN__/attio", "responseMode": "onReceived",
                "options": {"rawBody": True}}, webhookId=str(uuid.uuid5(NS, "guard-webhook")))
    c = load_config(wf, t)
    ex = code(wf, "Extract deal events", r"""// The payload is only a hint: we re-read the deal from Attio, so a forged call
// can at worst cause a re-read. See SPEC.md for optional signature checking.
const cfg = $('Load config').first().json.cfg; const out = [];
for (const it of $input.all()) {
  const body = it.json.body || {};
  for (const e of (body.events || [])) {
    if (!['record.updated', 'record.created'].includes(e.event_type)) continue;
    const id = e.id || {};
    if (id.object_id !== cfg.crm.deal_object_id) continue;
    if (e.event_type === 'record.updated' && id.attribute_id !== cfg.crm.stage_attribute_id) continue;
    out.push({ json: { deal_id: id.record_id, attio_event: e.event_type, actor: e.actor || null } });
  }
}
return out;""")
    g = http(wf, "Get deal", "GET", "=https://api.attio.com/v2/objects/{{ $('Load config').first().json.cfg.crm.deal_object }}/records/{{ $json.deal_id }}")
    lp = wf.add("Last logged stage", "n8n-nodes-base.postgres", 2.5,
        {"operation": "executeQuery",
         "query": "SELECT COALESCE((SELECT to_stage FROM sales_events WHERE client_id = $1 AND deal_id = $2 AND event_type LIKE 'stage_changed%' ORDER BY occurred_at DESC LIMIT 1), '') AS last_stage;",
         "options": {"queryBatching": "independently", "queryReplacement": "={{ ['__CLIENT_ID__', $json.data.id.record_id] }}"}},
        CRED["pg"], **RETRY)
    v = code(wf, "Validate transition", build_event_js(r"""const d = $('Get deal').item.json.data; const S = cfg.crm.stage_attribute;
const to = attr(d, S); const from = $json.last_stage || null; const since = stageSince(d, cfg);
const sc = cfg.stages.find(s => s.title === to);
const tr = cfg.transitions.find(t => t.from === from && t.to === to);
const shortcut = (cfg.allowed_shortcuts || []).find(t => t.from === from && t.to === to);
const problems = [];
if (!sc) problems.push('stage "' + to + '" is not in config');
else {
  if (from && !tr && !shortcut) problems.push('transition ' + from + ' -> ' + to + ' is not in the process');
  for (const f of (sc.required_fields || [])) { const val = f === 'associated_people' ? attrs(d, f).length : attr(d, f); if (val === null || val === false || val === 0 || val === '') problems.push('missing ' + f); }
  for (const [f, val] of Object.entries(sc.required_values || {})) if (attr(d, f) !== val) problems.push(f + ' must be "' + val + '"');
}
return { json: { changed: from !== to, op: 'log', event_type: 'stage_changed', source: 'attio:webhook',
  idempotency_key: 'stage:' + d.id.record_id + ':' + to + ':' + since, deal_id: d.id.record_id,
  from_stage: from, to_stage: to, kpi: tr ? tr.kpi : (shortcut ? 'Shortcut' : null), occurred_at: since,
  payload: { deal_name: attr(d, 'name'), problems, actor: $('Get deal').item.json.actor || null },
  wake_agent: !!(sc && sc.wake_agent) } };"""), each=True)
    ch = iff(wf, "Stage changed?", cond("={{ $json.changed }}", "true", typ="boolean"))
    lg = log_event(wf, "Log stage change")
    nw = iff(wf, "Change new?", cond("={{ $json.duplicate }}", "false", typ="boolean"))
    st = http(wf, "Stamp stage entered", "PATCH",
        "=https://api.attio.com/v2/objects/{{ $('Load config').first().json.cfg.crm.deal_object }}/records/{{ $json.deal_id }}",
        "={{ JSON.stringify({ data: { values: { [$('Load config').first().json.cfg.fields.stage_entered_at]: $json.occurred_at || new Date().toISOString(), [$('Load config').first().json.cfg.fields.last_automation_event_id]: $json.event_id } } }) }}")
    pr = iff(wf, "Rule broken?", cond("={{ JSON.parse($('Log stage change').item.json.payload).problems.length }}", "gt", 0, typ="number"))
    al = slack(wf, "Alert rule broken", "=:warning: *{{ JSON.parse($('Log stage change').item.json.payload).deal_name }}* moved {{ $('Log stage change').item.json.from_stage || '(new)' }} → {{ $('Log stage change').item.json.to_stage }} but: {{ JSON.parse($('Log stage change').item.json.payload).problems.join('; ') }}. Fix the deal in the CRM; the change was logged, not reverted.")
    wa = iff(wf, "Wake agent for this stage?", cond("={{ $('Validate transition').item.json.wake_agent && !!$('Load config').first().json.cfg.agent.webhook_url }}", "true", typ="boolean"))
    ag = http(wf, "Wake agent", "POST", "={{ $('Load config').first().json.cfg.agent.webhook_url }}",
        "={{ JSON.stringify({ client_id: '__CLIENT_ID__', event: 'stage_changed', deal_id: $('Log stage change').item.json.deal_id, from_stage: $('Log stage change').item.json.from_stage, to_stage: $('Log stage change').item.json.to_stage, event_id: $('Log stage change').item.json.event_id, instructions: 'Prepare the next-step work for this stage as drafts for human approval. Do not send anything.' }) }}",
        cred="grokbot", onError="continueRegularOutput")
    wf.chain(c, ex, g, lp, v, ch); wf.link(ch, lg, 0); wf.chain(lg, nw); wf.link(nw, st, 0); wf.chain(st, pr)
    wf.link(pr, al, 0); wf.link(al, wa); wf.link(pr, wa, 1); wf.link(wa, ag, 0)
    wf.dump("06-crm-stage-change-guard.json", "Attio webhook on deal stage change: log it with its KPI label, check the transition and required fields against config, alert on violations, optionally wake the agent.")

# ================================================================ 07 dashboard data API
DASH_BUILD_JS = r"""
const D = cfg.dashboard || {}; const S = cfg.crm.stage_attribute; const F = cfg.fields;
const sd = $getWorkflowStaticData('global');
const ttl = Number(D.cache_seconds ?? 300);
const stale = (why) => {
  if (!sd.cache) throw new Error('Dashboard data unavailable (' + why + ') and nothing is cached yet');
  return [{ json: { payload: { ...sd.cache.payload, stale: true, stale_reason: why,
    cache: { hit: true, stale: true, age_seconds: Math.round((Date.now() - sd.cache.at) / 1000), ttl_seconds: ttl } } } }];
};
const fe = $('Fetch errors').first().json;
if (!fe.pages || fe.errors) return stale('CRM request failed');
const dealItems = $('All deals').all();
const hist = $('Stage history').first().json;
if (!hist || hist.error || hist.changes === undefined) return stale('event log query failed');
const mem = $('Workspace members').first().json;
const names = {};
for (const m of ((mem && mem.data) || [])) {
  const id = m.id && m.id.workspace_member_id;
  if (id) names[id] = [m.first_name, m.last_name].filter(Boolean).join(' ') || m.email_address || id;
}
const ownerOf = (rec) => { const a = ((rec.values || {}).owner || [])[0]; return a && a.referenced_actor_id ? (names[a.referenced_actor_id] || null) : null; };
const stageSet = new Set(cfg.stages.map(s => s.title));
const tpl = D.crm_record_url_template || '';
const deals = []; const unmapped = {};
for (const rec of dealItems.flatMap(i => i.json.data)) {
  const id = rec.id.record_id; const stage = attr(rec, S);
  if (!stageSet.has(stage)) { const k = stage || '(no stage)'; unmapped[k] = (unmapped[k] || 0) + 1; continue; }
  const extra = {};
  for (const [key, slug] of Object.entries(D.deal_fields || {})) extra[key] = attr(rec, slug);
  deals.push({ id, name: attr(rec, 'name') || '(unnamed)', stage,
    stage_entered_at: stageSince(rec, cfg) || attr(rec, F.stage_entered_at) || rec.created_at,
    created_at: rec.created_at, owner: ownerOf(rec), value: attr(rec, 'value'),
    next_step: attr(rec, F.next_step), next_step_date: attr(rec, F.next_step_date), ...extra,
    contact_name: extra.contact_name || attr(rec, 'contact_name'),
    contact_email: extra.contact_email || attr(rec, 'email'),
    contact_phone: extra.contact_phone || attr(rec, 'phone'),
    contact_title: extra.contact_title || attr(rec, 'job_title'),
    recommended_entry: extra.recommended_entry || null,
    stakeholder_roles: extra.stakeholder_roles || null,
    crm_url: tpl ? tpl.replace('{id}', id) : (rec.web_url || null) });
}
const changes = (typeof hist.changes === 'string' ? JSON.parse(hist.changes) : hist.changes) || [];
const payload = {
  schema_version: 1, generated_at: new Date().toISOString(), sample: false, source: 'n8n',
  client: { id: cfg.client_id, display_name: cfg.display_name, timezone: cfg.timezone },
  branding: cfg.branding || {},
  dashboard: { currency: D.currency, crm_link_label: D.crm_link_label, periods: D.periods, default_period: D.default_period,
    headline: D.headline, layout: D.layout },
  stages_config: cfg.stages.map(s => ({ title: s.title, stuck_after_days: s.stuck_after_days ?? null })),
  deals, stage_changes: changes,
  unmapped_stages: Object.entries(unmapped).map(([stage, count]) => ({ stage, count })),
  cache: { hit: false, stale: false, age_seconds: 0, ttl_seconds: ttl },
};
sd.cache = { at: Date.now(), payload };
return [{ json: { payload } }];
"""

def wf_dashboard():
    wf = WF("07 Dashboard data API")
    t = wf.add("Dashboard data", "n8n-nodes-base.webhook", 2,
               {"httpMethod": "GET", "path": "ss/__CLIENT_ID__/dashboard/__DASH_TOKEN__", "responseMode": "responseNode", "options": {}},
               webhookId=str(uuid.uuid5(NS, "dashboard-webhook")))
    c = load_config(wf, t)
    ck = code(wf, "Check cache", r"""// Serve the cached payload for cache_seconds (default 300) unless ?refresh=1.
// Cache lives in this workflow's static data (works in production executions, not manual test runs).
const cfg = $('Load config').first().json.cfg;
const ttl = Number((cfg.dashboard || {}).cache_seconds ?? 300) * 1000;
const sd = $getWorkflowStaticData('global');
const q = $('Dashboard data').first().json.query || {};
const c = sd.cache;
if (q.refresh !== '1' && c && c.at && Date.now() - c.at < ttl) {
  return [{ json: { hit: true, payload: { ...c.payload, cache: { hit: true, stale: false, age_seconds: Math.round((Date.now() - c.at) / 1000), ttl_seconds: ttl / 1000 } } } }];
}
return [{ json: { hit: false } }];""")
    hit = iff(wf, "Cache hit?", cond("={{ $json.hit }}", "true", None, "boolean"))
    resp_opts = {"responseCode": 200, "responseHeaders": {"entries": [
        {"name": "Content-Type", "value": "application/json; charset=utf-8"},
        {"name": "Cache-Control", "value": "no-store"}]}}
    r1 = wf.add("Respond (cached)", "n8n-nodes-base.respondToWebhook", 1.1,
                {"respondWith": "json", "responseBody": "={{ $json.payload }}", "options": resp_opts})
    pag = {"paginationMode": "updateAParameterInEachRequest",
           "parameters": {"parameters": [{"type": "body", "name": "offset", "value": "={{ $pageCount * 500 }}"}]},
           "paginationCompleteWhen": "other",
           "completeExpression": "={{ ($response.body.data || []).length < 500 }}",
           "limitPagesFetched": True, "maxRequests": 40, "requestInterval": 250}
    d = http(wf, "All deals", "POST", "=https://api.attio.com/v2/objects/{{ $('Load config').first().json.cfg.crm.deal_object }}/records/query",
             "={{ JSON.stringify({ limit: 500, offset: 0 }) }}", pagination=pag, executeOnce=True, onError="continueRegularOutput")
    fe = code(wf, "Fetch errors", r"""// Marks how many CRM pages failed so Build payload does not cache a half-empty dashboard.
const items = $('All deals').all();
const errors = items.filter(i => i.json.error || !Array.isArray(i.json.data)).length;
return [{ json: { errors, pages: items.length } }];""", executeOnce=True)
    m = http(wf, "Workspace members", "GET", "https://api.attio.com/v2/workspace_members", executeOnce=True,
             onError="continueRegularOutput")
    h = wf.add("Stage history", "n8n-nodes-base.postgres", 2.5,
               {"operation": "executeQuery",
                "query": ("SELECT COALESCE(json_agg(row_to_json(t) ORDER BY t.occurred_at), '[]'::json) AS changes FROM (\n"
                          "  SELECT deal_id, from_stage, to_stage, occurred_at, kpi, event_type, payload->>'deal_name' AS deal_name\n"
                          "  FROM sales_events\n"
                          "  WHERE client_id = $1 AND event_type LIKE 'stage_changed%' AND deal_id IS NOT NULL\n"
                          "    AND occurred_at >= now() - ($2::int * interval '1 day')\n"
                          "  ORDER BY occurred_at LIMIT 50000) t;"),
                "options": {"queryReplacement": "={{ ['__CLIENT_ID__', $('Load config').first().json.cfg.dashboard.history_days || 400] }}"}},
               CRED["pg"], executeOnce=True, alwaysOutputData=True, onError="continueRegularOutput", **RETRY)
    b = code(wf, "Build payload", build_event_js(DASH_BUILD_JS))
    r2 = wf.add("Respond (fresh)", "n8n-nodes-base.respondToWebhook", 1.1,
                {"respondWith": "json", "responseBody": "={{ $json.payload }}", "options": resp_opts})
    wf.chain(c, ck, hit)
    wf.link(hit, r1, 0); wf.link(hit, d, 1)
    wf.chain(d, fe, m, h, b, r2)
    wf.dump("07-dashboard-data-api.json", "GET webhook for the KPI dashboard: reads Attio deals and the Postgres event log, returns one JSON payload (schema in dashboard/README.md), cached ~5 minutes.")

# ================================================================ render
def strip_jsonc(s):
    out, i, n, ins = [], 0, len(s), False
    while i < n:
        ch = s[i]
        if ins:
            out.append(ch)
            if ch == "\\": out.append(s[i + 1]); i += 2; continue
            if ch == '"': ins = False
            i += 1; continue
        if ch == '"': ins = True; out.append(ch); i += 1; continue
        if s.startswith("//", i): i = s.find("\n", i) if s.find("\n", i) != -1 else n; continue
        if s.startswith("/*", i): i = s.find("*/", i) + 2; continue
        out.append(ch); i += 1
    txt = re.sub(r",(\s*[}\]])", r"\1", "".join(out))
    return json.loads(txt)

RESERVED_IDS = {"webhook", "webhook-test", "webhook-waiting", "rest", "assets", "static", "healthz", "metrics", "signin", "signup",
                "home", "workflows", "credentials", "settings", "types", "icons", "form", "form-test", "form-waiting", "mcp",
                "api", "dashboard", "auth", "internal", "favicon.ico", "robots.txt"}

# Same shape as auth/ids.py HOST_RE. A custom domain is a lowercase FQDN, not the n8n host.
HOST_RE = re.compile(r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")

CADDY_TPL = """# Generated by `python3 tools/build_workflows.py render {cid}`. Contains the dashboard webhook token: never commit.
# Imported inside the n8n site. Serves /{cid}/ behind a magic-link session for this client only.
redir /{cid} /{cid}/ 308
handle /{cid}/* {{
	forward_auth auth:8787 {{
		uri /internal/authorize
		header_up X-Forwarded-Uri {{http.request.uri}}
		header_up X-Forwarded-Method {{http.request.method}}
		header_up X-Forwarded-Host {{http.request.host}}
		header_up X-Forwarded-Proto {{http.request.scheme}}
		header_up X-Auth-Org {cid}
		transport http {{
			dial_timeout 2s
			response_header_timeout 5s
		}}
	}}
	header {{
		Cache-Control "no-store"
		X-Robots-Tag "noindex, nofollow"
		Referrer-Policy "no-referrer"
{csp}
	}}
	# Data: the browser calls ./api/data; Caddy forwards it to this client's n8n workflow 07. The token never reaches the browser.
	handle /{cid}/api/data {{
		rewrite * /webhook/ss/{cid}/dashboard/{token}
		reverse_proxy n8n:5678
	}}
	# Client files that may be public to dashboard users (logo): clients/{cid}/public/ only, never client.json.
	handle /{cid}/assets/* {{
		uri strip_prefix /{cid}/assets
		root * /srv/clients/{cid}/public
		file_server
	}}
	handle {{
		uri strip_prefix /{cid}
		root * /srv/dashboard
		file_server
	}}
}}
"""

HOST_TPL = """# Generated by `python3 tools/build_workflows.py render {cid}`. Contains the dashboard webhook token: never commit.
# Site block for {domain}. Import from the top level of deploy/Caddyfile, not inside the n8n site.
# DNS for {domain} must point at this server. /{cid}/ on the n8n host stays available until you remove it.
{domain} {{
	encode zstd gzip
	header {{
		Strict-Transport-Security "max-age=31536000; includeSubDomains"
		X-Content-Type-Options "nosniff"
		X-Frame-Options "SAMEORIGIN"
		Referrer-Policy "strict-origin-when-cross-origin"
		-Server
	}}
	handle /auth/* {{
		reverse_proxy auth:8787 {{
			header_up X-Forwarded-Host {{http.request.host}}
			header_up X-Forwarded-Proto {{http.request.scheme}}
		}}
	}}
	handle {{
		forward_auth auth:8787 {{
			uri /internal/authorize
			header_up X-Forwarded-Uri {{http.request.uri}}
			header_up X-Forwarded-Method {{http.request.method}}
			header_up X-Forwarded-Host {{http.request.host}}
			header_up X-Forwarded-Proto {{http.request.scheme}}
			header_up X-Auth-Org {cid}
			transport http {{
				dial_timeout 2s
				response_header_timeout 5s
			}}
		}}
		header {{
			Cache-Control "no-store"
			X-Robots-Tag "noindex, nofollow"
			Referrer-Policy "no-referrer"
{csp}
		}}
		handle /api/data {{
			rewrite * /webhook/ss/{cid}/dashboard/{token}
			reverse_proxy n8n:5678
		}}
		handle /assets/* {{
			uri strip_prefix /assets
			root * /srv/clients/{cid}/public
			file_server
		}}
		handle {{
			root * /srv/dashboard
			file_server
		}}
	}}
}}
"""

CSP = ("\t\tContent-Security-Policy \"default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
       "script-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'\"")

def caddy_snippet(client, token, has_font=False):
    """Caddy site snippet for one dashboard. The webhook token stays server-side."""
    if client in RESERVED_IDS or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,40}", client):
        raise SystemExit("client_id %r is reserved or not a valid slug" % client)
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", str(token)):
        raise SystemExit("dashboard.webhook_path_token must be 16-128 url-safe characters (openssl rand -hex 16)")
    return CADDY_TPL.format(cid=client, token=token, csp="" if has_font else CSP)

def custom_domain_of(value):
    """dashboard.custom_domain, or None when unset. Raises SystemExit when invalid."""
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text or text == "null" or "REPLACE_" in text:
        return None
    if not HOST_RE.fullmatch(text):
        raise SystemExit(
            "dashboard.custom_domain must be a lowercase hostname such as sales.example.com (no scheme, port, or path)"
        )
    return text

def caddy_host_snippet(client, token, domain, has_font=False):
    """Top-level Caddy site block so the dashboard is https://<domain>/."""
    caddy_snippet(client, token, has_font)
    domain = custom_domain_of(domain)
    if not domain:
        raise SystemExit("dashboard.custom_domain is required for a hostname site block")
    return HOST_TPL.format(domain=domain, cid=client, token=token, csp="" if has_font else CSP)

MESSAGE_CHANNELS = ("email", "linkedin", "sms", "calendar", "call", "slack", "voice")
_VAR_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*$")
NODE_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,40}$")

def _check_message(msg, where):
    """Validate one dashboard message template. Raises SystemExit with a path-like where."""
    if not isinstance(msg, dict):
        raise SystemExit("%s: each message must be an object" % where)
    for key in ("id", "label", "channel", "trigger", "body"):
        val = msg.get(key)
        if not isinstance(val, str) or not val.strip():
            raise SystemExit("%s: %s must be a non-empty string" % (where, key))
    if msg["channel"] not in MESSAGE_CHANNELS:
        raise SystemExit("%s: channel must be one of %s" % (where, ", ".join(MESSAGE_CHANNELS)))
    if "subject" in msg and msg["subject"] is not None and not isinstance(msg["subject"], str):
        raise SystemExit("%s: subject must be a string" % where)
    if "notes" in msg and msg["notes"] is not None and not isinstance(msg["notes"], str):
        raise SystemExit("%s: notes must be a string" % where)
    if "touchpoint" in msg and msg["touchpoint"] is not None:
        if isinstance(msg["touchpoint"], bool) or not isinstance(msg["touchpoint"], int) or not (1 <= msg["touchpoint"] <= 20):
            raise SystemExit("%s: touchpoint must be an integer 1-20" % where)
    if "day_offset" in msg and msg["day_offset"] is not None:
        if isinstance(msg["day_offset"], bool) or not isinstance(msg["day_offset"], int) or not (0 <= msg["day_offset"] <= 365):
            raise SystemExit("%s: day_offset must be an integer 0-365" % where)
    if "active" in msg and not isinstance(msg["active"], bool):
        raise SystemExit("%s: active must be true or false" % where)
    samples = msg.get("sample_values", None)
    if samples is not None:
        if not isinstance(samples, dict):
            raise SystemExit("%s: sample_values must be an object" % where)
        for k, v in samples.items():
            if not isinstance(k, str) or not _VAR_NAME.match(k):
                raise SystemExit("%s: sample_values key %r is not a {{variable}} name" % (where, k))
            if isinstance(v, bool) or not isinstance(v, (str, int, float)):
                raise SystemExit("%s: sample_values.%s must be a string or number" % (where, k))
    return msg

def _check_message_list(msgs, where):
    if not isinstance(msgs, list):
        raise SystemExit("%s must be an array" % where)
    seen = set()
    for i, msg in enumerate(msgs):
        _check_message(msg, "%s[%d]" % (where, i))
        if msg["id"] in seen:
            raise SystemExit("%s: duplicate message id %r" % (where, msg["id"]))
        seen.add(msg["id"])
    return msgs

def attach_node_messages(layout, messages_map):
    """Copy dashboard.messages (keyed by layout node id) onto layout nodes.

    A key in messages_map replaces that node's own messages array. Nodes omitted from the
    map keep a messages array already stored on the layout node. An empty array clears it.
    The dashboard payload returns these on dashboard.layout.nodes[].messages (workflow 07
    already sends the layout through unchanged).
    """
    if not isinstance(layout, dict):
        raise SystemExit("dashboard layout is missing")
    nodes = layout.get("nodes") or []
    if not isinstance(nodes, list):
        raise SystemExit("dashboard layout nodes must be an array")
    idset = set()
    for n in nodes:
        if not isinstance(n, dict) or not isinstance(n.get("id"), str) or not n["id"]:
            raise SystemExit("layout node is missing id")
        if n["id"] in idset:
            raise SystemExit("duplicate layout node id %r" % n["id"])
        idset.add(n["id"])
    messages_map = messages_map or {}
    if not isinstance(messages_map, dict):
        raise SystemExit("dashboard.messages must be an object keyed by layout node id")
    for nid, msgs in messages_map.items():
        if nid not in idset:
            raise SystemExit("dashboard.messages key %r is not a layout node id" % nid)
        _check_message_list(msgs, "dashboard.messages[%s]" % nid)
    for n in nodes:
        if n["id"] in messages_map:
            if messages_map[n["id"]]:
                n["messages"] = messages_map[n["id"]]
            else:
                n.pop("messages", None)
            continue
        own = n.get("messages")
        if not own:
            n.pop("messages", None)
            continue
        _check_message_list(own, "layout node %s messages" % n["id"])
    return layout

def attach_node_settings(layout, settings_map):
    """Copy dashboard.node_settings onto layout nodes. Missing keys keep layout defaults."""
    settings_map = settings_map or {}
    if not isinstance(settings_map, dict):
        raise SystemExit("dashboard.node_settings must be an object keyed by layout node id")
    nodes = {n["id"]: n for n in (layout.get("nodes") or []) if isinstance(n, dict) and n.get("id")}
    for nid, settings in settings_map.items():
        if nid not in nodes:
            raise SystemExit("dashboard.node_settings key %r is not a layout node id" % nid)
        nodes[nid]["settings"] = _check_node_settings(settings, "dashboard.node_settings[%s]" % nid)
    for n in layout.get("nodes") or []:
        own = n.get("settings")
        if own:
            n["settings"] = _check_node_settings(own, "layout node %s settings" % n.get("id"))
    return layout

def _check_node_settings(settings, where):
    if not isinstance(settings, dict):
        raise SystemExit("%s must be an object" % where)
    handling = settings.get("handling", "manual")
    if handling not in ("manual", "automated"):
        raise SystemExit("%s: handling must be manual or automated" % where)
    kind = settings.get("kind", "human")
    if kind not in ("human", "messaging", "ai_voice", "decision"):
        raise SystemExit("%s: kind must be human, messaging, ai_voice, or decision" % where)
    share = settings.get("test_share_pct", None)
    if share is not None:
        if isinstance(share, bool) or not isinstance(share, int) or not (0 <= share <= 100):
            raise SystemExit("%s: test_share_pct must be an integer 0-100" % where)
    live = settings.get("live_dialing", False)
    if live not in (False, True):
        raise SystemExit("%s: live_dialing must be true or false" % where)
    if live:
        raise SystemExit("%s: live_dialing must stay false until a telephony provider is configured" % where)
    out = {"handling": handling, "kind": kind, "live_dialing": False}
    if share is not None:
        out["test_share_pct"] = share
    elif kind == "ai_voice":
        out["test_share_pct"] = 20
    return out

def dashboard_snippets(client, cfg, cdir):
    """Embeds the layout file into client.json's dashboard block and writes the Caddy snippet. Returns the token."""
    D = cfg.get("dashboard")
    snippet = cdir / "dashboard.caddy"
    host_client = cdir / "dashboard.host.caddy"
    host_generated = ROOT / "deploy" / "dashboards" / "hosts" / ("%s.caddy" % client)
    if not D:
        for path in (snippet, host_client, host_generated):
            if path.exists(): path.unlink()
        return "unused"
    if client in RESERVED_IDS:
        raise SystemExit("client_id %r is reserved (it would clash with an n8n or auth URL)" % client)
    lf = cdir / D.get("layout_file", "dashboard-layout.json")
    if not lf.exists(): raise SystemExit("dashboard.layout_file not found: %s" % lf)
    D["layout"] = json.loads(lf.read_text())
    # dashboard.messages / node_settings are authoring-only. The page reads them on layout nodes.
    attach_node_messages(D["layout"], D.pop("messages", None))
    attach_node_settings(D["layout"], D.pop("node_settings", None))
    tok = str(D.get("webhook_path_token", ""))
    ok_tok = bool(tok) and "REPLACE_" not in tok
    generated = ROOT / "deploy" / "dashboards" / ("%s.caddy" % client)
    if ok_tok:
        has_font = bool((cfg.get("branding") or {}).get("font_css_url"))
        text = caddy_snippet(client, tok, has_font)
        snippet.write_text(text)
        generated.parent.mkdir(parents=True, exist_ok=True)
        generated.write_text(text)
        print("wrote", snippet, "and", generated, "(magic-link session)")
        domain = custom_domain_of(D.get("custom_domain"))
        if domain:
            host_text = caddy_host_snippet(client, tok, domain, has_font)
            host_generated.parent.mkdir(parents=True, exist_ok=True)
            host_generated.write_text(host_text)
            host_client.write_text(host_text)
            print("wrote", host_client, "and", host_generated, "for", domain)
        else:
            if host_client.exists(): host_client.unlink()
            if host_generated.exists(): host_generated.unlink()
    else:
        for path in (snippet, generated, host_client, host_generated):
            if path.exists(): path.unlink()
        print("dashboard not served for %s: set dashboard.webhook_path_token" % client)
    return tok if ok_tok else "REPLACE_WITH_DASHBOARD_TOKEN"

def render(client):
    cdir = ROOT / "clients" / client
    cfg = strip_jsonc((cdir / "client.jsonc").read_text())
    assert cfg["client_id"] == client, "client_id in client.jsonc must equal folder name"
    dash_tok = dashboard_snippets(client, cfg, cdir)
    (cdir / "client.json").write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
    tok = {"CLIENT_ID": client, "TIMEZONE": cfg["timezone"], "CALENDAR_ID": cfg["booking"]["calendar_id"],
           "WEBHOOK_TOKEN": cfg["crm"]["webhook_path_token"], "DASH_TOKEN": dash_tok,
           "FOLLOWUP_CRON": cfg["schedules"]["followup_cron"], "TRANSCRIPT_CRON": cfg["schedules"]["transcript_cron"],
           "RECON_CRON": cfg["schedules"]["reconciliation_cron"],
           "EVENT_LOGGER_WORKFLOW_ID": cfg["n8n"]["event_logger_workflow_id"],
           "ERROR_WORKFLOW_ID": cfg["n8n"]["error_workflow_id"]}
    for k, v in cfg["n8n"]["credentials"].items():
        tok["CRED_%s_ID" % k.upper()] = v["id"]; tok["CRED_%s_NAME" % k.upper()] = v["name"]
    outdir = cdir / "workflows"; outdir.mkdir(exist_ok=True)
    for f in sorted(TPL.glob("*.json")):
        txt = f.read_text()
        for k, v in tok.items():
            txt = txt.replace("__%s__" % k, json.dumps(str(v))[1:-1])
        left = sorted(set(re.findall(r"__[A-Z][A-Z0-9_]+__", txt)))
        if left: raise SystemExit("%s: unresolved tokens %s" % (f.name, left))
        json.loads(txt)
        (outdir / f.name).write_text(txt)
    print("rendered", len(list(TPL.glob('*.json'))), "workflows for", client, "->", outdir)

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "templates"
    if cmd == "templates":
        TPL.mkdir(parents=True, exist_ok=True)
        for fn in (wf_logger, wf_error, wf_booking, wf_followup, wf_transcript, wf_recon, wf_guard, wf_dashboard): fn()
        print("templates written to", TPL)
    elif cmd == "render":
        render(sys.argv[2])
    else:
        raise SystemExit(__doc__)
