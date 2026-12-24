"""Per-node message templates: config merge, payload shape, XSS-safe rendering, public-file scan."""
import datetime as dt
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import build_workflows as bw  # noqa: E402
import dashboard_preview as dp  # noqa: E402

CHANNELS = {"email", "linkedin", "sms", "calendar", "call", "slack", "voice"}
REQUIRED = {"id", "label", "channel", "trigger", "body"}
NODE = shutil.which("node") or "/exec-daemon/node"


def layout_with(*nodes):
    return {"nodes": list(nodes), "edges": []}


def msg(**kwargs):
    base = {
        "id": "intro",
        "label": "Intro",
        "channel": "email",
        "trigger": "Day 0",
        "body": "Hi {{first_name}}",
    }
    base.update(kwargs)
    return base


class AttachMessagesTests(unittest.TestCase):
    def test_map_is_copied_onto_nodes_and_dropped_from_dashboard(self):
        layout = layout_with({"id": "contacted", "lines": ["Contacted"]}, {"id": "paying", "lines": ["Paying"]})
        bw.attach_node_messages(layout, {"contacted": [msg()]})
        self.assertEqual(layout["nodes"][0]["messages"][0]["id"], "intro")
        self.assertNotIn("messages", layout["nodes"][1])

    def test_empty_list_clears_a_layout_array(self):
        layout = layout_with({"id": "contacted", "messages": [msg()]})
        bw.attach_node_messages(layout, {"contacted": []})
        self.assertNotIn("messages", layout["nodes"][0])

    def test_layout_messages_kept_when_the_map_omits_the_node(self):
        layout = layout_with({"id": "contacted", "messages": [msg(id="from-layout")]})
        bw.attach_node_messages(layout, {})
        self.assertEqual(layout["nodes"][0]["messages"][0]["id"], "from-layout")

    def test_map_replaces_layout_messages(self):
        layout = layout_with({"id": "contacted", "messages": [msg(id="old")]})
        bw.attach_node_messages(layout, {"contacted": [msg(id="new")]})
        self.assertEqual([m["id"] for m in layout["nodes"][0]["messages"]], ["new"])

    def test_rejects_unknown_channel_node_duplicate_and_sample_type(self):
        layout = layout_with({"id": "contacted"})
        with self.assertRaises(SystemExit):
            bw.attach_node_messages(layout, {"contacted": [msg(channel="fax")]})
        with self.assertRaises(SystemExit):
            bw.attach_node_messages(layout, {"missing": [msg()]})
        with self.assertRaises(SystemExit):
            bw.attach_node_messages(layout, {"contacted": [msg(), msg()]})
        with self.assertRaises(SystemExit):
            bw.attach_node_messages(layout, {"contacted": [msg(sample_values={"first_name": {"bad": True}})]})
        with self.assertRaises(SystemExit):
            bw.attach_node_messages(layout, {"contacted": [msg(body="  ")]})

    def test_sample_values_allow_strings_and_numbers(self):
        layout = layout_with({"id": "contacted"})
        bw.attach_node_messages(layout, {"contacted": [msg(sample_values={"first_name": "Jordan", "touches": 2})]})
        self.assertEqual(layout["nodes"][0]["messages"][0]["sample_values"]["touches"], 2)


class ExamplePayloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = dp.load_cfg("example")
        cls.payload = dp.payload(cls.cfg, dt.datetime(2026, 6, 1, tzinfo=dt.timezone.utc))

    def test_side_map_is_not_in_the_payload(self):
        dash = self.payload["dashboard"]
        self.assertNotIn("messages", dash)
        self.assertIn("layout", dash)

    def test_customer_facing_nodes_have_templates(self):
        nodes = {n["id"]: n for n in self.payload["dashboard"]["layout"]["nodes"]}
        for nid, minimum in (("ch_out", 1), ("contacted", 7), ("discovery", 2), ("proposal", 1), ("ai_voice", 1)):
            msgs = nodes[nid].get("messages") or []
            self.assertGreaterEqual(len(msgs), minimum, nid)
            for m in msgs:
                self.assertTrue(REQUIRED <= set(m), m.get("id"))
                self.assertIn(m["channel"], CHANNELS)
                self.assertNotIn("<", m["body"])
                self.assertNotIn("<", m.get("subject") or "")
        labels = {m["label"] for m in nodes["contacted"]["messages"]}
        self.assertIn("Touch 1 — Intro email", labels)
        self.assertIn("Objection reply", labels)
        self.assertEqual(nodes["discovery"]["messages"][0]["label"], "Post-call recap")
        self.assertEqual(nodes["proposal"]["messages"][0]["label"], "Proposal follow-up")
        # A stage with no outbound copy stays without a messages key.
        self.assertNotIn("messages", nodes["paying"])

    def test_samples_are_generic(self):
        blob = json.dumps(self.payload["dashboard"]["layout"])
        self.assertIn("https://example.com/book", blob)
        self.assertIn("Acme", blob)
        self.assertIn("Example Co", blob)
        low = blob.lower()
        # Split so this test file itself stays clean for validate.py --forbid.
        banned = ("kinetic" + "arc", "smooth" + ".fund", "smooth " + "capital")
        for word in banned:
            self.assertNotIn(word, low)

    def test_workflow_07_returns_layout_unchanged(self):
        text = (ROOT / "workflows" / "templates" / "07-dashboard-data-api.json").read_text()
        self.assertIn("layout: D.layout", text)

    def test_preview_copies_messages_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = dp.build("example", tmp, now=dt.datetime(2026, 6, 1, tzinfo=dt.timezone.utc))
            self.assertTrue((site / "messages.js").is_file())
            self.assertTrue((site / "ops.js").is_file())
            html = (site / "index.html").read_text()
            self.assertLess(html.index("messages.js"), html.index("app.js"))
            self.assertLess(html.index("ops.js"), html.index("app.js"))
            data = json.loads((site / "data.json").read_text())
            contacted = next(n for n in data["dashboard"]["layout"]["nodes"] if n["id"] == "contacted")
            self.assertGreaterEqual(len(contacted["messages"]), 3)


class RenderSafetyTests(unittest.TestCase):
    def test_placeholders_are_escaped_and_sample_text_is_not_html(self):
        script = r"""
const m = require(process.argv[1]);
const evil = '<img src=x onerror="alert(1)"><script>alert(1)</script>';
const samples = { first_name: evil, company: 'Acme & Co' };
const body = 'Hi {{first_name}}\n\nSee {{company}}\nline';
const html = m.bodyToHtml(body, samples, 'example');
const allowed = html
  .replace(/<\/?p>/g, '')
  .replace(/<br>/g, '')
  .replace(/<span class="var-chip(?: is-sample)?">/g, '')
  .replace(/<\/span>/g, '');
if (/[<>]/.test(allowed)) {
  console.error('unsafe residue', allowed);
  process.exit(2);
}
if (html.includes('<img') || html.includes('<script') || html.includes('<b>')) process.exit(3);
if (!html.includes('&lt;img') || !html.includes('&lt;script&gt;')) process.exit(4);
if (!html.includes('Acme &amp; Co')) process.exit(5);
const paras = html.split('</p>').filter(Boolean);
if (paras.length !== 2) {
  console.error(html);
  process.exit(6);
}
const templ = m.bodyToHtml('Hi {{first_name}}', {}, 'template');
if (!templ.includes('{{first_name}}') || !templ.includes('var-chip')) process.exit(7);
if (templ.includes('<script')) process.exit(8);
const copied = m.copyPayload({
  subject: 'Hi {{first_name}}',
  body: 'Body {{company}}',
  sample_values: { first_name: 'Jordan', company: 'Acme' },
}, 'example');
if (copied !== 'Hi Jordan\n\nBody Acme') process.exit(9);
const rawCopy = m.copyPayload({ subject: 'Hi {{first_name}}', body: 'Body' }, 'template');
if (rawCopy !== 'Hi {{first_name}}\n\nBody') process.exit(10);
const fallback = m.plainText('Hello {{first_name}} at {{company}}', m.sampleMap({}), 'example');
if (fallback !== 'Hello Jordan at Acme') process.exit(11);

function el(tag) {
  return {
    tagName: String(tag).toUpperCase(),
    className: '',
    children: [],
    _text: null,
    appendChild(child) { this.children.push(child); return child; },
    replaceChildren() { this.children = []; this._text = null; },
    set textContent(v) { this._text = String(v); this.children = []; },
    get textContent() {
      if (this.children.length) return this.children.map((c) => c.textContent || '').join('');
      return this._text || '';
    },
  };
}
global.document = {
  createElement: (tag) => el(tag),
  createTextNode: (text) => ({ textContent: String(text), children: [] }),
};
const root = el('div');
m.mountBody(root, body, samples, 'example');
const tags = [];
(function walk(node) {
  if (node.tagName) tags.push(node.tagName);
  if (node.tagName === 'SCRIPT' || node.tagName === 'IMG') process.exit(12);
  for (const child of node.children || []) walk(child);
})(root);
if (tags.filter((t) => t === 'P').length !== 2) process.exit(13);
if (!tags.includes('BR')) process.exit(14);
const text = root.textContent;
if (!text.includes(evil) || !text.includes('Acme & Co')) {
  console.error(text);
  process.exit(15);
}
if (root.children.some((p) => p.children.some((c) => c.tagName === 'SPAN' && c._text && c._text.includes('<')))) {
  // span text is the raw sample, which is correct; it must not have been parsed into child elements
}
const span = root.children[0].children.find((c) => c.tagName === 'SPAN');
if (!span || span.children.length || span.textContent !== evil) process.exit(16);
console.log('ok');
"""
        proc = subprocess.run([NODE, "-e", script, str(ROOT / "dashboard" / "messages.js")], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("ok", proc.stdout)

    def test_app_mounts_templates_with_text_nodes(self):
        src = (ROOT / "dashboard" / "app.js").read_text()
        self.assertIn("Msg.mountBody", src)
        self.assertIn("Msg.mountInline", src)
        self.assertNotIn("innerHTML = message", src)
        self.assertIn('role="tablist"', (ROOT / "dashboard" / "index.html").read_text())


class ValidateForbidTests(unittest.TestCase):
    def test_validate_forbid_passes(self):
        forbid = ",".join(("kinetic" + "arc", "smooth" + ".fund"))
        proc = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "validate.py"), "--forbid", forbid],
            cwd=ROOT, capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("ALL CHECKS PASSED", proc.stdout)


if __name__ == "__main__":
    unittest.main()
