"""Edge identity, session continuity and access control while a school is offline
(NEXA-M5-005, aligned with NEXA-ADR-0005).

Who is asking is decided inside the school, by the school's LMS and its Keycloak,
in a short-lived signed assertion (v1/identity/assertion.py). What the school node
lets that user do depends on whether it can reach core NEXA:

- online: the roles in the assertion are honoured, and recorded as this user's
  last roles confirmed while online;
- offline: teacher is honoured, even if new (the school's LMS may appoint a
  teacher while the school is cut off), and recorded as a provisional grant;
  admin-level roles are never honoured from an offline assertion, and withheld
  until the link is back. Every withheld or provisional role is recorded and
  reported to core on reconnection, so no privilege expands silently.

Offline capabilities are an allowlist (OFFLINE_PERMISSIONS): a user keeps only
the approved ones, whatever the token says. Privileged node operations (pull a
package now, requeue rejected records, revoke over HTTP) need the link to core
and an admin role confirmed online; offline they are refused, and the only path
is the node's own command line, run as root and recorded.

Revocations: a revocation names a subject or an email and a time. A credential
(assertion, chat session or token) issued before that time is refused; with
"until", new credentials are refused too until then. They come from two places:
the school (node command line, also sent to core through the outbox) and core
(pulled on every reconnection). The union is written to revocations.json, which
the school chat (v0) reads on every request; an unreadable file fails closed.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import contextmanager
from typing import Any, Callable, Optional

ADMIN_ROLES = {"school_admin", "admin", "platform_admin", "ai_engineer", "national_admin"}
# What a user may do on a school node while it is offline. Anything else is refused,
# whatever the user's roles say.
OFFLINE_PERMISSIONS = {
    "student": {"knowledge.query", "model.invoke", "agents.read"},
    "teacher": {"knowledge.query", "model.invoke", "model.list", "agents.read"},
}
PRIVILEGED_OPERATIONS = ("pull a package now", "requeue rejected outbox records", "revoke a user over HTTP")
ONLINE_WINDOW_S = 600

SCHEMA = """
CREATE TABLE IF NOT EXISTS subjects (
  sub TEXT PRIMARY KEY, confirmed_roles TEXT NOT NULL DEFAULT '[]', confirmed_at REAL,
  last_roles TEXT NOT NULL DEFAULT '[]', last_seen REAL, provisional TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS revocations (
  subject TEXT NOT NULL DEFAULT '', email TEXT NOT NULL DEFAULT '', not_before REAL NOT NULL,
  until REAL, reason TEXT, source TEXT NOT NULL, created_at REAL NOT NULL,
  PRIMARY KEY (subject, email, not_before, source)
);
CREATE TABLE IF NOT EXISTS audit (at REAL NOT NULL, event TEXT NOT NULL, detail TEXT NOT NULL);
"""


class Refused(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def permitted_offline(roles, permission: str) -> bool:
    return any(permission in OFFLINE_PERMISSIONS.get(r, set()) for r in roles)


class IdentityState:
    def __init__(self, home: str, enqueue: Optional[Callable[[str, dict], None]] = None,
                 clock: Callable[[], float] = time.time):
        self.home, self.clock = home, clock
        self.dir = os.path.join(home, "identity")
        os.makedirs(self.dir, exist_ok=True)
        # Traverse only for others: the school chat (another user) opens revocations.json by its path,
        # but cannot list the folder or read identity.sqlite (NEXA-M5-007 H5.2).
        os.chmod(self.dir, 0o711)
        self.path = os.path.join(self.dir, "identity.sqlite")
        self.revocations_file = os.path.join(self.dir, "revocations.json")
        self.enqueue = enqueue
        with self._db() as db:
            db.executescript(SCHEMA)
        if not os.path.exists(self.revocations_file):
            self.export()

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            yield db
        finally:
            db.close()

    def _event(self, event: str, **detail) -> None:
        with self._db() as db:
            db.execute("INSERT INTO audit VALUES (?,?,?)", (self.clock(), event, json.dumps(detail, sort_keys=True)))
        if self.enqueue:                               # reported to core (NEXA-M5-004); never learner content
            try:
                self.enqueue("identity_event", {"event": event, "at": int(self.clock()),
                                                **{k: v for k, v in detail.items() if k in ("sub", "roles", "withheld", "reason")}})
            except Exception:  # noqa: BLE001 - the local audit row is the record
                pass

    # ------------------------------------------------------------ admission

    def admit(self, claims: dict[str, Any], online: bool) -> tuple[list[str], list[str]]:
        """The roles this user gets on this node now, and notes on what was withheld or
        provisional. Raises Refused for a revoked user."""
        sub, email = str(claims["sub"]), str(claims.get("email") or "")
        why = self.revoked(sub, email, float(claims.get("iat") or 0))
        if why:
            self._event("refused_revoked", sub=sub, reason=why)
            raise Refused(401, f"access revoked: {why}")
        asked = [r for r in claims.get("roles", []) if isinstance(r, str)]
        now = self.clock()
        notes: list[str] = []
        with self._db() as db:
            row = db.execute("SELECT confirmed_roles, provisional FROM subjects WHERE sub=?", (sub,)).fetchone()
            confirmed = set(json.loads(row[0])) if row else set()
            provisional = set(json.loads(row[1])) if row else set()
        if online:
            roles = list(asked)
            with self._db() as db:
                db.execute("INSERT INTO subjects (sub, confirmed_roles, confirmed_at, last_roles, last_seen, provisional) "
                           "VALUES (?,?,?,?,?, '[]') ON CONFLICT(sub) DO UPDATE SET confirmed_roles=excluded.confirmed_roles, "
                           "confirmed_at=excluded.confirmed_at, last_roles=excluded.last_roles, last_seen=excluded.last_seen, "
                           "provisional='[]'", (sub, json.dumps(sorted(roles)), now, json.dumps(sorted(roles)), now))
            if provisional:
                self._event("provisional_confirmed", sub=sub, roles=sorted(provisional & set(roles)))
            return roles, notes
        withheld = sorted(set(asked) & ADMIN_ROLES)
        roles = [r for r in asked if r not in ADMIN_ROLES] or ["student"]
        if withheld:
            notes.append(f"withheld while offline: {', '.join(withheld)}")
            self._event("privilege_withheld", sub=sub, roles=roles, withheld=withheld)
        new = sorted(set(roles) - confirmed - {"student"})
        if new and not set(new) <= provisional:
            notes.append(f"provisional until reconnection: {', '.join(new)}")
            self._event("provisional_grant", sub=sub, roles=new)
            provisional |= set(new)
        with self._db() as db:
            db.execute("INSERT INTO subjects (sub, last_roles, last_seen, provisional) VALUES (?,?,?,?) "
                       "ON CONFLICT(sub) DO UPDATE SET last_roles=excluded.last_roles, last_seen=excluded.last_seen, "
                       "provisional=excluded.provisional", (sub, json.dumps(sorted(roles)), now, json.dumps(sorted(provisional))))
        return roles, notes

    # ------------------------------------------------------------ revocations

    def revoke(self, *, subject: str = "", email: str = "", reason: str, until: Optional[float] = None,
               source: str = "local") -> dict:
        if not (subject or email):
            raise ValueError("a subject or an email is required")
        rec = {"subject": subject, "email": email.lower(), "not_before": self.clock(), "until": until,
               "reason": reason[:200], "source": source}
        with self._db() as db:
            db.execute("INSERT OR IGNORE INTO revocations VALUES (?,?,?,?,?,?,?)",
                       (rec["subject"], rec["email"], rec["not_before"], until, rec["reason"], source, self.clock()))
        self.export()
        if source == "local" and self.enqueue:
            try:
                self.enqueue("revocation", {k: rec[k] for k in ("subject", "email", "not_before", "until", "reason")})
            except Exception:  # noqa: BLE001
                pass
        with self._db() as db:
            db.execute("INSERT INTO audit VALUES (?,?,?)", (self.clock(), "revoked", json.dumps(rec, sort_keys=True)))
        return rec

    def merge(self, revocations: list[dict], source: str = "core") -> int:
        """Add revocations from core (or a reconnecting peer). Revocations only accumulate:
        reconnection can add restrictions, never remove one silently."""
        n = 0
        with self._db() as db:
            for r in revocations or []:
                try:
                    nb = float(r["not_before"])
                except (KeyError, TypeError, ValueError):
                    continue
                if not (r.get("subject") or r.get("email")):
                    continue
                n += db.execute("INSERT OR IGNORE INTO revocations VALUES (?,?,?,?,?,?,?)",
                                (str(r.get("subject") or ""), str(r.get("email") or "").lower(), nb, r.get("until"),
                                 str(r.get("reason") or "revoked")[:200], source, self.clock())).rowcount
        if n:
            self.export()
        return n

    def all_revocations(self) -> list[dict]:
        with self._db() as db:
            return [dict(zip(("subject", "email", "not_before", "until", "reason", "source"), r)) for r in db.execute(
                "SELECT subject, email, not_before, until, reason, source FROM revocations ORDER BY not_before")]

    def revoked(self, sub: str, email: str, issued_at: float) -> Optional[str]:
        now = self.clock()
        for r in self.all_revocations():
            hit = (r["subject"] and r["subject"] == sub) or (r["email"] and r["email"] == (email or "").lower())
            if hit and (issued_at < r["not_before"] or (r["until"] and now < float(r["until"]))):
                return r["reason"] or "revoked"
        return None

    def export(self) -> None:
        """revocations.json for the school chat, written atomically, readable by its user."""
        data = {"generated_at": int(self.clock()), "revocations": self.all_revocations() if os.path.exists(self.path) else []}
        tmp = self.revocations_file + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(data, fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, self.revocations_file)

    # ------------------------------------------------------------ reconnection

    def reconcile(self, core_revocations: Optional[list[dict]]) -> dict:
        """On reconnection: take core's revocations (union, never fewer) and report what
        was granted provisionally or withheld while offline (already queued as events,
        delivered by the outbox). Provisional roles become confirmed only when the user
        next arrives with an online assertion."""
        added = self.merge(core_revocations or [], source="core") if core_revocations is not None else 0
        with self._db() as db:
            prov = db.execute("SELECT COUNT(*) FROM subjects WHERE provisional != '[]'").fetchone()[0]
        self._event("reconciled", reason=f"core revocations added {added}, provisional grants outstanding {prov}")
        return {"core_revocations_added": added, "provisional_outstanding": prov}

    def status(self, limit: int = 20) -> dict:
        with self._db() as db:
            prov = [dict(zip(("sub", "roles", "last_seen"), (s, json.loads(p), ls))) for s, p, ls in db.execute(
                "SELECT sub, provisional, last_seen FROM subjects WHERE provisional != '[]' ORDER BY last_seen DESC LIMIT ?",
                (limit,))]
            audit = [dict(zip(("at", "event", "detail"), (a, e, json.loads(d)))) for a, e, d in db.execute(
                "SELECT at, event, detail FROM audit ORDER BY at DESC LIMIT ?", (limit,))]
            users = db.execute("SELECT COUNT(*) FROM subjects").fetchone()[0]
        return {"users_seen": users, "provisional": prov, "revocations": self.all_revocations()[-limit:],
                "recent": audit, "offline_permissions": {k: sorted(v) for k, v in OFFLINE_PERMISSIONS.items()},
                "privileged_operations": list(PRIVILEGED_OPERATIONS)}


def privileged_check(roles, online: bool, confirmed_online: bool) -> None:
    """Privileged node operations: an admin role, honoured online, while the node can reach
    core. Raises Refused otherwise."""
    if not (ADMIN_ROLES & set(roles)):
        raise Refused(403, "Not permitted")
    if not online:
        raise Refused(503, "This operation needs the connection to core NEXA, which is down. "
                           "In an emergency use the node's command line (recorded).")
    if not confirmed_online:
        raise Refused(403, "Admin role not confirmed while online")
