"""Outreach ops: template overrides, org isolation, atomic claims, AI voice cap, preview."""
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from auth.app import App, Request  # noqa: E402
from auth.ops import DEFAULT_TEST_SHARE, parse_node_settings, OpsError  # noqa: E402
from auth.store import MemoryStore  # noqa: E402
import dashboard_preview as dp  # noqa: E402


class Clock:
    def __init__(self):
        self._now = dt.datetime(2026, 6, 1, tzinfo=dt.timezone.utc)
        self._mono = 1000.0

    def now(self):
        return self._now

    def mono(self):
        return self._mono


class RecordingMailer:
    def __init__(self):
        self.sent = []

    def send(self, *, to, subject, html, text):
        self.sent.append({"to": to, "subject": subject, "html": html, "text": text})


def make_app(store, mailer, clock):
    return App(store, mailer, clock=clock, public_base_url="https://n8n.example.com")


def handle(app, method, path, query=None, headers=None, body=b""):
    return app.handle(Request(method, path, query or {}, headers or {}, body, "203.0.113.10"))


def json_body(resp):
    return json.loads(resp.body.decode())


def login(app, store, mailer, email, slug):
    body = ("email=%s&next=/%s/" % (email, slug)).encode()
    resp = handle(app, "POST", "/auth/login", headers={
        "content-type": "application/x-www-form-urlencoded",
        "accept": "application/json",
    }, body=body)
    if resp.status != 200:
        raise AssertionError(resp.body)
    token = mailer.sent[-1]["text"].split("token=")[1].split()[0]
    mailer.sent.clear()
    verified = handle(app, "GET", "/auth/verify", {"token": token})
    cookie = None
    for key, value in verified.headers:
        if key.lower() == "set-cookie":
            cookie = value.split(";", 1)[0]
    return cookie


class OpsApiTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.store = MemoryStore(self.clock.now)
        self.mailer = RecordingMailer()
        self.app = make_app(self.store, self.mailer, self.clock)
        self.alpha, self.owner, _ = self.store.ensure_owner("alpha", "Alpha", "owner@alpha.example")
        self.beta, _, _ = self.store.ensure_owner("beta", "Beta", "owner@beta.example")
        self.member = self.store.upsert_member(self.alpha.id, "rep@alpha.example", "member")
        self.admin = self.store.upsert_member(self.alpha.id, "admin@alpha.example", "admin")
        self.owner_cookie = login(self.app, self.store, self.mailer, "owner@alpha.example", "alpha")
        self.member_cookie = login(self.app, self.store, self.mailer, "rep@alpha.example", "alpha")
        self.beta_cookie = login(self.app, self.store, self.mailer, "owner@beta.example", "beta")

    def test_unauthenticated_ops_is_rejected(self):
        resp = handle(self.app, "GET", "/auth/ops")
        self.assertEqual(resp.status, 401)

    def test_member_cannot_edit_templates(self):
        resp = handle(self.app, "PUT", "/auth/ops/templates", headers={
            "cookie": self.member_cookie, "content-type": "application/json",
        }, body=json.dumps({
            "node_id": "contacted", "template_id": "touch-1-intro", "label": "Touch 1",
            "channel": "email", "trigger": "Day 0", "body": "Hi {{first_name}}", "active": True,
        }).encode())
        self.assertEqual(resp.status, 403)

    def test_owner_can_save_select_and_reset_a_template(self):
        payload = {
            "node_id": "contacted", "template_id": "touch-1-intro", "label": "Touch 1 — Intro email",
            "channel": "email", "trigger": "Day 0", "touchpoint": 1, "day_offset": 0,
            "subject": "Hello {{company}}", "body": "Hi {{first_name}} from Acme",
            "notes": "Keep it short.", "active": False,
        }
        saved = handle(self.app, "PUT", "/auth/ops/templates", headers={
            "cookie": self.owner_cookie, "content-type": "application/json",
        }, body=json.dumps(payload).encode())
        self.assertEqual(saved.status, 200, saved.body)
        state = json_body(handle(self.app, "GET", "/auth/ops", headers={"cookie": self.owner_cookie}))
        self.assertEqual(len(state["templates"]), 1)
        self.assertFalse(state["templates"][0]["active"])
        self.assertEqual(state["templates"][0]["body"], "Hi {{first_name}} from Acme")
        reset = handle(self.app, "POST", "/auth/ops/templates/reset", headers={
            "cookie": self.owner_cookie, "content-type": "application/json",
        }, body=json.dumps({"node_id": "contacted", "template_id": "touch-1-intro"}).encode())
        self.assertEqual(reset.status, 200)
        state = json_body(handle(self.app, "GET", "/auth/ops", headers={"cookie": self.owner_cookie}))
        self.assertEqual(state["templates"], [])

    def test_template_overrides_are_org_isolated(self):
        handle(self.app, "PUT", "/auth/ops/templates", headers={
            "cookie": self.owner_cookie, "content-type": "application/json",
        }, body=json.dumps({
            "node_id": "contacted", "template_id": "touch-1-intro", "label": "Alpha copy",
            "channel": "email", "trigger": "Day 0", "body": "Alpha only", "active": True,
        }).encode())
        beta = json_body(handle(self.app, "GET", "/auth/ops", headers={"cookie": self.beta_cookie}))
        self.assertEqual(beta["templates"], [])
        alpha = json_body(handle(self.app, "GET", "/auth/ops", headers={"cookie": self.owner_cookie}))
        self.assertEqual(alpha["templates"][0]["body"], "Alpha only")

    def test_ai_voice_cap_and_live_dialing_rejected(self):
        bad = handle(self.app, "PUT", "/auth/ops/nodes", headers={
            "cookie": self.owner_cookie, "content-type": "application/json",
        }, body=json.dumps({
            "node_id": "ai_voice", "handling": "manual", "test_share_pct": 140, "live_dialing": False,
        }).encode())
        self.assertEqual(bad.status, 400)
        live = handle(self.app, "PUT", "/auth/ops/nodes", headers={
            "cookie": self.owner_cookie, "content-type": "application/json",
        }, body=json.dumps({
            "node_id": "ai_voice", "handling": "manual", "test_share_pct": 20, "live_dialing": True,
        }).encode())
        self.assertEqual(live.status, 400)
        self.assertIn("disabled", json_body(live)["message"].lower())
        ok = handle(self.app, "PUT", "/auth/ops/nodes", headers={
            "cookie": self.owner_cookie, "content-type": "application/json",
        }, body=json.dumps({
            "node_id": "ai_voice", "handling": "automated", "test_share_pct": 20, "live_dialing": False,
        }).encode())
        self.assertEqual(ok.status, 200, ok.body)
        self.assertEqual(json_body(ok)["settings"]["test_share_pct"], 20)
        self.assertFalse(json_body(ok)["settings"]["live_dialing"])

    def test_default_share_helper(self):
        self.assertEqual(DEFAULT_TEST_SHARE, 20)
        parsed = parse_node_settings({"node_id": "ai_voice", "handling": "manual", "test_share_pct": 20})
        self.assertEqual(parsed["test_share_pct"], 20)
        with self.assertRaises(OpsError):
            parse_node_settings({"node_id": "ai_voice", "test_share_pct": 20, "live_dialing": True})

    def test_claim_is_atomic_across_two_reps(self):
        first = handle(self.app, "POST", "/auth/ops/leads/claim", headers={
            "cookie": self.member_cookie, "content-type": "application/json",
        }, body=json.dumps({"deal_id": "deal-1"}).encode())
        self.assertEqual(first.status, 200, first.body)
        self.assertTrue(json_body(first)["claimed"])
        second = handle(self.app, "POST", "/auth/ops/leads/claim", headers={
            "cookie": self.owner_cookie, "content-type": "application/json",
        }, body=json.dumps({"deal_id": "deal-1"}).encode())
        self.assertEqual(second.status, 409)
        state = json_body(handle(self.app, "GET", "/auth/ops", headers={"cookie": self.member_cookie}))
        owned = [row for row in state["ownership"] if row["deal_id"] == "deal-1"][0]
        self.assertEqual(owned["owner_user_id"], self.member.id)

    def test_claim_does_not_cross_orgs(self):
        handle(self.app, "POST", "/auth/ops/leads/claim", headers={
            "cookie": self.owner_cookie, "content-type": "application/json",
        }, body=json.dumps({"deal_id": "deal-9"}).encode())
        beta = json_body(handle(self.app, "GET", "/auth/ops", headers={"cookie": self.beta_cookie}))
        self.assertEqual(beta["ownership"], [])
        claimed = handle(self.app, "POST", "/auth/ops/leads/claim", headers={
            "cookie": self.beta_cookie, "content-type": "application/json",
        }, body=json.dumps({"deal_id": "deal-9"}).encode())
        self.assertEqual(claimed.status, 200)
        self.assertTrue(json_body(claimed)["claimed"])

    def test_member_cannot_reassign_someone_elses_lead(self):
        handle(self.app, "POST", "/auth/ops/leads/claim", headers={
            "cookie": self.owner_cookie, "content-type": "application/json",
        }, body=json.dumps({"deal_id": "deal-2"}).encode())
        resp = handle(self.app, "POST", "/auth/ops/leads/assign", headers={
            "cookie": self.member_cookie, "content-type": "application/json",
        }, body=json.dumps({"deal_id": "deal-2", "owner_user_id": self.member.id}).encode())
        self.assertEqual(resp.status, 403)


class PreviewOpsTests(unittest.TestCase):
    def test_preview_payload_has_voice_sequence_and_ops(self):
        cfg = dp.load_cfg("example")
        payload = dp.payload(cfg, dt.datetime(2026, 6, 1, tzinfo=dt.timezone.utc))
        nodes = {n["id"]: n for n in payload["dashboard"]["layout"]["nodes"]}
        self.assertIn("ai_voice", nodes)
        self.assertEqual(nodes["ai_voice"]["settings"]["test_share_pct"], 20)
        self.assertFalse(nodes["ai_voice"]["settings"]["live_dialing"])
        touches = sorted(m["touchpoint"] for m in nodes["contacted"]["messages"] if m.get("touchpoint"))
        self.assertEqual(touches, [1, 2, 3, 4, 5, 6, 7])
        self.assertNotIn("messages", nodes["sitevisit"])
        self.assertEqual(nodes["sitevisit"]["settings"]["kind"], "human")
        self.assertTrue(payload["ops"]["preview"])
        self.assertTrue(any(d.get("contact_email") for d in payload["deals"]))
        self.assertTrue(any(not row["owner_user_id"] for row in payload["ops"]["ownership"]))
        html_blob = json.dumps(payload)
        self.assertNotIn("<script>", html_blob)

    def test_preview_build_copies_ops_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = dp.build("example", tmp, now=dt.datetime(2026, 6, 1, tzinfo=dt.timezone.utc))
            self.assertTrue((site / "ops.js").is_file())
            data = json.loads((site / "data.json").read_text())
            self.assertIn("ops", data)
            html = (site / "index.html").read_text()
            self.assertIn("My Tasks", html)
            self.assertIn("nav-tasks", html)


if __name__ == "__main__":
    unittest.main()
