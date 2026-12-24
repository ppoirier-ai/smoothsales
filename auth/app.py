"""HTTP API for magic-link login, sessions, and team invites."""
import json
import logging
import urllib.parse
from datetime import timedelta

from auth.ids import (
    RESERVED_SLUGS,
    SLUG_RE,
    clean_org_name,
    hash_token,
    new_token,
    normalize_email,
    public_host,
    request_host,
    safe_next,
    slug_from_next,
)
from auth.mailer import MailerError
from auth.ops import (
    OpsError,
    can_edit_config,
    parse_deal_ids,
    parse_node_settings,
    parse_template,
    require_deal_id,
    require_node_id,
    require_template_id,
)
from auth.pages import login_page, message_page
from auth.rate_limit import RateLimiter
from auth.store import OwnerLocked

log = logging.getLogger("smoothsales.auth")

GENERIC = "If an account exists for that email, we sent a sign-in link. It expires shortly and works only once."
RATE_LIMITED = "Too many sign-in emails were requested. Wait a few minutes and try again."
INVITE_ROLES = {"owner", "admin"}


class Request:
    def __init__(self, method, path, query, headers, body, client_ip="unknown"):
        self.method = method.upper()
        self.path = path
        self.query = query or {}
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}
        self.body = body or b""
        self.client_ip = client_ip or "unknown"


class Response:
    def __init__(self, status, headers, body):
        self.status = status
        self.headers = list(headers)
        self.body = body if isinstance(body, bytes) else body.encode("utf-8")


class App:
    def __init__(
        self,
        store,
        mailer,
        *,
        clock,
        public_base_url,
        cookie_secure=True,
        cookie_name="ss_session",
        magic_ttl_seconds=900,
        session_ttl_seconds=14 * 24 * 3600,
        magic_link_origin="auto",
        login_email_limit=5,
        login_email_window=900,
        login_ip_limit=30,
        login_ip_window=900,
        invite_limit=30,
        invite_window=3600,
    ):
        parsed = urllib.parse.urlparse(public_base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("PUBLIC_BASE_URL must be an http(s) URL")
        self.store = store
        self.mailer = mailer
        self.clock = clock
        self.public_base_url = public_base_url.rstrip("/")
        self.cookie_secure = cookie_secure
        self.cookie_name = cookie_name
        self.magic_ttl_seconds = int(magic_ttl_seconds)
        self.session_ttl_seconds = int(session_ttl_seconds)
        origin_mode = (magic_link_origin or "auto").strip().lower()
        if origin_mode not in {"auto", "custom", "base"}:
            raise ValueError("MAGIC_LINK_ORIGIN must be auto, custom, or base")
        self.magic_link_origin = origin_mode
        self.login_email_limit = RateLimiter(login_email_limit, login_email_window, clock.mono)
        self.login_ip_limit = RateLimiter(login_ip_limit, login_ip_window, clock.mono)
        self.invite_limit = RateLimiter(invite_limit, invite_window, clock.mono)

    def handle(self, request):
        path = request.path.rstrip("/") or "/"
        method = request.method
        if path == "/healthz" and method in {"GET", "HEAD"}:
            return self._text(200, "ok")
        if path == "/internal/authorize":
            return self.authorize(request)
        if path == "/auth/login" and method == "GET":
            return self.login_form(request)
        if path == "/auth/login" and method == "POST":
            return self.login_submit(request)
        if path == "/auth/verify" and method == "GET":
            return self.verify(request)
        if path == "/auth/logout" and method == "POST":
            return self.logout(request)
        if path == "/auth/me" and method == "GET":
            return self.me(request)
        if path == "/auth/members" and method == "GET":
            return self.members(request)
        if path == "/auth/invite" and method == "POST":
            return self.invite(request)
        if path == "/auth/ops" and method == "GET":
            return self.ops_state(request)
        if path == "/auth/ops/templates" and method == "PUT":
            return self.ops_save_template(request)
        if path == "/auth/ops/templates/reset" and method == "POST":
            return self.ops_reset_template(request)
        if path == "/auth/ops/nodes" and method == "PUT":
            return self.ops_save_node(request)
        if path == "/auth/ops/leads/claim" and method == "POST":
            return self.ops_claim(request)
        if path == "/auth/ops/leads/assign" and method == "POST":
            return self.ops_assign(request)
        if path in {
            "/auth/login", "/auth/verify", "/auth/logout", "/auth/me", "/auth/members", "/auth/invite",
            "/auth/ops", "/auth/ops/templates", "/auth/ops/templates/reset", "/auth/ops/nodes",
            "/auth/ops/leads/claim", "/auth/ops/leads/assign",
        }:
            return self._text(405, "method not allowed")
        return self._text(404, "not found")

    # ---------------------------------------------------------------- routes
    def authorize(self, request):
        header = (request.headers.get("x-auth-org") or "").strip().lower()
        uri = request.headers.get("x-forwarded-uri") or "/"
        org, reason = self._resolve_org(request, uri, header_slug=header or None)
        session = self._session_for_request(request)
        if reason is None and org and session and session.org.id == org.id:
            return Response(200, [
                ("Cache-Control", "no-store"),
                ("X-Auth-User", session.user.email),
                ("X-Auth-Role", session.user.role),
                ("X-Auth-Org", session.org.slug),
            ], b"")
        if _is_api(uri):
            return self._json(401, {"error": "unauthorized"})
        slug = org.slug if org and reason is None else None
        loc = "/auth/login?next=" + urllib.parse.quote(safe_next(uri, slug), safe="")
        return self._redirect(loc)

    def login_form(self, request):
        nxt = request.query.get("next") or ""
        org, reason = self._resolve_org(request, nxt)
        title = "Sign in to %s" % org.name if org and reason is None else "Sign in"
        session = self._session_for_request(request)
        if session and org and reason is None and session.org.id == org.id:
            return self._redirect(self._home_path(org, request))
        return self._html(login_page(
            title=title, next_path=self._form_next(nxt, request),
            banner=None, banner_kind="ok", minutes=self._minutes(),
        ))

    def login_submit(self, request):
        form = _parse_body(request)
        if form is None:
            return self._login_result(request, 400, "Enter a valid email address.", "err", "")
        nxt = form.get("next") or request.query.get("next") or ""
        email, email_err = _email_field(form.get("email"))
        org, reason = self._resolve_org(request, nxt)
        if email_err:
            if not self.login_ip_limit.allow(request.client_ip):
                return self._login_result(request, 429, RATE_LIMITED, "err", nxt)
            return self._login_result(request, 400, "Enter a valid email address.", "err", nxt)
        if reason == "unknown":
            if not self.login_email_limit.allow(email) or not self.login_ip_limit.allow(request.client_ip):
                return self._login_result(request, 429, RATE_LIMITED, "err", nxt)
            return self._login_result(request, 200, GENERIC, "ok", nxt)
        if reason or org is None:
            if not self.login_ip_limit.allow(request.client_ip):
                return self._login_result(request, 429, RATE_LIMITED, "err", nxt)
            return self._login_result(
                request, 400, "Open your dashboard link, then request a sign-in email from that page.", "err", nxt)
        if not self.login_email_limit.allow(email) or not self.login_ip_limit.allow(request.client_ip):
            return self._login_result(request, 429, RATE_LIMITED, "err", nxt)
        user = self.store.get_user_by_email(org.id, email)
        if user:
            self._deliver(user, org, "login", strict=False, request=request)
        return self._login_result(request, 200, GENERIC, "ok", nxt)

    def verify(self, request):
        raw = request.query.get("token") or ""
        fail = self._html(message_page(
            title="Link expired",
            message="This sign-in link is invalid or has expired. Request a new one from the sign-in page.",
            kind="err",
        ), 400)
        if not raw or len(raw) > 256:
            return fail
        try:
            token_hash = hash_token(raw)
        except ValueError:
            return fail
        try:
            linked = self.store.peek_magic_link(token_hash)
        except Exception:
            log.exception("peek failed")
            return fail
        if not linked or not SLUG_RE.fullmatch(linked.slug) or linked.slug in RESERVED_SLUGS:
            return fail
        host_org = self._org_from_host(request)
        if host_org and host_org.id != linked.id:
            return fail
        try:
            session_raw = new_token()
            session_hash = hash_token(session_raw)
            expires = self.clock.now() + timedelta(seconds=self.session_ttl_seconds)
            session = self.store.redeem(token_hash, session_hash, expires)
        except Exception:
            log.exception("redeem failed")
            return fail
        if not session or session.org.id != linked.id:
            return fail
        response = self._redirect(self._home_path(session.org, request))
        response.headers.append(("Set-Cookie", self._cookie(session_raw, self.session_ttl_seconds)))
        return response

    def logout(self, request):
        if not _origin_ok(request):
            return self._json(403, {"error": "forbidden", "message": "Cross-site request blocked."})
        raw = _cookie_value(request.headers.get("cookie"), self.cookie_name)
        if raw:
            try:
                self.store.revoke_session(hash_token(raw))
            except ValueError:
                pass
        response = self._json(200, {"ok": True})
        response.headers.append(("Set-Cookie", self._cookie("", 0)))
        return response

    def me(self, request):
        session = self._session_for_request(request)
        if not session:
            return self._json(401, {"error": "unauthorized"})
        return self._json(200, _public_user(session))

    def members(self, request):
        session = self._require_inviter(request)
        if isinstance(session, Response):
            return session
        rows = self.store.list_members(session.org.id)
        return self._json(200, {"members": [_public_member(u) for u in rows]})

    def invite(self, request):
        if not _origin_ok(request):
            return self._json(403, {"error": "forbidden", "message": "Cross-site request blocked."})
        session = self._require_inviter(request)
        if isinstance(session, Response):
            return session
        form = _parse_body(request)
        if form is None:
            return self._json(400, {"error": "invalid", "message": "Enter a valid email address."})
        email, email_err = _email_field(form.get("email"))
        if email_err:
            return self._json(400, {"error": "invalid", "message": "Enter a valid email address."})
        role = (form.get("role") or "member").strip().lower()
        if role not in {"member", "admin"}:
            return self._json(400, {"error": "invalid", "message": "Role must be member or admin."})
        existing = self.store.get_user_by_email(session.org.id, email)
        if existing and existing.role == "owner":
            return self._json(409, {
                "error": "owner",
                "message": "That person's role is owner and can't be changed here.",
            })
        if existing and existing.id == session.user.id and existing.role != role:
            return self._json(400, {"error": "invalid", "message": "You can't change your own role here."})
        if not self.invite_limit.allow(session.org.id):
            return self._json(429, {"error": "rate_limited", "message": "Too many invites. Try again later."})
        try:
            user = self.store.upsert_member(session.org.id, email, role)
        except OwnerLocked:
            return self._json(409, {
                "error": "owner",
                "message": "That person's role is owner and can't be changed here.",
            })
        try:
            self._deliver(user, session.org, "invite", strict=True, request=request)
        except MailerError:
            return self._json(502, {
                "error": "mailer",
                "message": "Could not send the invite email. They were added to the team; try again to send a new link.",
            })
        return self._json(200, {"ok": True, "email": user.email, "role": user.role})

    def ops_state(self, request):
        session = self._require_session(request)
        if isinstance(session, Response):
            return session
        people = [_public_person(u) for u in self.store.list_members(session.org.id)]
        return self._json(200, {
            "preview": False,
            "can_edit": can_edit_config(session.user.role),
            "viewer": _public_person(session.user),
            "people": people,
            "templates": [_public_template(r) for r in self.store.list_template_overrides(session.org.id)],
            "node_settings": [_public_settings(r) for r in self.store.list_node_settings(session.org.id)],
            "ownership": [_public_ownership(r, people) for r in self.store.list_ownership(session.org.id)],
        })

    def ops_save_template(self, request):
        session = self._require_editor(request)
        if isinstance(session, Response):
            return session
        payload = _parse_json_object(request)
        try:
            fields = parse_template(payload or {})
        except OpsError as exc:
            return self._ops_error(exc)
        row = self.store.upsert_template_override(session.org.id, session.user.id, fields)
        return self._json(200, {"ok": True, "template": _public_template(row)})

    def ops_reset_template(self, request):
        session = self._require_editor(request)
        if isinstance(session, Response):
            return session
        payload = _parse_json_object(request) or {}
        try:
            node_id = require_node_id(payload.get("node_id"))
            template_id = require_template_id(payload.get("template_id") or payload.get("id"))
        except OpsError as exc:
            return self._ops_error(exc)
        self.store.delete_template_override(session.org.id, node_id, template_id)
        return self._json(200, {"ok": True, "reset": True, "node_id": node_id, "template_id": template_id})

    def ops_save_node(self, request):
        session = self._require_editor(request)
        if isinstance(session, Response):
            return session
        payload = _parse_json_object(request)
        try:
            fields = parse_node_settings(payload or {})
        except OpsError as exc:
            return self._ops_error(exc)
        row = self.store.upsert_node_settings(session.org.id, session.user.id, fields)
        return self._json(200, {"ok": True, "settings": _public_settings(row)})

    def ops_claim(self, request):
        session = self._require_session(request)
        if isinstance(session, Response):
            return session
        if not _origin_ok(request):
            return self._json(403, {"error": "forbidden", "message": "Cross-site request blocked."})
        payload = _parse_json_object(request)
        try:
            deal_ids = parse_deal_ids(payload or {}, allow_many=True)
        except OpsError as exc:
            return self._ops_error(exc)
        people = [_public_person(u) for u in self.store.list_members(session.org.id)]
        last = None
        for deal_id in deal_ids:
            row, claimed = self.store.claim_lead(session.org.id, deal_id, session.user.id)
            last = (row, claimed, deal_id)
            if claimed:
                return self._json(200, {
                    "ok": True,
                    "claimed": True,
                    "ownership": _public_ownership(row, people),
                })
        row, claimed, deal_id = last if last else (None, False, deal_ids[0])
        if row and row.get("owner_user_id") == session.user.id:
            return self._json(200, {
                "ok": True,
                "claimed": False,
                "already_yours": True,
                "ownership": _public_ownership(row, people),
            })
        return self._json(409, {
            "error": "taken",
            "message": "That lead is already assigned.",
            "claimed": False,
            "ownership": _public_ownership(row, people) if row else {"deal_id": deal_id, "owner_user_id": None},
        })

    def ops_assign(self, request):
        session = self._require_session(request)
        if isinstance(session, Response):
            return session
        if not _origin_ok(request):
            return self._json(403, {"error": "forbidden", "message": "Cross-site request blocked."})
        payload = _parse_json_object(request) or {}
        try:
            deal_id = require_deal_id(payload.get("deal_id"))
        except OpsError as exc:
            return self._ops_error(exc)
        owner_id = payload.get("owner_user_id")
        if owner_id in ("", None):
            owner_id = None
        else:
            owner_id = str(owner_id)
        # Members may take an unassigned lead or release their own. Owners/admins may reassign anyone.
        current = None
        for row in self.store.list_ownership(session.org.id):
            if row["deal_id"] == deal_id:
                current = row
                break
        current_owner = current["owner_user_id"] if current else None
        if not can_edit_config(session.user.role):
            releasing = owner_id is None and current_owner == session.user.id
            claiming = owner_id == session.user.id and current_owner in (None, session.user.id)
            if not (releasing or claiming):
                return self._json(403, {
                    "error": "forbidden",
                    "message": "Members can claim an open lead or release their own. Owners and admins reassign.",
                })
            if claiming and current_owner is None:
                row, claimed = self.store.claim_lead(session.org.id, deal_id, session.user.id)
                people = [_public_person(u) for u in self.store.list_members(session.org.id)]
                if not claimed:
                    return self._json(409, {"error": "taken", "message": "That lead is already assigned."})
                return self._json(200, {"ok": True, "ownership": _public_ownership(row, people)})
        try:
            row = self.store.assign_lead(session.org.id, deal_id, owner_id)
        except ValueError:
            return self._json(400, {"error": "invalid", "message": "Owner must be a member of this organization."})
        people = [_public_person(u) for u in self.store.list_members(session.org.id)]
        return self._json(200, {"ok": True, "ownership": _public_ownership(row, people)})

    # ---------------------------------------------------------------- helpers
    def _deliver(self, user, org, purpose, strict, request=None):
        raw = new_token()
        expires = self.clock.now() + timedelta(seconds=self.magic_ttl_seconds)
        self.store.create_magic_link(user.id, org.id, purpose, hash_token(raw), expires)
        url = self._link_origin(org, request) + "/auth/verify?token=" + urllib.parse.quote(raw, safe="")
        subject, html, text = _message(org.name, url, purpose, self._minutes())
        try:
            self.mailer.send(to=user.email, subject=subject, html=html, text=text)
        except Exception as exc:
            log.error("magic link mail failed org=%s purpose=%s error=%s", org.slug, purpose, type(exc).__name__)
            if strict:
                raise MailerError(type(exc).__name__) from exc

    def _session(self, request):
        raw = _cookie_value(request.headers.get("cookie"), self.cookie_name)
        if not raw:
            return None
        try:
            return self.store.get_session(hash_token(raw))
        except ValueError:
            return None

    def _require_inviter(self, request):
        session = self._session_for_request(request)
        if not session:
            return self._json(401, {"error": "unauthorized"})
        if session.user.role not in INVITE_ROLES:
            return self._json(403, {"error": "forbidden", "message": "Only owners and admins can manage teammates."})
        return session

    def _require_session(self, request):
        session = self._session_for_request(request)
        if not session:
            return self._json(401, {"error": "unauthorized"})
        return session

    def _require_editor(self, request):
        if not _origin_ok(request):
            return self._json(403, {"error": "forbidden", "message": "Cross-site request blocked."})
        session = self._require_session(request)
        if isinstance(session, Response):
            return session
        if not can_edit_config(session.user.role):
            return self._json(403, {
                "error": "forbidden",
                "message": "Only owners and admins can edit templates and node settings.",
            })
        return session

    def _ops_error(self, exc):
        return self._json(exc.status, {"error": exc.code, "message": exc.message})

    def _org_from_host(self, request):
        host = public_host(request.headers)
        if not host:
            return None
        return self.store.get_org_by_domain(host)

    def _resolve_org(self, request, next_path=None, header_slug=None):
        """Org from the public host and/or a client slug. Disagreeing signals fail closed."""
        host_org = self._org_from_host(request)
        path_slug = slug_from_next(next_path or "")
        header = None
        if header_slug:
            header = header_slug.strip().lower()
            if header in RESERVED_SLUGS or not SLUG_RE.fullmatch(header):
                return None, "conflict"
        if header and path_slug and header != path_slug:
            return None, "conflict"
        slug = header or path_slug
        slug_org = self.store.get_org_by_slug(slug) if slug else None
        if slug and slug_org is None:
            return None, "conflict" if host_org else "unknown"
        if host_org and slug_org and host_org.id != slug_org.id:
            return None, "conflict"
        org = host_org or slug_org
        if org is None:
            return None, "missing"
        return org, None

    def _home_path(self, org, request):
        if org.custom_domain and public_host(request.headers) == org.custom_domain:
            return "/"
        return "/%s/" % org.slug

    def _form_next(self, nxt, request):
        org, reason = self._resolve_org(request, nxt)
        if reason or not org:
            return ""
        if slug_from_next(nxt):
            return nxt
        if not nxt or nxt == "/":
            return "/"
        if isinstance(nxt, str) and nxt.startswith("/") and safe_next(nxt) == nxt:
            return nxt
        return ""

    def _session_for_request(self, request):
        session = self._session(request)
        if not session:
            return None
        host_org = self._org_from_host(request)
        if host_org and host_org.id != session.org.id:
            return None
        return session

    def _link_origin(self, org, request):
        custom = org.custom_domain
        if self.magic_link_origin == "custom" and custom:
            return "https://" + custom
        if self.magic_link_origin == "base":
            return self.public_base_url
        host = public_host(request.headers) if request is not None else ""
        base = urllib.parse.urlparse(self.public_base_url)
        base_host = (base.hostname or "").lower()
        if custom and host == custom:
            return _request_origin(request, "https")
        if host and base_host and host == base_host:
            return _request_origin(request, base.scheme)
        return self.public_base_url

    def _minutes(self):
        return max(1, int(round(self.magic_ttl_seconds / 60)))

    def _cookie(self, value, max_age):
        parts = [
            "%s=%s" % (self.cookie_name, value),
            "HttpOnly",
            "SameSite=Lax",
            "Path=/",
            "Max-Age=%d" % int(max_age),
        ]
        if self.cookie_secure:
            parts.append("Secure")
        return "; ".join(parts)

    def _login_result(self, request, status, message, kind, nxt):
        if _wants_json(request):
            if status == 200:
                return self._json(200, {"ok": True, "message": message})
            return self._json(status, {"error": "invalid" if status == 400 else "rate_limited", "message": message})
        org, reason = self._resolve_org(request, nxt)
        title = "Sign in to %s" % org.name if org and reason is None else "Sign in"
        return self._html(login_page(
            title=title, next_path=self._form_next(nxt, request),
            banner=message, banner_kind=kind, minutes=self._minutes(),
        ), status)

    def _json(self, status, payload):
        return Response(status, _base_headers("application/json; charset=utf-8"), json.dumps(payload))

    def _html(self, html, status=200):
        headers = _base_headers("text/html; charset=utf-8")
        headers.append((
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
        ))
        headers.append(("X-Frame-Options", "DENY"))
        return Response(status, headers, html)

    def _text(self, status, text):
        return Response(status, _base_headers("text/plain; charset=utf-8"), text)

    def _redirect(self, location):
        headers = _base_headers("text/plain; charset=utf-8")
        headers.append(("Location", location))
        return Response(302, headers, "")


def _base_headers(content_type):
    return [
        ("Content-Type", content_type),
        ("Cache-Control", "no-store"),
        ("X-Content-Type-Options", "nosniff"),
        ("Referrer-Policy", "no-referrer"),
    ]


def _public_user(session):
    return {
        "id": session.user.id,
        "email": session.user.email,
        "role": session.user.role,
        "org": {
            "slug": session.org.slug,
            "name": session.org.name,
            "custom_domain": session.org.custom_domain,
        },
    }


def _public_member(user):
    created = user.created_at
    stamp = created.strftime("%Y-%m-%dT%H:%M:%SZ") if created else None
    return {"id": user.id, "email": user.email, "role": user.role, "created_at": stamp}


def _public_person(user):
    return {"id": user.id, "email": user.email, "role": user.role}


def _stamp_value(value):
    if value is None:
        return None
    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%dT%H:%M:%SZ")
    return str(value)


def _public_template(row):
    return {
        "node_id": row["node_id"],
        "template_id": row["template_id"],
        "id": row["template_id"],
        "label": row["label"],
        "channel": row["channel"],
        "trigger": row["trigger"],
        "touchpoint": row.get("touchpoint"),
        "day_offset": row.get("day_offset"),
        "subject": row.get("subject"),
        "body": row["body"],
        "notes": row.get("notes"),
        "active": bool(row.get("active", True)),
        "overridden": True,
        "updated_at": _stamp_value(row.get("updated_at")),
    }


def _public_settings(row):
    return {
        "node_id": row["node_id"],
        "handling": row.get("handling") or "manual",
        "test_share_pct": row.get("test_share_pct"),
        "live_dialing": False,
        "updated_at": _stamp_value(row.get("updated_at")),
    }


def _public_ownership(row, people):
    if not row:
        return None
    owner_id = row.get("owner_user_id")
    email = None
    if owner_id:
        for person in people:
            if person["id"] == owner_id:
                email = person["email"]
                break
    return {
        "deal_id": row["deal_id"],
        "owner_user_id": owner_id,
        "owner_email": email,
        "claimed_at": _stamp_value(row.get("claimed_at")),
    }


def _message(org_name, url, purpose, minutes):
    name = clean_org_name(org_name)
    if purpose == "invite":
        subject = "You're invited to %s" % name
        lead = "You've been invited to the %s sales dashboard." % name
    else:
        subject = "Sign in to %s" % name
        lead = "Sign in to the %s sales dashboard." % name
    text = "%s\n\n%s\n\nThis link expires in %s minutes and can only be used once.\nIf you did not expect this email, you can ignore it.\n" % (
        lead, url, minutes)
    html = (
        "<p>%s</p><p><a href=\"%s\">Sign in</a></p>"
        "<p>This link expires in %s minutes and can only be used once. "
        "If you did not expect this email, you can ignore it.</p><p>%s</p>"
    ) % (_esc(lead), _esc(url), int(minutes), _esc(url))
    return subject, html, text


def _esc(value):
    return (value or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _is_api(uri):
    path = (uri or "").split("?", 1)[0]
    return "/api/" in path


def _email_field(value):
    try:
        return normalize_email(value or ""), None
    except ValueError:
        return None, "invalid"


def _parse_json_object(request):
    if not request.body:
        return {}
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _parse_body(request):
    if not request.body:
        return {}
    ctype = request.headers.get("content-type", "")
    try:
        if "application/json" in ctype:
            data = json.loads(request.body.decode("utf-8"))
            if not isinstance(data, dict):
                return None
            out = {}
            for key, value in data.items():
                if isinstance(value, str):
                    out[str(key)] = value
                elif value is None:
                    out[str(key)] = ""
                else:
                    out[str(key)] = str(value)
            return out
        parsed = urllib.parse.parse_qs(request.body.decode("utf-8"), keep_blank_values=True)
        return {k: v[0] for k, v in parsed.items()}
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return None


def _wants_json(request):
    ctype = request.headers.get("content-type", "")
    if "application/json" in ctype:
        return True
    accept = request.headers.get("accept", "")
    return "application/json" in accept and "text/html" not in accept


def _cookie_value(header, name):
    if not header:
        return None
    for part in header.split(";"):
        key, _, value = part.strip().partition("=")
        if key == name and value:
            return value
    return None


def _request_origin(request, scheme):
    host = public_host(request.headers)
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    if proto not in {"http", "https"}:
        proto = scheme if scheme in {"http", "https"} else "https"
    raw = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "")
    raw = raw.split(",")[0].strip()
    port = ""
    if raw.count(":") == 1:
        _, maybe = raw.rsplit(":", 1)
        default = "443" if proto == "https" else "80"
        if maybe.isdigit() and maybe != default:
            port = ":" + maybe
    return "%s://%s%s" % (proto, host, port)


def _origin_ok(request):
    origin = request.headers.get("origin")
    if not origin:
        return True
    parsed = urllib.parse.urlparse(origin)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    expected = request_host(request.headers)
    got = request_host({"host": parsed.hostname})
    return bool(expected) and expected == got
