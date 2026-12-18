"""Slugs, emails, and token hashing. No I/O."""
import hashlib
import re
import secrets

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,40}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# First path segments that are never a tenant. `api` and `assets` are real
# dashboard URLs on a custom domain (`/api/data`, `/assets/...`).
RESERVED_SLUGS = frozenset({"auth", "internal", "healthz", "api", "assets"})


def normalize_slug(value):
    slug = (value or "").strip().lower()
    if not SLUG_RE.fullmatch(slug):
        raise ValueError("invalid client id")
    return slug


def normalize_email(value):
    email = (value or "").strip().lower()
    if (
        not email.isascii()
        or len(email) > 254
        or not EMAIL_RE.fullmatch(email)
        or ".." in email
    ):
        raise ValueError("invalid email")
    return email


def clean_org_name(value):
    raw = value or ""
    if any(c in raw for c in "\r\n\x00"):
        raise ValueError("invalid org name")
    name = " ".join(raw.split())
    if not name or len(name) > 80:
        raise ValueError("invalid org name")
    return name


# Lowercase FQDN: letter TLD, no scheme, path, port, or underscore.
HOST_RE = re.compile(
    r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$"
)
_LOOSE_HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?$")


def normalize_hostname(value):
    """Public dashboard hostname stored on an organization. Raises ValueError."""
    host = _strip_host(value)
    if not host or not HOST_RE.fullmatch(host):
        raise ValueError("invalid hostname")
    return host


def _strip_host(value):
    host = (value or "").strip().lower()
    if host.endswith("."):
        host = host[:-1]
    if not host or "://" in host or "/" in host or "\\" in host or "@" in host or " " in host:
        return ""
    if host.count(":") == 1:
        host, port = host.rsplit(":", 1)
        if not port.isdigit():
            return ""
    elif ":" in host:
        return ""
    return host


def request_host(headers):
    """Browser host with the port removed, for cookie-origin checks. '' if unusable."""
    headers = headers or {}
    raw = headers.get("x-forwarded-host") or headers.get("host") or ""
    host = _strip_host(raw.split(",")[0])
    if not host or ".." in host or not _LOOSE_HOST_RE.fullmatch(host):
        return ""
    return host


def public_host(headers):
    """Hostname that may match organizations.custom_domain, or ''."""
    host = request_host(headers)
    if not host or not HOST_RE.fullmatch(host):
        return ""
    return host


def new_token():
    """Opaque URL-safe token. Callers store only hash_token() of this."""
    return secrets.token_urlsafe(32)


def hash_token(raw):
    if not isinstance(raw, str) or not raw or len(raw) > 256:
        raise ValueError("invalid token")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def slug_from_next(next_path):
    """First path segment of a same-origin dashboard path, or None."""
    if not next_path or not isinstance(next_path, str):
        return None
    if not next_path.startswith("/") or next_path.startswith("//") or "\\" in next_path:
        return None
    if "://" in next_path or ".." in next_path:
        return None
    path = next_path.split("?", 1)[0].split("#", 1)[0]
    parts = [p for p in path.split("/") if p]
    if not parts:
        return None
    slug = parts[0].lower()
    if slug in RESERVED_SLUGS or not SLUG_RE.fullmatch(slug):
        return None
    return slug


def safe_next(uri, org_slug=None):
    """A path we are willing to put in a login redirect, never an absolute URL."""
    if isinstance(uri, str) and uri.startswith("/") and not uri.startswith("//"):
        if "\\" not in uri and ".." not in uri and "://" not in uri:
            if re.fullmatch(r"/[A-Za-z0-9_./?=&%~+-]*", uri):
                return uri
    if org_slug and SLUG_RE.fullmatch(org_slug) and org_slug not in RESERVED_SLUGS:
        return "/%s/" % org_slug
    return "/"
