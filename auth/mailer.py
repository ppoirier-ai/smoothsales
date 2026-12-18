"""Swappable outbound mail. MAILER_PROVIDER selects the implementation.

Providers
- console: writes the message to stdout (local development and tests)
- smtp: STARTTLS, implicit TLS, or plain SMTP
- resend: https://api.resend.com/emails
- n8n_webhook: POST {to, subject, html, text} with a bearer token
"""
import json
import smtplib
import ssl
import sys
import urllib.error
import urllib.request
from email.message import EmailMessage

from auth.ids import normalize_email


class MailerError(Exception):
    pass


def _header(value, label):
    text = "" if value is None else str(value)
    if not text or any(c in text for c in "\r\n\x00"):
        raise MailerError("invalid %s" % label)
    return text


class ConsoleMailer:
    name = "console"

    def __init__(self, sink=None):
        self.sink = sink if sink is not None else sys.stdout

    def send(self, *, to, subject, html, text):
        to = normalize_email(to)
        subject = _header(subject, "subject")
        self.sink.write(
            "----- magic link -----\nto: %s\nsubject: %s\n\n%s\n\n%s\n----- end -----\n"
            % (to, subject, text or "", html or "")
        )
        if hasattr(self.sink, "flush"):
            self.sink.flush()


class SmtpMailer:
    name = "smtp"

    def __init__(self, host, port, username, password, from_addr, tls, timeout=20,
                 smtp_factory=None, smtp_ssl_factory=None):
        if tls not in {"starttls", "ssl", "none"}:
            raise ValueError("SMTP_TLS must be starttls, ssl, or none")
        self.host = _header(host, "host")
        self.port = int(port)
        self.username = username or ""
        self.password = password or ""
        if bool(self.username) != bool(self.password):
            raise ValueError("set both SMTP_USER and SMTP_PASSWORD, or neither")
        self.from_addr = _header(from_addr, "from")
        self.tls = tls
        self.timeout = timeout
        self.smtp_factory = smtp_factory or smtplib.SMTP
        self.smtp_ssl_factory = smtp_ssl_factory or smtplib.SMTP_SSL

    def send(self, *, to, subject, html, text):
        to = normalize_email(to)
        subject = _header(subject, "subject")
        msg = EmailMessage()
        msg["From"] = self.from_addr
        msg["To"] = to
        msg["Subject"] = subject
        msg.set_content(text or "")
        if html:
            msg.add_alternative(html, subtype="html")
        context = ssl.create_default_context()
        if self.tls == "ssl":
            client = self.smtp_ssl_factory(self.host, self.port, timeout=self.timeout, context=context)
        else:
            client = self.smtp_factory(self.host, self.port, timeout=self.timeout)
        try:
            with client:
                if self.tls == "starttls":
                    client.ehlo()
                    client.starttls(context=context)
                    client.ehlo()
                if self.username:
                    client.login(self.username, self.password)
                client.send_message(msg)
        except MailerError:
            raise
        except Exception as exc:
            raise MailerError("smtp %s" % type(exc).__name__) from exc


class HttpMailer:
    """Shared POST helper for Resend and the n8n webhook."""

    def __init__(self, name, url, headers, payload_fn, http_post, timeout=20):
        self.name = name
        self.url = url
        self.headers = headers
        self.payload_fn = payload_fn
        self.http_post = http_post
        self.timeout = timeout

    def send(self, *, to, subject, html, text):
        to = normalize_email(to)
        subject = _header(subject, "subject")
        if not html and not text:
            raise MailerError("empty body")
        body = json.dumps(self.payload_fn(to, subject, html or "", text or "")).encode("utf-8")
        status, _payload = self.http_post(self.url, body, dict(self.headers), self.timeout)
        if status < 200 or status >= 300:
            raise MailerError("%s HTTP %s" % (self.name, status))


def default_http_post(url, body, headers, timeout):
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _require(env, name):
    value = (env.get(name) or "").strip()
    if not value:
        raise ValueError("%s is required" % name)
    return value


def _http_url(value, label):
    from urllib.parse import urlparse
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("%s must be an http(s) URL" % label)
    return value


def mailer_from_env(env, *, http_post=None, smtp_factory=None, smtp_ssl_factory=None, console_sink=None):
    provider = (env.get("MAILER_PROVIDER") or "").strip().lower()
    post = http_post or default_http_post
    if provider == "console":
        return ConsoleMailer(console_sink)
    if provider == "smtp":
        return SmtpMailer(
            host=_require(env, "SMTP_HOST"),
            port=env.get("SMTP_PORT") or "587",
            username=(env.get("SMTP_USER") or "").strip(),
            password=env.get("SMTP_PASSWORD") or "",
            from_addr=_require(env, "MAIL_FROM"),
            tls=(env.get("SMTP_TLS") or "starttls").strip().lower(),
            smtp_factory=smtp_factory,
            smtp_ssl_factory=smtp_ssl_factory,
        )
    if provider == "resend":
        key = _require(env, "RESEND_API_KEY")
        sender = _require(env, "MAIL_FROM")
        return HttpMailer(
            "resend",
            "https://api.resend.com/emails",
            {"Authorization": "Bearer " + key, "Content-Type": "application/json", "User-Agent": "smoothsales-auth"},
            lambda to, subject, html, text: {
                "from": sender, "to": [to], "subject": subject, "html": html, "text": text,
            },
            post,
        )
    if provider in {"n8n_webhook", "n8n"}:
        url = _http_url(_require(env, "MAILER_WEBHOOK_URL"), "MAILER_WEBHOOK_URL")
        token = _require(env, "MAILER_WEBHOOK_TOKEN")
        if len(token) < 16:
            raise ValueError("MAILER_WEBHOOK_TOKEN must be at least 16 characters")
        return HttpMailer(
            "n8n_webhook",
            url,
            {"Authorization": "Bearer " + token, "Content-Type": "application/json", "User-Agent": "smoothsales-auth"},
            lambda to, subject, html, text: {"to": to, "subject": subject, "html": html, "text": text},
            post,
        )
    raise ValueError("MAILER_PROVIDER must be one of: console, smtp, resend, n8n_webhook")
