"""Process entrypoint. Listens on PORT (default 8787) and does not publish itself.

Caddy reaches this process on the Docker network. Postgres is the only state.
"""
import logging
import os
import sys
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import urllib.parse

from auth.app import App, Request
from auth.mailer import mailer_from_env
from auth.store import PostgresStore

log = logging.getLogger("smoothsales.auth")


class SystemClock:
    def now(self):
        return datetime.now(timezone.utc)

    def mono(self):
        import time
        return time.monotonic()


class AuthServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        self._go()

    def do_POST(self):
        self._go()

    def do_HEAD(self):
        self._go()

    def do_PUT(self):
        self._go()

    def do_DELETE(self):
        self._go()

    def do_OPTIONS(self):
        self._go()

    def _go(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length < 0 or length > 65536:
            self.send_error(413)
            return
        body = self.rfile.read(length) if length else b""
        parsed = urllib.parse.urlsplit(self.path)
        query = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query, keep_blank_values=True).items()}
        headers = {k.lower(): v for k, v in self.headers.items()}
        ip = _client_ip(headers, self.client_address[0])
        request = Request(self.command, parsed.path, query, headers, body, ip)
        response = self.server.app.handle(request)
        self.send_response(response.status)
        for key, value in response.headers:
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(response.body)))
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD" and response.body:
            self.wfile.write(response.body)
        self.log_request(response.status)

    def log_request(self, code="-", size="-"):
        path = self.path.split("?", 1)[0]
        sys.stderr.write('%s "%s %s" %s\n' % (self.address_string(), self.command, path, code))

    def log_message(self, fmt, *args):
        sys.stderr.write("auth: " + (fmt % args) + "\n")


def _client_ip(headers, peer):
    forwarded = headers.get("x-forwarded-for", "")
    parts = [p.strip() for p in forwarded.split(",") if p.strip()]
    if parts:
        return parts[-1]
    return peer


def make_server(app, host, port):
    httpd = AuthServer((host, int(port)), Handler)
    httpd.app = app
    return httpd


def _env_bool(env, name, default):
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(env, name, default):
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    return int(raw)


def postgres_store_from_env(env=None):
    env = env if env is not None else os.environ
    url = (env.get("DATABASE_URL") or "").strip()
    if url:
        return PostgresStore(conninfo=url)
    password = env.get("PGPASSWORD")
    if password is None or password == "":
        raise SystemExit("PGPASSWORD or DATABASE_URL is required")
    return PostgresStore(connect_kwargs={
        "host": env.get("PGHOST") or "postgres",
        "port": int(env.get("PGPORT") or "5432"),
        "user": env.get("PGUSER") or "ss_auth",
        "password": password,
        "dbname": env.get("PGDATABASE") or "sales_ops",
    })


def app_from_env(env=None, store=None, mailer=None):
    env = env if env is not None else os.environ
    public = (env.get("PUBLIC_BASE_URL") or "").strip()
    if not public:
        raise SystemExit("PUBLIC_BASE_URL is required")
    origin_mode = (env.get("MAGIC_LINK_ORIGIN") or "auto").strip().lower()
    if origin_mode not in {"auto", "custom", "base"}:
        raise SystemExit("MAGIC_LINK_ORIGIN must be auto, custom, or base")
    try:
        chosen_mailer = mailer if mailer is not None else mailer_from_env(env)
    except ValueError as exc:
        raise SystemExit("mailer: %s" % exc) from exc
    chosen_store = store if store is not None else postgres_store_from_env(env)
    return App(
        chosen_store,
        chosen_mailer,
        clock=SystemClock(),
        public_base_url=public,
        cookie_secure=_env_bool(env, "COOKIE_SECURE", True),
        cookie_name=(env.get("SESSION_COOKIE") or "ss_session").strip() or "ss_session",
        magic_ttl_seconds=_env_int(env, "MAGIC_LINK_TTL_SECONDS", 900),
        session_ttl_seconds=_env_int(env, "SESSION_TTL_SECONDS", 14 * 24 * 3600),
        magic_link_origin=origin_mode,
    )


def main():
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )
    app = app_from_env()
    app.store.wait_until_ready()
    host = os.environ.get("BIND") or "0.0.0.0"
    port = int(os.environ.get("PORT") or "8787")
    httpd = make_server(app, host, port)
    log.info("listening on %s:%s", host, port)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        httpd.shutdown()


if __name__ == "__main__":
    main()
