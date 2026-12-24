#!/usr/bin/env python3
"""Checks templates and rendered client workflows before import or commit.
- every workflow JSON parses, node names are unique, every connection points at a real node
- templates only use known __TOKENS__
- no secret-looking strings in any file that git would commit
- public (committed) files contain no real client names passed with --forbid
Usage: python3 tools/validate.py [--forbid name1,name2]
"""
import json, re, subprocess, sys, pathlib
ROOT = pathlib.Path(__file__).resolve().parents[1]
KNOWN = {"CLIENT_ID","TIMEZONE","CALENDAR_ID","WEBHOOK_TOKEN","DASH_TOKEN","FOLLOWUP_CRON","TRANSCRIPT_CRON","RECON_CRON",
         "EVENT_LOGGER_WORKFLOW_ID","ERROR_WORKFLOW_ID"} | {"CRED_%s_%s" % (c, k) for c in
         ["ATTIO","APOLLO","LLM","AGENT","SLACK","GMAIL","GCAL","GDRIVE","GDOCS","PG"] for k in ("ID","NAME")}
SECRET = re.compile(r"(sk-[A-Za-z0-9_-]{20,}|xox[abpr]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{30,}|"
                    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|Bearer [A-Za-z0-9._-]{24,}|AIza[0-9A-Za-z_-]{30,})")
errs = []
def check_wf(p):
    try: wf = json.loads(p.read_text())
    except Exception as e: errs.append("%s: invalid JSON %s" % (p, e)); return 0
    names = [n["name"] for n in wf["nodes"]]
    if len(names) != len(set(names)): errs.append("%s: duplicate node names" % p)
    for src, outs in wf["connections"].items():
        if src not in names: errs.append("%s: connection from unknown %s" % (p, src))
        for branch in outs["main"]:
            for c in branch:
                if c["node"] not in names: errs.append("%s: %s -> unknown %s" % (p, src, c["node"]))
    for n in wf["nodes"]:
        if not n["type"].startswith("n8n-nodes-base."): errs.append("%s: non-core node %s" % (p, n["type"]))
    return len(names)
forbid = []
if "--forbid" in sys.argv: forbid = [x.lower() for x in sys.argv[sys.argv.index("--forbid") + 1].split(",")]
for p in sorted((ROOT / "workflows").glob("*.json")) + sorted((ROOT / "workflows" / "templates").glob("*.json")):
    n = check_wf(p)
    bad = set(re.findall(r"__([A-Z][A-Z0-9_]+)__", p.read_text())) - KNOWN
    if bad: errs.append("%s: unknown tokens %s" % (p, bad))
    kind = "template" if p.parent.name == "templates" else "workflow"
    print("%s ok:" % kind if not errs else "checked:", p.name, n, "nodes")
for p in sorted((ROOT / "clients").glob("*/workflows/*.json")):
    check_wf(p)
    if "__" in re.sub(r"[a-z_]+__[a-z]", "", p.read_text()) and re.search(r"__[A-Z][A-Z0-9_]+__", p.read_text()):
        errs.append("%s: unresolved token" % p)
print("rendered clients:", sorted({p.parent.parent.name for p in (ROOT / "clients").glob("*/workflows/*.json")}))
# files git would commit
tmp = subprocess.run(["git", "ls-files", "--others", "--cached", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True)
if tmp.returncode: errs.append("not a git repo: run `git init` first"); files = []
else: files = [ROOT / f for f in tmp.stdout.split()]
for f in files:
    try: txt = f.read_text()
    except Exception: continue
    if SECRET.search(txt): errs.append("secret-looking string in %s" % f.relative_to(ROOT))
    for w in forbid:
        if w in txt.lower(): errs.append("client name '%s' in public file %s" % (w, f.relative_to(ROOT)))
print("files git would commit:", len(files))
for f in files: print("  ", f.relative_to(ROOT))

def check_example_messages():
    """Example client must ship valid per-node message templates (no real client copy)."""
    import importlib.util
    path = ROOT / "tools" / "dashboard_preview.py"
    spec = importlib.util.spec_from_file_location("dashboard_preview_validate", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    try:
        cfg = mod.load_cfg("example")
    except SystemExit as e:
        errs.append("example messages: %s" % e)
        return
    nodes = cfg["dashboard"]["layout"]["nodes"]
    by_id = {n["id"]: n for n in nodes}
    for need in ("ch_out", "contacted", "discovery", "proposal", "ai_voice"):
        msgs = (by_id.get(need) or {}).get("messages") or []
        if not msgs:
            errs.append("example layout node %s is missing message templates" % need)
    contacted = (by_id.get("contacted") or {}).get("messages") or []
    touches = [m.get("touchpoint") for m in contacted if m.get("touchpoint")]
    if sorted(touches) != [1, 2, 3, 4, 5, 6, 7]:
        errs.append("example contacted node must ship an ordered 7-touchpoint sequence")
    voice = by_id.get("ai_voice") or {}
    settings = voice.get("settings") or {}
    if settings.get("test_share_pct") != 20:
        errs.append("example ai_voice node must default test_share_pct to 20")
    if settings.get("live_dialing"):
        errs.append("example ai_voice live_dialing must stay false")
    site = by_id.get("sitevisit") or {}
    if site.get("messages"):
        errs.append("site visit is a human step and should not carry a message template")
    if "messages" in (cfg.get("dashboard") or {}):
        errs.append("dashboard.messages should be merged onto layout nodes, not left as a side map")
    if "node_settings" in (cfg.get("dashboard") or {}):
        errs.append("dashboard.node_settings should be merged onto layout nodes, not left as a side map")

check_example_messages()
if errs: print("\nFAIL\n" + "\n".join(errs)); sys.exit(1)
print("\nALL CHECKS PASSED")
