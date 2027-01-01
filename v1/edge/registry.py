"""NEXA-M6-001: the national registry of NEXA school nodes and their lifecycle.

One record per managed node, kept at core beside the school packages
(NEXA_EDGE_PACKAGE_DIR/registry.sqlite):

- identity: a node id that is never reused (``nxn-`` + 12 hex), the school it serves and
  its host name. Only one live record may hold a (school, host name) pair; a replacement
  machine is a new record, and the old one is decommissioned;
- profile: platform role (core or mini), hardware profile, runtime profile;
- rollout: cohort (pilot, canary, stable, hold) and the capabilities approved for it;
- lifecycle: planned -> active -> suspended -> decommissioned;
- trust: from the enrolment (NEXA-M5-009) and the token revocations at core:
  pending, trusted, expiring, expired, revoked, decommissioned.

Versions, health and last-seen are not typed in: they come from the node's own health
records in the core inbox (NEXA-M5-008), so the registry cannot drift from what runs.
``status()`` joins the two and flags what an operator must look at: nodes never seen,
stale or offline, untrusted nodes that still report, nodes that report without being
registered, and nodes whose code differs from their cohort's target release.

Every change is an event in an append-only log. Each event carries the SHA-256 of the
previous one, so ``verify()`` shows the log has not been edited or cut. Onboarding and
offboarding (registered, enrolment code issued, enrolled, revoked, suspended,
decommissioned) are all events, with the operator who did them.

Data minimisation: the registry holds no learner data. Free-text fields refuse e-mail
addresses and phone numbers, and the status view carries states, versions and counts
only (the keys are listed in STATUS_KEYS and tested).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from typing import Any, Iterable, Optional

ROLES = ("mini", "core")
LIFECYCLE = ("planned", "active", "suspended", "decommissioned")
COHORTS = ("pilot", "canary", "stable", "hold")
HARDWARE = {
    "jetson-orin-nx-16gb": "NVIDIA Jetson Orin NX 16GB (T818) + 1TB SSD (NSOE pilot NEXA Mini)",
    "dgx-spark": "NVIDIA DGX Spark (NEXA Core, or a higher-capacity school edge)",
    "x86-gpu": "x86 server with an NVIDIA GPU",
    "other": "other hardware (describe it in the notes)",
}
RUNTIMES = ("edge-v1", "core-v1")
CAPABILITIES = ("chat", "curriculum_rag", "local_inference", "offline_identity", "store_and_forward",
                "lms_proxy", "remote_admin", "remote_update", "image_generation")
# Approved by default for a NEXA Mini: everything in the M5 edge contract. AI pictures need a
# decision per cohort (GPU memory, content review), so they are off until approved.
DEFAULT_CAPABILITIES = {"mini": [c for c in CAPABILITIES if c != "image_generation"],
                        "core": list(CAPABILITIES)}
EXPIRING_S = 14 * 86400
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}")
PHONE = re.compile(r"(?:\+?\d[\d\s-]{7,}\d)")

SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes (
  node_id TEXT PRIMARY KEY, school_id TEXT NOT NULL, hostname TEXT NOT NULL, school_name TEXT,
  region TEXT, role TEXT NOT NULL, hardware TEXT NOT NULL, runtime TEXT NOT NULL, cohort TEXT NOT NULL,
  capabilities TEXT NOT NULL, state TEXT NOT NULL, notes TEXT,
  enrolled_at REAL, token_expires_at REAL, revoked_at REAL,
  created_at REAL NOT NULL, updated_at REAL NOT NULL, decommissioned_at REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS nodes_live ON nodes (school_id, hostname) WHERE state != 'decommissioned';
CREATE TABLE IF NOT EXISTS cohorts (
  cohort TEXT PRIMARY KEY, target_release TEXT, updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, actor TEXT NOT NULL, event TEXT NOT NULL,
  node_id TEXT, school_id TEXT, detail TEXT NOT NULL, prev_hash TEXT NOT NULL, hash TEXT NOT NULL
);
"""

# What status() may say about a node: identity, profile, rollout, trust, versions, health.
STATUS_KEYS = {"node_id", "school_id", "school_name", "region", "hostname", "subject", "role", "hardware", "runtime",
               "cohort", "target_release", "capabilities", "state", "trust", "token_expires_at", "health",
               "last_seen", "age_s", "code", "chat", "package", "models", "disk_free_gb", "outbox_pending",
               "problems", "flags", "status"}
# Order an operator reads them in: the worst first.
STATUS_ORDER = ("untrusted", "unregistered", "offline", "stale", "never_seen", "attention", "drift", "ok",
                "planned", "suspended", "decommissioned")


class RegistryError(Exception):
    pass


def subject(school: str, hostname: str) -> str:
    return f"edge:{school}:{hostname}"


def _clean_text(field: str, value: Optional[str], limit: int = 200) -> Optional[str]:
    if value is None:
        return None
    value = str(value).strip()[:limit]
    if EMAIL.search(value) or PHONE.search(value):
        raise RegistryError(f"{field} may not contain an e-mail address or phone number (no personal data)")
    return value or None


def _name(field: str, value: str) -> str:
    if not NAME.match(value or ""):
        raise RegistryError(f"{field} must be a short name (letters, digits, - _ .)")
    return value


def _caps(values: Iterable[str]) -> list[str]:
    values = sorted(set(values))
    bad = [c for c in values if c not in CAPABILITIES]
    if bad:
        raise RegistryError(f"unknown capabilities: {', '.join(bad)} (known: {', '.join(CAPABILITIES)})")
    return values


def _canon(d: dict) -> str:
    return json.dumps(d, sort_keys=True, separators=(",", ":"))


class Registry:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with self._db() as db:
            db.executescript(SCHEMA)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    @classmethod
    def at(cls, package_dir: str) -> "Registry":
        return cls(os.path.join(package_dir, "registry.sqlite"))

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            yield db
        finally:
            db.close()

    # ---- the audit log ---------------------------------------------------------------------------

    def _event(self, db, actor: str, event: str, node_id: Optional[str], school_id: Optional[str],
               detail: dict, at: Optional[float] = None) -> None:
        at = time.time() if at is None else at
        row = db.execute("SELECT hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        prev = row[0] if row else "0" * 64
        body = {"at": round(at, 3), "actor": actor or "unknown", "event": event, "node_id": node_id,
                "school_id": school_id, "detail": detail, "prev_hash": prev}
        h = hashlib.sha256(_canon(body).encode()).hexdigest()
        db.execute("INSERT INTO events (at, actor, event, node_id, school_id, detail, prev_hash, hash) "
                   "VALUES (?,?,?,?,?,?,?,?)", (body["at"], body["actor"], event, node_id, school_id,
                                                _canon(detail), prev, h))

    def events(self, node_id: Optional[str] = None, school_id: Optional[str] = None, limit: int = 200) -> list[dict]:
        q, args = "SELECT * FROM events", []
        if node_id:
            q, args = q + " WHERE node_id=?", [node_id]
        elif school_id:
            q, args = q + " WHERE school_id=?", [school_id]
        with self._db() as db:
            rows = db.execute(q + " ORDER BY seq DESC LIMIT ?", args + [limit]).fetchall()
        return [dict(r, detail=json.loads(r["detail"])) for r in rows]

    def verify(self) -> dict[str, Any]:
        """Recompute the chain: every event's hash, and each one pointing at the one before."""
        prev, n = "0" * 64, 0
        with self._db() as db:
            for r in db.execute("SELECT * FROM events ORDER BY seq"):
                body = {"at": r["at"], "actor": r["actor"], "event": r["event"], "node_id": r["node_id"],
                        "school_id": r["school_id"], "detail": json.loads(r["detail"]), "prev_hash": r["prev_hash"]}
                if r["prev_hash"] != prev or hashlib.sha256(_canon(body).encode()).hexdigest() != r["hash"]:
                    return {"ok": False, "events": n, "broken_at": r["seq"]}
                prev, n = r["hash"], n + 1
        return {"ok": True, "events": n, "head": prev}

    # ---- records ---------------------------------------------------------------------------------

    def _row(self, r: Optional[sqlite3.Row]) -> Optional[dict]:
        if r is None:
            return None
        d = dict(r)
        d["capabilities"] = json.loads(d["capabilities"])
        d["subject"] = subject(d["school_id"], d["hostname"])
        return d

    def get(self, node_id: str) -> Optional[dict]:
        with self._db() as db:
            return self._row(db.execute("SELECT * FROM nodes WHERE node_id=?", (node_id,)).fetchone())

    def live(self, school_id: str, hostname: str) -> Optional[dict]:
        """The record that holds (school, host name) now; decommissioned records are history."""
        with self._db() as db:
            return self._row(db.execute("SELECT * FROM nodes WHERE school_id=? AND hostname=? AND "
                                        "state != 'decommissioned'", (school_id, hostname)).fetchone())

    def find(self, ref: str) -> dict:
        """A node by id, or by school/hostname."""
        if "/" in ref:
            school, host = ref.split("/", 1)
            n = self.live(school, host)
        else:
            n = self.get(ref)
        if not n:
            raise RegistryError(f"no registered node {ref!r}")
        return n

    def nodes(self, school_id: Optional[str] = None, include_decommissioned: bool = False) -> list[dict]:
        q, args = "SELECT * FROM nodes WHERE 1=1", []
        if school_id:
            q, args = q + " AND school_id=?", [school_id]
        if not include_decommissioned:
            q += " AND state != 'decommissioned'"
        with self._db() as db:
            return [self._row(r) for r in db.execute(q + " ORDER BY school_id, hostname, created_at", args)]

    def register(self, school_id: str, hostname: str, *, actor: str, role: str = "mini",
                 hardware: str = "jetson-orin-nx-16gb", runtime: Optional[str] = None, cohort: str = "pilot",
                 capabilities: Optional[Iterable[str]] = None, school_name: Optional[str] = None,
                 region: Optional[str] = None, notes: Optional[str] = None, state: str = "planned",
                 event: str = "registered") -> dict:
        _name("school", school_id)
        _name("hostname", hostname)
        if role not in ROLES:
            raise RegistryError(f"role must be one of {', '.join(ROLES)}")
        if hardware not in HARDWARE:
            raise RegistryError(f"hardware must be one of {', '.join(HARDWARE)}")
        runtime = runtime or ("core-v1" if role == "core" else "edge-v1")
        if runtime not in RUNTIMES:
            raise RegistryError(f"runtime must be one of {', '.join(RUNTIMES)}")
        if cohort not in COHORTS:
            raise RegistryError(f"cohort must be one of {', '.join(COHORTS)}")
        if state not in ("planned", "active"):
            raise RegistryError("a new node starts planned (or active when adopting a running one)")
        caps = _caps(DEFAULT_CAPABILITIES[role] if capabilities is None else capabilities)
        rec = {"school_name": _clean_text("school name", school_name, 120), "region": _clean_text("region", region, 80),
               "notes": _clean_text("notes", notes, 500)}
        now = time.time()
        node_id = "nxn-" + uuid.uuid4().hex[:12]
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                if db.execute("SELECT 1 FROM nodes WHERE school_id=? AND hostname=? AND state != 'decommissioned'",
                              (school_id, hostname)).fetchone():
                    raise RegistryError(f"{school_id}/{hostname} is already registered; decommission it first "
                                        "if this is a replacement machine")
                db.execute("INSERT INTO nodes (node_id, school_id, hostname, school_name, region, role, hardware, runtime, "
                           "cohort, capabilities, state, notes, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (node_id, school_id, hostname, rec["school_name"], rec["region"], role, hardware, runtime,
                            cohort, json.dumps(caps), state, rec["notes"], now, now))
                self._event(db, actor, event, node_id, school_id,
                            {"hostname": hostname, "role": role, "hardware": hardware, "runtime": runtime,
                             "cohort": cohort, "capabilities": caps, "state": state}, at=now)
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return self.get(node_id)

    def _change(self, node_id: str, actor: str, event: str, fields: dict, detail: Optional[dict] = None,
                allow_decommissioned: bool = False) -> dict:
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                cur = db.execute("SELECT * FROM nodes WHERE node_id=?", (node_id,)).fetchone()
                if not cur:
                    raise RegistryError(f"no registered node {node_id!r}")
                if cur["state"] == "decommissioned" and not allow_decommissioned:
                    raise RegistryError(f"{node_id} is decommissioned; register the replacement as a new node")
                fields = dict(fields, updated_at=time.time())
                db.execute(f"UPDATE nodes SET {', '.join(k + '=?' for k in fields)} WHERE node_id=?",
                           list(fields.values()) + [node_id])
                shown = {k: v for k, v in fields.items() if k != "updated_at"}
                if "capabilities" in shown:
                    shown["capabilities"] = json.loads(shown["capabilities"])
                self._event(db, actor, event, node_id, cur["school_id"],
                            dict(detail or {}, **{k: {"from": (json.loads(cur[k]) if k == "capabilities" else cur[k]),
                                                      "to": v} for k, v in shown.items()}))
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return self.get(node_id)

    def update(self, node_id: str, *, actor: str, cohort: Optional[str] = None, hardware: Optional[str] = None,
               runtime: Optional[str] = None, capabilities: Optional[Iterable[str]] = None,
               school_name: Optional[str] = None, region: Optional[str] = None, notes: Optional[str] = None,
               reason: str = "") -> dict:
        f: dict[str, Any] = {}
        if cohort is not None:
            if cohort not in COHORTS:
                raise RegistryError(f"cohort must be one of {', '.join(COHORTS)}")
            f["cohort"] = cohort
        if hardware is not None:
            if hardware not in HARDWARE:
                raise RegistryError(f"hardware must be one of {', '.join(HARDWARE)}")
            f["hardware"] = hardware
        if runtime is not None:
            if runtime not in RUNTIMES:
                raise RegistryError(f"runtime must be one of {', '.join(RUNTIMES)}")
            f["runtime"] = runtime
        if capabilities is not None:
            f["capabilities"] = json.dumps(_caps(capabilities))
        if school_name is not None:
            f["school_name"] = _clean_text("school name", school_name, 120)
        if region is not None:
            f["region"] = _clean_text("region", region, 80)
        if notes is not None:
            f["notes"] = _clean_text("notes", notes, 500)
        if not f:
            raise RegistryError("nothing to change")
        return self._change(node_id, actor, "updated", f, {"reason": _clean_text("reason", reason) or ""})

    def suspend(self, node_id: str, *, actor: str, reason: str) -> dict:
        """Take a node out of service for now (kept registered; its tokens stop working)."""
        return self._change(node_id, actor, "suspended", {"state": "suspended", "revoked_at": time.time()},
                            {"reason": _clean_text("reason", reason) or ""})

    def reactivate(self, node_id: str, *, actor: str, reason: str) -> dict:
        """Back from suspension. It needs a new enrolment code for a new token."""
        n = self.get(node_id)
        if not n or n["state"] != "suspended":
            raise RegistryError("only a suspended node can be reactivated")
        return self._change(node_id, actor, "reactivated", {"state": "planned"},
                            {"reason": _clean_text("reason", reason) or ""})

    def decommission(self, node_id: str, *, actor: str, reason: str) -> dict:
        """Offboard for good: tokens stop, the id is never reused, the host name is free for a new record."""
        n = self.get(node_id)
        if n and n["state"] == "decommissioned":
            raise RegistryError(f"{node_id} is already decommissioned")
        now = time.time()
        return self._change(node_id, actor, "decommissioned",
                            {"state": "decommissioned", "decommissioned_at": now, "revoked_at": now},
                            {"reason": _clean_text("reason", reason) or ""})

    def set_cohort_target(self, cohort: str, release: Optional[str], *, actor: str) -> None:
        """The code release a cohort should run; nodes running another one are flagged 'drift'."""
        if cohort not in COHORTS:
            raise RegistryError(f"cohort must be one of {', '.join(COHORTS)}")
        if release is not None and not re.match(r"^[A-Za-z0-9._-]{1,64}$", release):
            raise RegistryError("release must be a release name")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT target_release FROM cohorts WHERE cohort=?", (cohort,)).fetchone()
            db.execute("INSERT INTO cohorts VALUES (?,?,?) ON CONFLICT(cohort) DO UPDATE SET "
                       "target_release=excluded.target_release, updated_at=excluded.updated_at",
                       (cohort, release, time.time()))
            self._event(db, actor, "cohort_target", None, None,
                        {"cohort": cohort, "from": old[0] if old else None, "to": release})
            db.execute("COMMIT")

    def cohort_targets(self) -> dict[str, Optional[str]]:
        with self._db() as db:
            return {r[0]: r[1] for r in db.execute("SELECT cohort, target_release FROM cohorts")}

    # ---- onboarding hooks (called by enroll.py) --------------------------------------------------

    def on_code_issued(self, school_id: str, hostname: str, *, actor: str, expires_at: float) -> dict:
        n = self.live(school_id, hostname)
        if not n:
            raise RegistryError(f"{school_id}/{hostname} is not registered. Register it first:\n"
                                f"    edge.cli registry add --school {school_id} --node {hostname} "
                                "--hardware jetson-orin-nx-16gb --cohort pilot")
        if n["state"] == "suspended":
            raise RegistryError(f"{n['node_id']} is suspended; reactivate it first")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._event(db, actor, "enrol_code_issued", n["node_id"], school_id,
                        {"expires_at": round(expires_at)})
            db.execute("COMMIT")
        return n

    def on_enrolled(self, school_id: str, hostname: str, *, actor: str, at: float, token_expires_at: float) -> dict:
        n = self.live(school_id, hostname)
        if not n:
            raise RegistryError(f"{school_id}/{hostname} is not registered")
        if n["state"] == "suspended":
            raise RegistryError(f"{n['node_id']} is suspended")
        return self._change(n["node_id"], actor, "enrolled",
                            {"state": "active", "enrolled_at": at, "token_expires_at": token_expires_at,
                             "revoked_at": None})

    def on_revoked(self, school_id: str, hostname: str, *, actor: str, at: float) -> Optional[dict]:
        n = self.live(school_id, hostname)
        if not n:
            return None
        return self._change(n["node_id"], actor, "revoked", {"revoked_at": at})

    def adopt(self, school_id: str, hostname: str, *, actor: str, enrolled_at: Optional[float] = None,
              token_expires_at: Optional[float] = None, **profile) -> dict:
        """Register a node that was enrolled before the registry existed, as active."""
        n = self.register(school_id, hostname, actor=actor, state="active", event="adopted", **profile)
        if enrolled_at:
            with self._db() as db:
                db.execute("UPDATE nodes SET enrolled_at=?, token_expires_at=? WHERE node_id=?",
                           (enrolled_at, token_expires_at, n["node_id"]))
        return self.get(n["node_id"])

    # ---- trust and the national status view ------------------------------------------------------

    @staticmethod
    def trust(n: dict, now: Optional[float] = None, revoked_before: Optional[float] = None) -> str:
        now = time.time() if now is None else now
        if n["state"] == "decommissioned":
            return "decommissioned"
        revoked = max(n.get("revoked_at") or 0, revoked_before or 0)
        if revoked and (not n.get("enrolled_at") or revoked > n["enrolled_at"]):
            return "revoked"
        if not n.get("enrolled_at"):
            return "pending"
        exp = n.get("token_expires_at")
        if exp and exp <= now:
            return "expired"
        if exp and exp - now < EXPIRING_S:
            return "expiring"
        return "trusted"

    def status(self, health_rows: list[dict], school_id: Optional[str] = None, now: Optional[float] = None,
               revocations: Optional[dict[str, float]] = None) -> list[dict]:
        """Every registered node with its trust, versions and health, and every node that reports
        without being registered. ``health_rows`` is Inbox.fleet(); ``revocations`` is
        enroll.revocations() (subject -> tokens refused if issued before)."""
        now = time.time() if now is None else now
        revocations = revocations or {}
        targets = self.cohort_targets()
        by_subject: dict[str, dict] = {}
        for h in health_rows:
            # Inbox key: "<school>:<token subject>". A per-node token (M5-009) has the subject
            # edge:<school>:<host>; an older school-level token has only edge:<school>, so the host
            # comes from the health record itself.
            token_sub = str(h.get("node_id") or "").split(":", 1)[-1]
            parts = token_sub.split(":")
            school = h.get("school") or (parts[1] if len(parts) > 1 else "-")
            host = parts[2] if len(parts) > 2 and parts[0] == "edge" else (h.get("node") or "-")
            if school_id and school != school_id:
                continue
            h = dict(h, legacy_token=not (len(parts) > 2 and parts[0] == "edge"))
            by_subject[subject(school, host)] = h
        out = []
        every = self.nodes(school_id, include_decommissioned=True)
        for n in [n for n in every if n["state"] != "decommissioned"]:
            h = by_subject.pop(n["subject"], None)
            out.append(self._status_row(n, h, now, revocations.get(n["subject"]), targets.get(n["cohort"])))
        # A decommissioned node whose host name no live record holds, and which still reports.
        for n in sorted((n for n in every if n["state"] == "decommissioned"),
                        key=lambda n: -(n.get("decommissioned_at") or 0)):
            h = by_subject.pop(n["subject"], None)
            if h is not None:
                out.append(self._status_row(n, h, now, revocations.get(n["subject"]), targets.get(n["cohort"])))
        for sub, h in by_subject.items():                                  # reporting but not registered
            _, school, host = (sub.split(":", 2) + ["", ""])[:3]
            row = {k: None for k in STATUS_KEYS}
            row.update(_health_part(h, now))
            row.update({"school_id": school, "hostname": host, "subject": sub, "state": "unregistered",
                        "trust": "unknown", "capabilities": [], "flags": ["unregistered"], "status": "unregistered"})
            out.append(row)
        rank = {s: i for i, s in enumerate(STATUS_ORDER)}
        return sorted(out, key=lambda r: (rank.get(r["status"], 99), r["school_id"] or "", r["hostname"] or ""))

    def _status_row(self, n: dict, h: Optional[dict], now: float, revoked_before: Optional[float],
                    target: Optional[str]) -> dict:
        row = {k: n.get(k) for k in ("node_id", "school_id", "school_name", "region", "hostname", "subject", "role",
                                     "hardware", "runtime", "cohort", "capabilities", "state", "token_expires_at")}
        row["target_release"] = target
        row["trust"] = self.trust(n, now, revoked_before)
        row.update(_health_part(h, now) if h else {"health": None, "last_seen": None, "age_s": None, "code": None,
                                                   "chat": None, "package": None, "models": [], "disk_free_gb": None,
                                                   "outbox_pending": None, "problems": []})
        flags = []
        if n["state"] == "decommissioned":
            flags.append("decommissioned_but_reporting")
        if row["trust"] in ("revoked", "expired", "decommissioned") and h and h.get("state") != "offline":
            flags.append("untrusted")
        elif row["trust"] in ("revoked", "expired"):
            flags.append("trust_" + row["trust"])
        if row["trust"] == "expiring":
            flags.append("token_expiring")
        if n["state"] == "active" and not h:
            flags.append("never_seen")
        if h and row["health"] in ("stale", "offline", "attention"):
            flags.append(row["health"])
        if h and target and row["code"] and row["code"] != target:
            flags.append("drift")
        if h and h.get("legacy_token"):
            flags.append("legacy_token")           # a school-level token from before M5-009: re-enrol the node
        row["flags"] = flags
        if "untrusted" in flags or "decommissioned_but_reporting" in flags:
            status = "untrusted"
        elif n["state"] in ("planned", "suspended", "decommissioned"):
            status = n["state"]
        elif any(f.startswith("trust_") for f in flags):
            status = "untrusted"
        else:
            status = next((s for s in ("offline", "stale", "never_seen", "attention", "drift") if s in flags), "ok")
        row["status"] = status
        return row


def _health_part(h: dict, now: float) -> dict:
    """Only states, versions and counts from a fleet row (NEXA-M5-008) — never the full record."""
    received = h.get("received_at")
    return {"health": h.get("state"), "last_seen": received, "age_s": h.get("age_s") if h.get("age_s") is not None
            else (int(now - received) if received else None), "code": h.get("code"), "chat": h.get("chat"),
            "package": h.get("package"), "models": list(h.get("models") or []), "disk_free_gb": h.get("disk_free_gb"),
            "outbox_pending": h.get("outbox_pending"), "problems": list(h.get("problems") or [])}


def summary(rows: list[dict]) -> dict[str, Any]:
    """Counts for a national dashboard."""
    out: dict[str, Any] = {"nodes": len(rows), "by_status": {}, "by_trust": {}, "by_cohort": {}, "schools": set()}
    for r in rows:
        for key, field in (("by_status", "status"), ("by_trust", "trust"), ("by_cohort", "cohort")):
            v = r.get(field) or "-"
            out[key][v] = out[key].get(v, 0) + 1
        if r.get("school_id"):
            out["schools"].add(r["school_id"])
    out["schools"] = len(out["schools"])
    out["needs_attention"] = sum(1 for r in rows if r["status"] not in ("ok", "planned", "suspended", "decommissioned"))
    return out
