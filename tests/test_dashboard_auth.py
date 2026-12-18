"""Magic-link auth: tenant isolation, custom domains, expiry, invites, mailers."""
import importlib.util
import io
import json
import re
import sys
import threading
import unittest
import urllib.parse
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from auth.app import App, Request  # noqa: E402
from auth.ids import hash_token, normalize_hostname, public_host  # noqa: E402
from auth.mailer import ConsoleMailer, MailerError, SmtpMailer, mailer_from_env  # noqa: E402
from auth.seed import seed_owner  # noqa: E402
from auth.server import app_from_env, make_server  # noqa: E402
from auth.store import MemoryStore  # noqa: E402


def load_builder():
    path = ROOT / "tools" / "build_workflows.py"
    spec = importlib.util.spec_from_file_location("build_workflows", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Clock:
    def __init__(self):
        self._now = datetime(2026, 6, 1, tzinfo=timezone.utc)
        self._mono = 1000.0

    def now(self):
        return self._now

    def mono(self):
        return self._mono

    def advance(self, seconds):
        self._now += timedelta(seconds=seconds)
        self._mono += seconds


class RecordingMailer:
    def __init__(self):
        self.sent = []

    def send(self, *, to, subject, html, text):
        self.sent.append({"to": to, "subject": subject, "html": html, "text": text})


class BoomMailer:
    def send(self, *, to, subject, html, text):
        raise RuntimeError("mailbox down")


def make_app(store, mailer, **kwargs):
    clock = kwargs.pop("clock")
    return App(
        store,
        mailer,
        clock=clock,
        public_base_url=kwargs.pop("public_base_url", "https://n8n.example.com"),
        **kwargs,
    )


def handle(app, method, path, query=None, headers=None, body=b"", ip="203.0.113.10"):
    return app.handle(Request(method, path, query or {}, headers or {}, body, ip))


def form_login(app, email, next_path, headers=None, ip="203.0.113.10"):
    extra = {
        "content-type": "application/x-www-form-urlencoded",
        "accept": "application/json",
    }
    if headers:
        extra.update({k.lower(): v for k, v in headers.items()})
    body = urllib.parse.urlencode({"email": email, "next": next_path}).encode()
    return handle(app, "POST", "/auth/login", headers=extra, body=body, ip=ip)


def token_from(mail):
    match = re.search(r"/auth/verify\?token=([A-Za-z0-9_\-]+)", mail["text"])
    if not match:
        raise AssertionError("magic link missing")
    return match.group(1)


def set_cookie(resp):
    for key, value in resp.headers:
        if key.lower() == "set-cookie":
            return value
    return None


def cookie_pair(resp):
    raw = set_cookie(resp)
    if not raw:
        return None
    return raw.split(";", 1)[0]


def json_body(resp):
    return json.loads(resp.body.decode())


class AuthTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.store = MemoryStore(self.clock.now)
        self.mailer = RecordingMailer()
        self.app = make_app(self.store, self.mailer, clock=self.clock)
        self.alpha, _, _ = self.store.ensure_owner(
            "alpha", "Alpha", "owner@alpha.example", custom_domain="sales.alpha.example",
        )
        self.beta, _, _ = self.store.ensure_owner(
            "beta", "Beta", "owner@beta.example", custom_domain="sales.beta.example",
        )
        self.store.upsert_member(self.alpha.id, "person@gmail.com", "member")
        self.store.upsert_member(self.beta.id, "person@gmail.com", "member")

    def _session_for(self, slug, host=None):
        nxt = "/%s/" % slug
        headers = {}
        if host:
            headers["X-Forwarded-Host"] = host
            headers["X-Forwarded-Proto"] = "https"
            nxt = "/"
        resp = form_login(self.app, "owner@%s.example" % slug, nxt, headers)
        self.assertEqual(resp.status, 200, resp.body)
        self.assertEqual(len(self.mailer.sent), 1)
        token = token_from(self.mailer.sent[-1])
        self.mailer.sent.clear()
        verified = handle(self.app, "GET", "/auth/verify", {"token": token}, headers)
        self.assertEqual(verified.status, 302, verified.body)
        return token, verified

    def test_same_email_is_isolated_per_org(self):
        form_login(self.app, "person@gmail.com", "/alpha/")
        form_login(self.app, "person@gmail.com", "/beta/", ip="203.0.113.11")
        self.assertEqual(len(self.mailer.sent), 2)
        alpha = handle(self.app, "GET", "/auth/verify", {"token": token_from(self.mailer.sent[0])})
        beta = handle(self.app, "GET", "/auth/verify", {"token": token_from(self.mailer.sent[1])})
        alpha_cookie = cookie_pair(alpha)
        me = handle(self.app, "GET", "/auth/me", headers={"cookie": alpha_cookie})
        self.assertEqual(json_body(me)["org"]["slug"], "alpha")
        denied = handle(self.app, "GET", "/internal/authorize", headers={
            "cookie": alpha_cookie,
            "x-auth-org": "beta",
            "x-forwarded-host": "n8n.example.com",
            "x-forwarded-uri": "/beta/api/data",
        })
        self.assertEqual(denied.status, 401)

    def test_unknown_email_matches_known_email(self):
        known = form_login(self.app, "owner@alpha.example", "/alpha/")
        unknown = form_login(self.app, "nobody@alpha.example", "/alpha/", ip="203.0.113.12")
        self.assertEqual(known.status, unknown.status)
        self.assertEqual(json_body(known)["message"], json_body(unknown)["message"])
        self.assertEqual(len(self.mailer.sent), 1)
        self.assertNotIn("nobody@alpha.example", self.mailer.sent[0]["text"])

    def test_unknown_org_does_not_enumerate(self):
        resp = form_login(self.app, "owner@alpha.example", "/missing/")
        self.assertEqual(resp.status, 200)
        self.assertEqual(self.mailer.sent, [])

    def test_magic_link_expires_and_is_single_use(self):
        form_login(self.app, "owner@alpha.example", "/alpha/")
        token = token_from(self.mailer.sent[0])
        digest = hash_token(token)
        self.clock.advance(901)
        expired = handle(self.app, "GET", "/auth/verify", {"token": token})
        self.assertEqual(expired.status, 400)
        self.assertIsNone(self.store.links[digest]["used_at"])
        self.clock.advance(-901)
        form_login(self.app, "owner@alpha.example", "/alpha/", ip="203.0.113.13")
        fresh = token_from(self.mailer.sent[-1])
        first = handle(self.app, "GET", "/auth/verify", {"token": fresh})
        second = handle(self.app, "GET", "/auth/verify", {"token": fresh})
        self.assertEqual(first.status, 302)
        self.assertEqual(second.status, 400)
        self.assertIsNotNone(self.store.links[hash_token(fresh)]["used_at"])

    def test_cookie_flags_and_hash_only_storage(self):
        token, verified = self._session_for("alpha")
        raw = set_cookie(verified)
        self.assertIn("HttpOnly", raw)
        self.assertIn("Secure", raw)
        self.assertIn("SameSite=Lax", raw)
        self.assertIn("Path=/", raw)
        self.assertNotIn("Domain=", raw)
        self.assertNotIn(token, raw)
        pair = cookie_pair(verified)
        self.assertNotIn(pair.split("=", 1)[1], self.store.sessions)
        self.assertIn(hash_token(pair.split("=", 1)[1]), self.store.sessions)
        self.assertNotIn(token, self.store.links)

    def test_logout_revokes_session(self):
        _, verified = self._session_for("alpha")
        pair = cookie_pair(verified)
        out = handle(self.app, "POST", "/auth/logout", headers={"cookie": pair, "accept": "application/json"})
        self.assertEqual(out.status, 200)
        me = handle(self.app, "GET", "/auth/me", headers={"cookie": pair})
        self.assertEqual(me.status, 401)

    def test_csrf_blocks_foreign_origin(self):
        _, verified = self._session_for("alpha")
        pair = cookie_pair(verified)
        blocked = handle(self.app, "POST", "/auth/logout", headers={
            "cookie": pair,
            "origin": "https://evil.example",
            "x-forwarded-host": "n8n.example.com",
        })
        self.assertEqual(blocked.status, 403)
        me = handle(self.app, "GET", "/auth/me", headers={"cookie": pair})
        self.assertEqual(me.status, 200)

    def test_open_redirect_is_rejected(self):
        resp = form_login(self.app, "owner@alpha.example", "https://evil.example")
        self.assertEqual(resp.status, 400)
        self.assertEqual(self.mailer.sent, [])
        denied = handle(self.app, "GET", "/internal/authorize", headers={
            "x-auth-org": "alpha",
            "x-forwarded-host": "n8n.example.com",
            "x-forwarded-uri": "https://evil.example/phish",
        })
        location = dict(denied.headers)["Location"]
        self.assertTrue(location.startswith("/auth/login?next="))
        self.assertNotIn("evil.example", location)

    def test_invites_are_owner_or_admin_only(self):
        _, verified = self._session_for("alpha")
        owner_cookie = cookie_pair(verified)
        member = self.store.get_user_by_email(self.alpha.id, "person@gmail.com")
        member_cookie = self._cookie_for(member, self.alpha)
        forbidden = self._invite(member_cookie, "new@alpha.example", "member")
        self.assertEqual(forbidden.status, 403)
        self.assertEqual(self.mailer.sent, [])
        listed = handle(self.app, "GET", "/auth/members", headers={"cookie": member_cookie})
        self.assertEqual(listed.status, 403)
        owner_role = self._invite(owner_cookie, "new@alpha.example", "owner")
        self.assertEqual(owner_role.status, 400)
        locked = self._invite(owner_cookie, "owner@alpha.example", "admin")
        self.assertEqual(locked.status, 409)
        sent = self._invite(owner_cookie, "new@alpha.example", "admin")
        self.assertEqual(sent.status, 200, sent.body)
        self.assertEqual(self.mailer.sent[-1]["to"], "new@alpha.example")
        self.assertIn("https://n8n.example.com/auth/verify?token=", self.mailer.sent[-1]["text"])
        created = self.store.get_user_by_email(self.alpha.id, "new@alpha.example")
        self.assertEqual(created.role, "admin")

    def test_invite_mail_failure_keeps_the_user(self):
        _, verified = self._session_for("alpha")
        self.app.mailer = BoomMailer()
        sent = self._invite(cookie_pair(verified), "later@alpha.example", "member")
        self.assertEqual(sent.status, 502)
        self.assertIsNotNone(self.store.get_user_by_email(self.alpha.id, "later@alpha.example"))

    def test_login_mail_failure_is_generic(self):
        self.app.mailer = BoomMailer()
        resp = form_login(self.app, "owner@alpha.example", "/alpha/")
        self.assertEqual(resp.status, 200)

    def test_rate_limit(self):
        limited = make_app(
            self.store, self.mailer, clock=self.clock, login_email_limit=2, login_ip_limit=100,
        )
        self.app = limited
        self.assertEqual(form_login(self.app, "owner@alpha.example", "/alpha/").status, 200)
        self.assertEqual(form_login(self.app, "owner@alpha.example", "/alpha/", ip="203.0.113.21").status, 200)
        blocked = form_login(self.app, "owner@alpha.example", "/alpha/", ip="203.0.113.22")
        self.assertEqual(blocked.status, 429)
        self.assertEqual(len(self.mailer.sent), 2)

    def _cookie_for(self, user, org):
        raw = "session-token-for-%s" % user.id
        from datetime import timedelta as _td
        self.store.sessions[hash_token(raw)] = {
            "user_id": user.id,
            "org_id": org.id,
            "expires_at": self.clock.now() + _td(days=1),
            "revoked_at": None,
        }
        return "ss_session=" + raw

    def _invite(self, cookie, email, role, headers=None):
        extra = {
            "cookie": cookie,
            "content-type": "application/json",
            "accept": "application/json",
        }
        if headers:
            extra.update(headers)
        body = json.dumps({"email": email, "role": role}).encode()
        return handle(self.app, "POST", "/auth/invite", headers=extra, body=body)


class CustomDomainTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.store = MemoryStore(self.clock.now)
        self.mailer = RecordingMailer()
        self.store.ensure_owner(
            "alpha", "Alpha", "owner@alpha.example", custom_domain="sales.alpha.example",
        )
        self.store.ensure_owner(
            "beta", "Beta", "owner@beta.example", custom_domain="sales.beta.example",
        )

    def app(self, **kwargs):
        return make_app(self.store, self.mailer, clock=self.clock, **kwargs)

    def test_hostname_normalization(self):
        self.assertEqual(normalize_hostname("Sales.Alpha.Example."), "sales.alpha.example")
        self.assertEqual(normalize_hostname("sales.alpha.example:443"), "sales.alpha.example")
        self.assertEqual(public_host({"x-forwarded-host": "sales.alpha.example:443"}), "sales.alpha.example")
        self.assertEqual(public_host({"host": "localhost:8787"}), "")
        for bad in ("https://sales.alpha.example", "sales.alpha.example/path", "not a host", "sales.alpha.example." * 20):
            with self.assertRaises(ValueError):
                normalize_hostname(bad)

    def test_login_on_custom_domain_and_on_path(self):
        app = self.app()
        custom = form_login(app, "owner@alpha.example", "/", {
            "X-Forwarded-Host": "sales.alpha.example",
            "X-Forwarded-Proto": "https",
        })
        self.assertEqual(custom.status, 200)
        self.assertTrue(self.mailer.sent[-1]["text"].startswith(
            "Sign in to the Alpha sales dashboard.\n\nhttps://sales.alpha.example/auth/verify?token="
        ))
        path = form_login(app, "owner@alpha.example", "/alpha/", {
            "X-Forwarded-Host": "n8n.example.com",
            "X-Forwarded-Proto": "https",
        }, ip="203.0.113.30")
        self.assertEqual(path.status, 200)
        self.assertIn("https://n8n.example.com/auth/verify?token=", self.mailer.sent[-1]["text"])
        self.assertNotIn("sales.alpha.example", self.mailer.sent[-1]["text"])
        form_login(app, "owner@alpha.example", "/", {
            "X-Forwarded-Host": "sales.alpha.example:8443",
            "X-Forwarded-Proto": "https",
        }, ip="203.0.113.32")
        self.assertIn("https://sales.alpha.example:8443/auth/verify?token=", self.mailer.sent[-1]["text"])

    def test_spoofed_host_does_not_change_the_link(self):
        app = self.app()
        form_login(app, "owner@alpha.example", "/alpha/", {"X-Forwarded-Host": "evil.example"})
        self.assertIn("https://n8n.example.com/auth/verify?token=", self.mailer.sent[-1]["text"])
        self.assertNotIn("evil.example", self.mailer.sent[-1]["text"])

    def test_origin_overrides(self):
        headers = {
            "X-Forwarded-Host": "n8n.example.com",
            "X-Forwarded-Proto": "https",
        }
        forced = self.app(magic_link_origin="custom")
        form_login(forced, "owner@alpha.example", "/alpha/", headers)
        self.assertIn("https://sales.alpha.example/auth/verify?token=", self.mailer.sent[-1]["text"])
        self.mailer.sent.clear()
        base = self.app(magic_link_origin="base")
        form_login(base, "owner@alpha.example", "/", {
            "X-Forwarded-Host": "sales.alpha.example",
            "X-Forwarded-Proto": "https",
        }, ip="203.0.113.31")
        self.assertIn("https://n8n.example.com/auth/verify?token=", self.mailer.sent[-1]["text"])

    def test_verify_redirects_and_rejects_the_other_host(self):
        app = self.app()
        form_login(app, "owner@alpha.example", "/", {
            "X-Forwarded-Host": "sales.alpha.example",
            "X-Forwarded-Proto": "https",
        })
        token = token_from(self.mailer.sent[-1])
        wrong = handle(app, "GET", "/auth/verify", {"token": token}, {
            "x-forwarded-host": "sales.beta.example",
        })
        self.assertEqual(wrong.status, 400)
        self.assertIsNone(set_cookie(wrong))
        right = handle(app, "GET", "/auth/verify", {"token": token}, {
            "x-forwarded-host": "sales.alpha.example",
            "x-forwarded-proto": "https",
        })
        self.assertEqual(right.status, 302)
        self.assertEqual(dict(right.headers)["Location"], "/")
        raw = set_cookie(right)
        self.assertNotIn("Domain=", raw)
        self.assertIn("HttpOnly", raw)
        path = handle(app, "GET", "/auth/login", headers={
            "cookie": cookie_pair(right),
            "x-forwarded-host": "n8n.example.com",
        }, query={"next": "/alpha/"})
        # already signed in on the n8n host, which is not another tenant
        self.assertEqual(path.status, 302)
        self.assertEqual(dict(path.headers)["Location"], "/alpha/")

    def test_session_cannot_cross_custom_domains(self):
        app = self.app()
        form_login(app, "owner@alpha.example", "/", {
            "X-Forwarded-Host": "sales.alpha.example",
            "X-Forwarded-Proto": "https",
        })
        token = token_from(self.mailer.sent[-1])
        verified = handle(app, "GET", "/auth/verify", {"token": token}, {
            "x-forwarded-host": "sales.alpha.example",
        })
        pair = cookie_pair(verified)
        allowed = handle(app, "GET", "/internal/authorize", headers={
            "cookie": pair,
            "x-auth-org": "alpha",
            "x-forwarded-host": "sales.alpha.example",
            "x-forwarded-uri": "/api/data",
        })
        self.assertEqual(allowed.status, 200)
        other = handle(app, "GET", "/internal/authorize", headers={
            "cookie": pair,
            "x-auth-org": "beta",
            "x-forwarded-host": "sales.beta.example",
            "x-forwarded-uri": "/api/data",
        })
        self.assertEqual(other.status, 401)
        mismatch = handle(app, "GET", "/internal/authorize", headers={
            "cookie": pair,
            "x-auth-org": "beta",
            "x-forwarded-host": "sales.alpha.example",
            "x-forwarded-uri": "/",
        })
        self.assertEqual(mismatch.status, 302)
        me = handle(app, "GET", "/auth/me", headers={
            "cookie": pair,
            "x-forwarded-host": "sales.beta.example",
        })
        self.assertEqual(me.status, 401)
        invite = handle(app, "POST", "/auth/invite", headers={
            "cookie": pair,
            "content-type": "application/json",
            "x-forwarded-host": "sales.beta.example",
        }, body=json.dumps({"email": "intruder@beta.example", "role": "admin"}).encode())
        self.assertEqual(invite.status, 401)
        self.assertEqual(len(self.mailer.sent), 1)

    def test_invite_on_custom_domain_uses_that_origin(self):
        app = self.app()
        form_login(app, "owner@alpha.example", "/", {
            "X-Forwarded-Host": "sales.alpha.example",
            "X-Forwarded-Proto": "https",
        })
        token = token_from(self.mailer.sent[-1])
        verified = handle(app, "GET", "/auth/verify", {"token": token}, {
            "x-forwarded-host": "sales.alpha.example",
        })
        invite = handle(app, "POST", "/auth/invite", headers={
            "cookie": cookie_pair(verified),
            "content-type": "application/json",
            "accept": "application/json",
            "x-forwarded-host": "sales.alpha.example",
            "x-forwarded-proto": "https",
        }, body=json.dumps({"email": "teammate@alpha.example", "role": "member"}).encode())
        self.assertEqual(invite.status, 200, invite.body)
        self.assertIn("https://sales.alpha.example/auth/verify?token=", self.mailer.sent[-1]["text"])

    def test_seed_sets_and_keeps_custom_domain(self):
        again = seed_owner(self.store, "Alpha", "Alpha Co", "owner@alpha.example", "")
        self.assertEqual(again["custom_domain"], "sales.alpha.example")
        self.assertFalse(again["created"])
        self.assertEqual(again["role"], "owner")
        moved = seed_owner(self.store, "alpha", "Alpha Co", "owner@alpha.example", "Sales.Other.Example")
        self.assertEqual(moved["custom_domain"], "sales.other.example")
        with self.assertRaises(ValueError):
            seed_owner(self.store, "beta", "Beta", "owner@beta.example", "sales.other.example")
        with self.assertRaises(ValueError):
            seed_owner(self.store, "acme", "Acme\nDROP", "owner@acme.example")


class MailerTests(unittest.TestCase):
    def test_smtp_and_webhook_dispatch(self):
        calls = []

        class FakeSMTP:
            def __init__(self, host, port, timeout=None, context=None):
                self.host = host
                self.started = False
                calls.append(self)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def ehlo(self):
                return None

            def starttls(self, context=None):
                self.started = True

            def login(self, user, password):
                self.login_args = (user, password)

            def send_message(self, message):
                self.message = message

        mailer = SmtpMailer(
            "smtp.example.com", 587, "dash", "secret-value", "dashboard@example.com", "starttls",
            smtp_factory=FakeSMTP,
        )
        mailer.send(to="owner@alpha.example", subject="Sign in", html="<p>hi</p>", text="hi")
        self.assertTrue(calls[0].started)
        self.assertEqual(calls[0].message["To"], "owner@alpha.example")

        seen = {}

        def post(url, body, headers, timeout):
            seen["url"] = url
            seen["body"] = json.loads(body)
            seen["headers"] = headers
            return 204, b""

        hook = mailer_from_env({
            "MAILER_PROVIDER": "n8n_webhook",
            "MAILER_WEBHOOK_URL": "http://n8n:5678/webhook/ss/mailer/magic-link",
            "MAILER_WEBHOOK_TOKEN": "0123456789abcdef",
        }, http_post=post)
        hook.send(to="owner@alpha.example", subject="Sign in", html="<p>hi</p>", text="hi")
        self.assertEqual(seen["url"], "http://n8n:5678/webhook/ss/mailer/magic-link")
        self.assertEqual(seen["body"]["to"], "owner@alpha.example")
        self.assertEqual(seen["headers"]["Authorization"], "Bearer " + "0123456789abcdef")

        resend_seen = {}

        def resend_post(url, body, headers, timeout):
            resend_seen["url"] = url
            resend_seen["body"] = json.loads(body)
            return 200, b""

        resend = mailer_from_env({
            "MAILER_PROVIDER": "resend",
            "RESEND_API_KEY": "test-key-not-a-live-secret",
            "MAIL_FROM": "dashboard@example.com",
        }, http_post=resend_post)
        resend.send(to="owner@alpha.example", subject="Sign in", html="<p>hi</p>", text="hi")
        self.assertEqual(resend_seen["url"], "https://api.resend.com/emails")
        self.assertEqual(resend_seen["body"]["to"], ["owner@alpha.example"])

    def test_rejects_short_token_and_header_injection(self):
        with self.assertRaises(ValueError):
            mailer_from_env({
                "MAILER_PROVIDER": "n8n_webhook",
                "MAILER_WEBHOOK_URL": "http://n8n:5678/webhook/ss/mailer/magic-link",
                "MAILER_WEBHOOK_TOKEN": "too-short",
            })
        sink = io.StringIO()
        with self.assertRaises(MailerError):
            ConsoleMailer(sink).send(to="owner@alpha.example", subject="hi\nBcc: x@evil.example", html="h", text="t")

    def test_bad_provider_is_a_startup_error(self):
        store = MemoryStore(Clock().now)
        with self.assertRaises(SystemExit):
            app_from_env({
                "PUBLIC_BASE_URL": "https://n8n.example.com",
                "MAILER_PROVIDER": "nope",
            }, store=store)
        with self.assertRaises(SystemExit):
            app_from_env({
                "PUBLIC_BASE_URL": "https://n8n.example.com",
                "MAILER_PROVIDER": "console",
                "MAGIC_LINK_ORIGIN": "sideways",
            }, store=store)


class RepoShapeTests(unittest.TestCase):
    def test_sql_and_seed_shape(self):
        schema = (ROOT / "sql" / "020_dashboard_auth.sql").read_text()
        seed = (ROOT / "sql" / "022_seed_dashboard_owner.sql").read_text()
        self.assertIn("CREATE TABLE IF NOT EXISTS", schema)
        self.assertNotIn("INSERT INTO", schema)
        self.assertIn("custom_domain", schema)
        self.assertIn("organizations_custom_domain_idx", schema)
        self.assertIn("users_org_email_idx", schema)
        self.assertIn("ON CONFLICT (org_id, email) DO NOTHING", seed)
        self.assertIn("WHEN NULLIF(lower(:'custom_domain'), '') IS NULL THEN organizations.custom_domain", seed)

    def test_caddy_snippets_and_files(self):
        builder = load_builder()
        token = "abcdef0123456789"
        path = builder.caddy_snippet("alpha", token)
        self.assertIn("forward_auth auth:8787", path)
        self.assertIn("transport http {", path)
        self.assertNotIn("\ttransport {", path)
        self.assertIn("header_up X-Auth-Org alpha", path)
        self.assertIn("header_up X-Forwarded-Host {http.request.host}", path)
        self.assertIn("handle /alpha/*", path)
        self.assertNotIn("basic_auth", path)
        host = builder.caddy_host_snippet("alpha", token, "Sales.Alpha.Example")
        self.assertRegex(host, r"(?m)^sales\.alpha\.example \{$")
        self.assertIn("handle /auth/*", host)
        self.assertIn("forward_auth auth:8787", host)
        self.assertIn("transport http {", host)
        self.assertNotIn("\ttransport {", host)
        self.assertIn("header_up X-Auth-Org alpha", host)
        self.assertIn("rewrite * /webhook/ss/alpha/dashboard/%s" % token, host)
        self.assertIn("root * /srv/dashboard", host)
        self.assertNotIn("handle /alpha", host)
        with self.assertRaises(SystemExit):
            builder.caddy_host_snippet("alpha", token, "https://sales.alpha.example")
        caddy = (ROOT / "deploy" / "Caddyfile").read_text()
        self.assertIn("handle /auth/*", caddy)
        self.assertIn("import /etc/caddy/dashboards/hosts/*.caddy", caddy)
        self.assertIn("reverse_proxy n8n:5678", caddy)
        self.assertIn("path /webhook/* /webhook-waiting/*", caddy)
        compose = (ROOT / "deploy" / "docker-compose.yml").read_text()
        auth = compose.split("  auth:", 1)[1].split("  caddy:", 1)[0]
        self.assertNotIn("\n    ports:", auth)
        self.assertIn("MAGIC_LINK_ORIGIN", auth)
        example = (ROOT / "clients" / "example" / "client.jsonc").read_text()
        self.assertIn('"custom_domain": null', example)
        self.assertNotIn("password_hash", example)
        page = (ROOT / "dashboard" / "app.js").read_text()
        self.assertIn("function authPath", page)
        self.assertIn("./api/data", page)
        self.assertNotIn("fetch('/auth/me'", page)
        workflow = json.loads((ROOT / "workflows" / "08-magic-link-email.json").read_text())
        self.assertFalse(workflow["active"])
        hook = workflow["nodes"][0]["parameters"]
        self.assertEqual(hook["path"], "ss/mailer/magic-link")
        self.assertEqual(hook["authentication"], "headerAuth")
        gmail = [n for n in workflow["nodes"] if n["type"] == "n8n-nodes-base.gmail"][0]
        self.assertEqual(gmail["parameters"]["operation"], "send")
        self.assertNotIn("__CLIENT_ID__", json.dumps(workflow))

    def test_verify_token_is_not_logged(self):
        clock = Clock()
        store = MemoryStore(clock.now)
        mailer = RecordingMailer()
        store.ensure_owner("alpha", "Alpha", "owner@alpha.example")
        app = make_app(store, mailer, clock=clock, cookie_secure=False)
        form_login(app, "owner@alpha.example", "/alpha/")
        token = token_from(mailer.sent[-1])
        httpd = make_server(app, "127.0.0.1", 0)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        port = httpd.server_address[1]
        err = io.StringIO()
        try:
            import http.client
            with redirect_stderr(err):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("GET", "/auth/verify?token=" + token)
                resp = conn.getresponse()
                resp.read()
                self.assertEqual(resp.status, 302)
        finally:
            httpd.shutdown()
            httpd.server_close()
        self.assertNotIn(token, err.getvalue())
        self.assertIn("/auth/verify", err.getvalue())


if __name__ == "__main__":
    unittest.main()
