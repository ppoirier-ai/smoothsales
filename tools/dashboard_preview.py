#!/usr/bin/env python3
"""Builds a static preview of the KPI dashboard for one client, with SAMPLE data. No network, no CRM, no n8n.

  python3 tools/dashboard_preview.py <client_id> [--out dashboard-preview] [--serve [PORT]] [--payload file.json] [--now ISO]

Writes <out>/<client_id>/ containing the dashboard files, assets/ (the client's public/ folder) and data.json, so the
page works at http://127.0.0.1:<PORT>/<client_id>/ exactly like the production path. The sample deals are random but
follow the client's own stages and transitions (client.jsonc), and every payload is marked "sample": true so the page
shows a "Sample data" badge. Use --payload to preview a real API response saved from workflow 07 instead.
The generated folder is gitignored.
"""
import argparse, datetime as dt, functools, http.server, json, pathlib, random, shutil, sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import build_workflows as bw

ROOT = bw.ROOT
UTC = dt.timezone.utc
A = ["Northgate", "Bluewater", "Cedar Ridge", "Ironwood", "Lakeshore", "Summit", "Redstone", "Harbor", "Pinecrest", "Silverline",
     "Oakmont", "Granite", "Westfield", "Brighton", "Keystone", "Maple", "Stonebridge", "Fairview", "Highland", "Riverton",
     "Clearwater", "Brookside", "Eastgate", "Millbrook", "Foxhollow", "Ashford", "Kingsley", "Thornton", "Bayview", "Crestview",
     "Dunmore", "Elmhurst", "Glenwood", "Hartwell", "Inverness", "Juniper", "Kestrel", "Longview", "Marlow", "Norwood"]
B = ["Machining", "Fabrication", "Precision", "Industries", "Manufacturing", "Tool & Die", "Metalworks", "Plastics", "Components",
     "Engineering", "Aerospace", "Medical Devices", "Automation", "Stamping"]
NEXT = {0: "Send intro email", 1: "Follow-up touch", 2: "Hold discovery call", 3: "Confirm qualification", 4: "Schedule site visit",
        5: "Review terms", 6: "Chase signature", 7: "Review pilot progress"}


def iso(d):
    return d.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def load_cfg(client):
    cfg = bw.strip_jsonc((ROOT / "clients" / client / "client.jsonc").read_text())
    D = cfg["dashboard"]
    D["layout"] = json.loads((ROOT / "clients" / client / D["layout_file"]).read_text())
    bw.attach_node_messages(D["layout"], D.pop("messages", None))
    bw.attach_node_settings(D["layout"], D.pop("node_settings", None))
    return cfg


def attribute_values(layout):
    out = {}
    for n in layout["nodes"]:
        m = n.get("metric") or {}
        if m.get("type") == "attribute":
            out.setdefault(m["field"], []).extend(v for v in m["values"] if v not in out.get(m["field"], []))
    return out


def sample(cfg, now, seed=7, n=160):
    rnd = random.Random(seed)
    stages = [s["title"] for s in cfg["stages"]]
    out_edges = {}
    for t in cfg["transitions"]:
        out_edges.setdefault(t["from"], []).append((t["to"], t.get("type", "happy"), t.get("kpi")))
    kpi = {(t["from"], t["to"]): t.get("kpi") for t in cfg["transitions"]}
    attrs = attribute_values(cfg["dashboard"]["layout"])
    won = set(cfg["dashboard"]["headline"].get("won_stages", []))
    pipeline = cfg["dashboard"]["headline"].get("pipeline_stages", [])
    names = set()
    def name():
        while True:
            s = rnd.choice(A) + " " + rnd.choice(B)
            if s not in names:
                names.add(s); return s
    owners = ["Alex", "Sam"]
    deals, changes = [], []
    for i in range(n):
        # random walk along the configured transitions; most deals stop early, like a real funnel
        path = [stages[0]]
        while True:
            cur = path[-1]
            nxt = out_edges.get(cur, [])
            stay = 0.5 if len(path) == 1 else (0.8 if cur in won else 0.45)
            if not nxt or rnd.random() < stay or len(path) > 9:
                break
            happy = [e for e in nxt if e[1] in ("happy", "recovery")]
            pick = rnd.choice(happy) if happy and rnd.random() < 0.72 else rnd.choice(nxt)
            if pick[0] in path[-3:]:
                break
            path.append(pick[0])
        if i < 3 and len(path) < 2:
            path = [stages[0], stages[1]] if len(stages) > 1 else path
        days_here = rnd.uniform(1, 40) if len(path) == 1 else rnd.uniform(1, 70)
        entered = now - dt.timedelta(days=days_here)
        times = [entered]
        for _ in range(len(path) - 1):
            times.append(times[-1] - dt.timedelta(days=rnd.uniform(3, 28)))
        times.reverse()
        created = times[0] - dt.timedelta(days=rnd.uniform(0, 5))
        did = "sample-%03d" % (i + 1)
        for k in range(1, len(path)):
            changes.append({"deal_id": did, "from_stage": path[k - 1], "to_stage": path[k], "occurred_at": iso(times[k]),
                            "kpi": kpi.get((path[k - 1], path[k])), "event_type": "stage_changed"})
        cur = path[-1]; idx = stages.index(cur)
        value = None
        if cur in won or cur in cfg["dashboard"]["headline"].get("lost_stages", []) and False:
            value = rnd.choice([180000, 240000, 320000])
        elif cur in pipeline and pipeline.index(cur) >= 3:
            value = rnd.choice([40000, 40000, 60000, 80000])
        d = {"id": did, "name": name(), "stage": cur, "stage_entered_at": iso(entered), "created_at": iso(created),
             "owner": rnd.choice(owners), "value": value, "next_step": NEXT.get(idx) if cur not in won else "Quarterly review",
             "next_step_date": (now + dt.timedelta(days=rnd.randint(-3, 14))).date().isoformat(),
             "crm_url": "https://crm.example.invalid/deals/" + did}
        for key in cfg["dashboard"].get("deal_fields", {}):
            vals = attrs.get(key, [])
            if key == "source_channel" and vals:
                d[key] = rnd.choices(vals, [5, 3, 6, 3, 2][:len(vals)] + [2] * max(0, len(vals) - 5))[0]
            elif key == "referral_status" and vals:
                d[key] = rnd.choice(vals) if cur in won and rnd.random() < 0.5 else "Not asked"
            elif key == "deal_type":
                d[key] = "New logo"
            else:
                d[key] = None
        deals.append(d)
    # a couple of expansion deals so attribute nodes using deal_type have something to count
    for v in attrs.get("deal_type", []):
        for j in range(2):
            created = now - dt.timedelta(days=rnd.uniform(10, 80))
            deals.append({"id": "sample-x%d" % (len(deals) + 1), "name": name() + " (expansion)", "stage": rnd.choice(sorted(won) or [stages[0]]),
                          "stage_entered_at": iso(created), "created_at": iso(created), "owner": rnd.choice(owners), "value": 120000,
                          "next_step": "Scope next phase", "next_step_date": (now + dt.timedelta(days=7)).date().isoformat(),
                          "crm_url": "https://crm.example.invalid/deals/x", "source_channel": None, "deal_type": v, "referral_status": "Not asked"})
    changes.sort(key=lambda c: c["occurred_at"])
    return deals, changes


def payload(cfg, now):
    D = cfg["dashboard"]
    sf = ROOT / "clients" / cfg["client_id"] / D.get("sample_file", "dashboard-sample.json")
    if sf.exists():   # curated sample (hand-shaped funnel); otherwise generate one from the configured transitions
        s = json.loads(sf.read_text()); deals, changes = s["deals"], s["stage_changes"]
    else:
        deals, changes = sample(cfg, now)
    out = {
        "schema_version": 1, "generated_at": iso(now), "sample": True, "source": "sample",
        "client": {"id": cfg["client_id"], "display_name": cfg["display_name"], "timezone": cfg["timezone"]},
        "branding": cfg["branding"],
        "dashboard": {k: D.get(k) for k in ("currency", "crm_link_label", "periods", "default_period", "headline", "layout")},
        "stages_config": [{"title": s["title"], "stuck_after_days": s.get("stuck_after_days")} for s in cfg["stages"]],
        "deals": deals, "stage_changes": changes, "unmapped_stages": [],
        "ops": preview_ops(deals),
    }
    _stall_funnel(out)
    return out


PREVIEW_PEOPLE = [
    {"id": "preview-alex", "email": "alex@example.com", "name": "Alex", "role": "owner"},
    {"id": "preview-sam", "email": "sam@example.com", "name": "Sam", "role": "member"},
    {"id": "preview-riley", "email": "riley@example.com", "name": "Riley", "role": "admin"},
]
CONTACT_TITLES = ["Operations lead", "Plant manager", "VP Operations", "Procurement lead"]
STAKE_ROLES = ["champion", "decision-maker", "gatekeeper", "detractor"]
FIRST = ["Jordan", "Casey", "Riley", "Morgan", "Avery", "Quinn"]
LAST = ["Lee", "Patel", "Nguyen", "Brooks", "Khan", "Ortiz"]


def _stall_funnel(data):
    """Add extra Qualification exits so Site visit conversion reads as a bottleneck."""
    changes = list(data.get("stage_changes") or [])
    extras = []
    n = 0
    for deal in data.get("deals") or []:
        if deal.get("stage") != "Qualification":
            continue
        n += 1
        extras.append({
            "deal_id": deal["id"],
            "from_stage": "Qualification",
            "to_stage": "Nurture" if n % 2 else "Disqualified",
            "occurred_at": deal.get("stage_entered_at") or data.get("generated_at"),
            "kpi": "Timing / not ready" if n % 2 else "Not ICP",
            "event_type": "stage_changed",
        })
    # Keep the deals in Qualification for the snapshot, but record extra exits in-period
    # so conversion = moved / exits drops. Also add synthetic exits from dummy ids.
    for i in range(60):
        extras.append({
            "deal_id": "stall-%02d" % (i + 1),
            "from_stage": "Qualification",
            "to_stage": "Nurture",
            "occurred_at": data.get("generated_at"),
            "kpi": "Timing / not ready",
            "event_type": "stage_changed",
        })
    data["stage_changes"] = changes + extras


def preview_ops(deals):
    ownership = []
    for i, deal in enumerate(deals):
        if i % 5 == 0:
            owner = None
        elif i % 2 == 0:
            owner = PREVIEW_PEOPLE[0]
        else:
            owner = PREVIEW_PEOPLE[1]
        ownership.append({
            "deal_id": deal["id"],
            "owner_user_id": owner["id"] if owner else None,
            "owner_email": owner["email"] if owner else None,
        })
        _enrich_deal(deal, i, owner)
    return {
        "preview": True,
        "can_edit": True,
        "viewer": PREVIEW_PEOPLE[0],
        "people": PREVIEW_PEOPLE,
        "templates": [],
        "node_settings": [],
        "ownership": ownership,
    }


def _enrich_deal(deal, index, owner):
    first = FIRST[index % len(FIRST)]
    last = LAST[index % len(LAST)]
    slug = (deal.get("name") or "acme").split()[0].lower()
    deal["owner"] = owner["name"] if owner else ""
    deal["contact_name"] = first + " " + last
    deal["contact_email"] = ("%s.%s@%s.example" % (first.lower(), last.lower(), slug))
    deal["contact_phone"] = "+1-555-01%02d" % (index % 100)
    deal["contact_title"] = CONTACT_TITLES[index % len(CONTACT_TITLES)]
    deal["recommended_entry"] = "Ask %s about quoting handoffs, then offer a 20-minute discovery call." % first
    roles = [STAKE_ROLES[index % len(STAKE_ROLES)]]
    if index % 3 == 0 and "champion" not in roles:
        roles.append("champion")
    deal["stakeholder_roles"] = roles
    alt_first = FIRST[(index + 2) % len(FIRST)]
    deal["alt_contacts"] = [{
        "name": alt_first + " " + LAST[(index + 1) % len(LAST)],
        "title": CONTACT_TITLES[(index + 1) % len(CONTACT_TITLES)],
        "email": ("%s@%s.example" % (alt_first.lower(), slug)),
        "phone": "+1-555-02%02d" % (index % 100),
        "role": STAKE_ROLES[(index + 1) % len(STAKE_ROLES)],
    }]
    # Make Discovery / Qualification look stalled so the funnel strip can flag a bottleneck.
    if deal.get("stage") in {"Discovery call", "Qualification"} and index % 2 == 0:
        deal["stage_entered_at"] = "2026-04-01T12:00:00Z"


def build(client, out, payload_file=None, now=None):
    cfg = load_cfg(client)
    now = now or dt.datetime.now(UTC)
    site = pathlib.Path(out) / client
    if site.exists():
        shutil.rmtree(site)
    site.mkdir(parents=True)
    for f in ("index.html", "app.js", "messages.js", "ops.js", "styles.css"):
        shutil.copy(ROOT / "dashboard" / f, site / f)
    pub = ROOT / "clients" / client / "public"
    if pub.is_dir():
        shutil.copytree(pub, site / "assets")
    data = json.loads(pathlib.Path(payload_file).read_text()) if payload_file else payload(cfg, now)
    if payload_file and "ops" not in data:
        data["ops"] = preview_ops(data.get("deals") or [])
    (site / "data.json").write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    return site


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("client"); ap.add_argument("--out", default=str(ROOT / "dashboard-preview"))
    ap.add_argument("--serve", nargs="?", const=8800, type=int); ap.add_argument("--payload"); ap.add_argument("--now")
    a = ap.parse_args()
    now = dt.datetime.fromisoformat(a.now.replace("Z", "+00:00")) if a.now else None
    site = build(a.client, a.out, a.payload, now)
    print("wrote", site)
    if a.serve:
        class H(http.server.SimpleHTTPRequestHandler):
            extensions_map = dict(http.server.SimpleHTTPRequestHandler.extensions_map, **{".js": "text/javascript", ".json": "application/json"})
            def end_headers(self):
                self.send_header("Cache-Control", "no-store"); super().end_headers()
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", a.serve), functools.partial(H, directory=a.out))
        print("open http://127.0.0.1:%d/%s/  (Ctrl+C to stop)" % (a.serve, a.client))
        try: srv.serve_forever()
        except KeyboardInterrupt: pass


if __name__ == "__main__":
    main()
