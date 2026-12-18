"""Organization, user, magic-link, and session storage.

MemoryStore is the test double and speaks the same operations as PostgresStore.
Raw tokens are never stored: callers pass SHA-256 hex digests.
"""
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone


class OwnerLocked(Exception):
    """Refusing to change an owner's role through an invite."""


@dataclass
class Org:
    id: str
    slug: str
    name: str
    custom_domain: str | None = None


@dataclass
class User:
    id: str
    org_id: str
    email: str
    role: str
    created_at: datetime


@dataclass
class SessionView:
    user: User
    org: Org
    expires_at: datetime


def _as_utc(value):
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class MemoryStore:
    def __init__(self, now):
        self._now = now
        self._lock = threading.Lock()
        self.orgs = {}
        self.users = {}
        self.by_slug = {}
        self.by_domain = {}
        self.by_email = {}
        self.links = {}
        self.sessions = {}

    def wait_until_ready(self):
        return None

    def ensure_owner(self, slug, name, email, custom_domain=None):
        """custom_domain None leaves an existing hostname unchanged. '' clears it."""
        with self._lock:
            org = self._org_by_slug(slug)
            if org is None:
                org = Org(id=str(uuid.uuid4()), slug=slug, name=name)
                self.orgs[org.id] = org
                self.by_slug[slug] = org.id
            else:
                org.name = name
            if custom_domain is not None:
                self._assign_domain(org, custom_domain or None)
            user = self._user_by_email(org.id, email)
            created = user is None
            if created:
                user = self._add_user(org.id, email, "owner")
            return org, user, created

    def get_org_by_slug(self, slug):
        with self._lock:
            return self._org_by_slug(slug)

    def get_org_by_domain(self, domain):
        with self._lock:
            org_id = self.by_domain.get(domain)
            return self.orgs.get(org_id) if org_id else None

    def peek_magic_link(self, token_hash):
        """Org for a still-valid link, without consuming it."""
        if len(token_hash) != 64:
            return None
        with self._lock:
            row = self.links.get(token_hash)
            now = _as_utc(self._now())
            if not row or row["used_at"] is not None or row["expires_at"] <= now:
                return None
            return self.orgs.get(row["org_id"])

    def get_user_by_email(self, org_id, email):
        with self._lock:
            return self._user_by_email(org_id, email)

    def list_members(self, org_id):
        order = {"owner": 0, "admin": 1, "member": 2}
        with self._lock:
            rows = [u for u in self.users.values() if u.org_id == org_id]
        rows.sort(key=lambda u: (order.get(u.role, 9), u.email))
        return rows

    def upsert_member(self, org_id, email, role):
        if role not in {"admin", "member"}:
            raise ValueError("invalid role")
        with self._lock:
            if org_id not in self.orgs:
                raise ValueError("unknown org")
            existing = self._user_by_email(org_id, email)
            if existing and existing.role == "owner":
                raise OwnerLocked()
            if existing:
                existing.role = role
                return existing
            return self._add_user(org_id, email, role)

    def create_magic_link(self, user_id, org_id, purpose, token_hash, expires_at):
        if purpose not in {"login", "invite"}:
            raise ValueError("invalid purpose")
        if len(token_hash) != 64:
            raise ValueError("token hash")
        with self._lock:
            user = self.users.get(user_id)
            if not user or user.org_id != org_id:
                raise ValueError("unknown user")
            self.links[token_hash] = {
                "user_id": user_id,
                "org_id": org_id,
                "purpose": purpose,
                "expires_at": _as_utc(expires_at),
                "used_at": None,
            }

    def redeem(self, token_hash, session_hash, session_expires):
        """Mark the magic link used and insert a session, or do neither."""
        if len(token_hash) != 64 or len(session_hash) != 64:
            return None
        with self._lock:
            row = self.links.get(token_hash)
            now = _as_utc(self._now())
            if not row or row["used_at"] is not None or row["expires_at"] <= now:
                return None
            user = self.users.get(row["user_id"])
            org = self.orgs.get(row["org_id"])
            if not user or not org or user.org_id != org.id:
                return None
            row["used_at"] = now
            expires = _as_utc(session_expires)
            self.sessions[session_hash] = {
                "user_id": user.id,
                "org_id": org.id,
                "expires_at": expires,
                "revoked_at": None,
            }
            return SessionView(user=user, org=org, expires_at=expires)

    def get_session(self, token_hash):
        with self._lock:
            row = self.sessions.get(token_hash)
            if not row or row["revoked_at"] is not None:
                return None
            if row["expires_at"] <= _as_utc(self._now()):
                return None
            user = self.users.get(row["user_id"])
            org = self.orgs.get(row["org_id"])
            if not user or not org or user.org_id != org.id or row["org_id"] != org.id:
                return None
            return SessionView(user=user, org=org, expires_at=row["expires_at"])

    def revoke_session(self, token_hash):
        with self._lock:
            row = self.sessions.get(token_hash)
            if row and row["revoked_at"] is None:
                row["revoked_at"] = _as_utc(self._now())

    def _assign_domain(self, org, domain):
        if org.custom_domain == domain:
            return
        if domain:
            other = self.by_domain.get(domain)
            if other and other != org.id:
                raise ValueError("custom domain already in use")
        if org.custom_domain:
            self.by_domain.pop(org.custom_domain, None)
        org.custom_domain = domain
        if domain:
            self.by_domain[domain] = org.id

    def _org_by_slug(self, slug):
        org_id = self.by_slug.get(slug)
        return self.orgs.get(org_id) if org_id else None

    def _user_by_email(self, org_id, email):
        user_id = self.by_email.get((org_id, email))
        return self.users.get(user_id) if user_id else None

    def _add_user(self, org_id, email, role):
        user = User(
            id=str(uuid.uuid4()),
            org_id=org_id,
            email=email,
            role=role,
            created_at=_as_utc(self._now()),
        )
        self.users[user.id] = user
        self.by_email[(org_id, email)] = user.id
        return user


class PostgresStore:
    def __init__(self, conninfo=None, connect_kwargs=None):
        self._conninfo = conninfo
        self._kwargs = connect_kwargs or {}
        self._conn = None
        self._lock = threading.Lock()

    def wait_until_ready(self, attempts=30, pause=1.0):
        import time
        last = None
        for _ in range(attempts):
            try:
                self._with_conn(lambda conn: conn.execute("SELECT 1"))
                return
            except Exception as exc:  # noqa: BLE001 - startup retries any driver error
                last = exc
                self._close()
                time.sleep(pause)
        raise SystemExit("auth database is not ready: %s" % type(last).__name__)

    def ensure_owner(self, slug, name, email, custom_domain=None):
        """custom_domain None leaves an existing hostname unchanged."""
        def run(conn):
            org = conn.execute(
                """
                INSERT INTO organizations (slug, name, custom_domain)
                VALUES (%s, %s, %s)
                ON CONFLICT (slug) DO UPDATE SET
                  name = EXCLUDED.name,
                  custom_domain = CASE
                    WHEN %s::text IS NULL THEN organizations.custom_domain
                    ELSE EXCLUDED.custom_domain
                  END
                RETURNING id, slug, name, custom_domain
                """,
                (slug, name, custom_domain, custom_domain),
            ).fetchone()
            existing = conn.execute(
                "SELECT id, org_id, email, role, created_at FROM users WHERE org_id = %s AND email = %s",
                (org["id"], email),
            ).fetchone()
            created = existing is None
            if created:
                existing = conn.execute(
                    """
                    INSERT INTO users (org_id, email, role) VALUES (%s, %s, 'owner')
                    RETURNING id, org_id, email, role, created_at
                    """,
                    (org["id"], email),
                ).fetchone()
            return _org(org), _user(existing), created
        try:
            return self._with_conn(run)
        except Exception as exc:
            if _domain_taken(exc):
                raise ValueError("custom domain already in use") from exc
            raise

    def get_org_by_slug(self, slug):
        def run(conn):
            row = conn.execute(
                "SELECT id, slug, name, custom_domain FROM organizations WHERE slug = %s",
                (slug,),
            ).fetchone()
            return _org(row) if row else None
        return self._with_conn(run)

    def get_org_by_domain(self, domain):
        def run(conn):
            row = conn.execute(
                "SELECT id, slug, name, custom_domain FROM organizations WHERE custom_domain = %s",
                (domain,),
            ).fetchone()
            return _org(row) if row else None
        return self._with_conn(run)

    def peek_magic_link(self, token_hash):
        if len(token_hash) != 64:
            return None

        def run(conn):
            row = conn.execute(
                """
                SELECT o.id, o.slug, o.name, o.custom_domain
                FROM magic_link_tokens t
                JOIN organizations o ON o.id = t.org_id
                WHERE t.token_hash = %s
                  AND t.used_at IS NULL
                  AND t.expires_at > now()
                """,
                (token_hash,),
            ).fetchone()
            return _org(row) if row else None
        return self._with_conn(run)

    def get_user_by_email(self, org_id, email):
        def run(conn):
            row = conn.execute(
                "SELECT id, org_id, email, role, created_at FROM users WHERE org_id = %s AND email = %s",
                (org_id, email),
            ).fetchone()
            return _user(row) if row else None
        return self._with_conn(run)

    def list_members(self, org_id):
        def run(conn):
            rows = conn.execute(
                """
                SELECT id, org_id, email, role, created_at FROM users
                WHERE org_id = %s
                ORDER BY CASE role WHEN 'owner' THEN 0 WHEN 'admin' THEN 1 ELSE 2 END, email
                """,
                (org_id,),
            ).fetchall()
            return [_user(r) for r in rows]
        return self._with_conn(run)

    def upsert_member(self, org_id, email, role):
        if role not in {"admin", "member"}:
            raise ValueError("invalid role")

        def run(conn):
            row = conn.execute(
                """
                INSERT INTO users (org_id, email, role) VALUES (%s, %s, %s)
                ON CONFLICT (org_id, email) DO UPDATE
                  SET role = EXCLUDED.role
                  WHERE users.role <> 'owner'
                RETURNING id, org_id, email, role, created_at
                """,
                (org_id, email, role),
            ).fetchone()
            if row:
                return _user(row)
            raise OwnerLocked()
        return self._with_conn(run)

    def create_magic_link(self, user_id, org_id, purpose, token_hash, expires_at):
        if purpose not in {"login", "invite"}:
            raise ValueError("invalid purpose")

        def run(conn):
            cur = conn.execute(
                """
                INSERT INTO magic_link_tokens (token_hash, user_id, org_id, purpose, expires_at)
                SELECT %s, u.id, u.org_id, %s, %s
                FROM users u
                WHERE u.id = %s AND u.org_id = %s
                """,
                (token_hash, purpose, expires_at, user_id, org_id),
            )
            if cur.rowcount != 1:
                raise ValueError("unknown user")
        return self._with_conn(run)

    def redeem(self, token_hash, session_hash, session_expires):
        def run(conn):
            row = conn.execute(
                """
                UPDATE magic_link_tokens
                   SET used_at = now()
                 WHERE token_hash = %s
                   AND used_at IS NULL
                   AND expires_at > now()
                RETURNING user_id, org_id, purpose
                """,
                (token_hash,),
            ).fetchone()
            if not row:
                return None
            user = conn.execute(
                """
                SELECT u.id, u.org_id, u.email, u.role, u.created_at,
                       o.id AS oid, o.slug, o.name, o.custom_domain
                FROM users u
                JOIN organizations o ON o.id = u.org_id
                WHERE u.id = %s AND u.org_id = %s AND o.id = %s
                """,
                (row["user_id"], row["org_id"], row["org_id"]),
            ).fetchone()
            if not user:
                raise RuntimeError("magic link without a user")
            conn.execute(
                """
                INSERT INTO sessions (token_hash, user_id, org_id, expires_at)
                VALUES (%s, %s, %s, %s)
                """,
                (session_hash, user["id"], user["org_id"], session_expires),
            )
            return SessionView(
                user=_user(user),
                org=_org(user, "oid"),
                expires_at=_as_utc(session_expires),
            )
        return self._with_conn(run)

    def get_session(self, token_hash):
        def run(conn):
            row = conn.execute(
                """
                SELECT u.id, u.org_id, u.email, u.role, u.created_at,
                       o.id AS oid, o.slug, o.name, o.custom_domain, s.expires_at
                FROM sessions s
                JOIN users u ON u.id = s.user_id
                JOIN organizations o ON o.id = s.org_id
                WHERE s.token_hash = %s
                  AND s.revoked_at IS NULL
                  AND s.expires_at > now()
                  AND u.org_id = s.org_id
                  AND o.id = s.org_id
                """,
                (token_hash,),
            ).fetchone()
            if not row:
                return None
            return SessionView(
                user=_user(row),
                org=_org(row, "oid"),
                expires_at=_as_utc(row["expires_at"]),
            )
        return self._with_conn(run)

    def revoke_session(self, token_hash):
        def run(conn):
            conn.execute(
                """
                UPDATE sessions SET revoked_at = now()
                WHERE token_hash = %s AND revoked_at IS NULL
                """,
                (token_hash,),
            )
        return self._with_conn(run)

    def _connect(self):
        psycopg, dict_row = _driver()
        kwargs = dict(self._kwargs)
        kwargs.setdefault("connect_timeout", 5)
        if self._conninfo:
            self._conn = psycopg.connect(self._conninfo, autocommit=False, row_factory=dict_row, **kwargs)
        else:
            self._conn = psycopg.connect(autocommit=False, row_factory=dict_row, **kwargs)
        self._conn.execute("SET statement_timeout = '5s'")
        self._conn.execute("SET search_path = public")

    def _close(self):
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
        self._conn = None

    def _with_conn(self, fn):
        psycopg, _ = _driver()
        with self._lock:
            for attempt in (1, 2):
                try:
                    if self._conn is None or self._conn.closed:
                        self._connect()
                    result = fn(self._conn)
                    self._conn.commit()
                    return result
                except psycopg.OperationalError:
                    self._close()
                    if attempt == 2:
                        raise
                except Exception:
                    if self._conn is not None and not self._conn.closed:
                        try:
                            self._conn.rollback()
                        except Exception:
                            self._close()
                    raise


def _driver():
    import psycopg
    from psycopg.rows import dict_row
    return psycopg, dict_row


def _org(row, id_key="id"):
    return Org(
        id=str(row[id_key]),
        slug=row["slug"],
        name=row["name"],
        custom_domain=row.get("custom_domain"),
    )


def _domain_taken(exc):
    if getattr(exc, "sqlstate", None) != "23505" and type(exc).__name__ != "UniqueViolation":
        return False
    diag = getattr(exc, "diag", None)
    name = getattr(diag, "constraint_name", "") if diag else ""
    if name:
        return name == "organizations_custom_domain_idx"
    return "custom_domain" in str(exc)


def _user(row):
    return User(
        id=str(row["id"]),
        org_id=str(row["org_id"]),
        email=row["email"],
        role=row["role"],
        created_at=_as_utc(row["created_at"]),
    )
