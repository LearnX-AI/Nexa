"""Core NEXA's inbox for school servers' outboxes (NEXA-M5-004).

Receives batches from school servers (outbox.py) and commits each record
exactly once, in order, per (node, epoch, stream):

- a record whose id was already received is a duplicate: acknowledged again
  with its original outcome, never applied twice;
- the next sequence number is committed (or committed as rejected, with the
  reason, when its kind or content is invalid), and the stream moves on;
- a record ahead of the next expected sequence number is answered
  out_of_order and not stored: the school server still holds the missing ones
  and sends them first;
- a sequence number already committed under another id is a conflict and is
  rejected (a school server's outbox can only produce this if it was copied or
  tampered with; a rebuilt one has a new epoch).

Commitment is one SQLite transaction per record (the record and the stream's
new position together), so a crash on the core loses nothing it acknowledged
and acknowledges nothing it did not store.

Kinds accepted (anything else is committed as rejected):
- report: counts only (version, answers, routes, statuses, cache_hits, sync, period);
- sync_event: a school server's package events (installed, refused, offline, ...);
- probe: a synthetic record used by the reconnection check (outbox_check.sh);
- identity_event: a school node's identity decisions taken offline (NEXA-M5-005): roles
  withheld, provisional grants, refused revoked users (pseudonymous subject only);
- revocation: a revocation made at the school, kept here and given back on reconnection.

Data minimisation is enforced here as well: unknown fields of a report are
dropped, a sync event carries no learner data, and payloads are size-limited.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import contextmanager
from typing import Any, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS inbox (
  node TEXT NOT NULL, epoch TEXT NOT NULL, stream TEXT NOT NULL, seq INTEGER NOT NULL,
  id TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL, detail TEXT,
  school_id TEXT, received_at REAL NOT NULL,
  PRIMARY KEY (node, epoch, stream, seq)
);
CREATE UNIQUE INDEX IF NOT EXISTS inbox_id ON inbox (node, id);
CREATE TABLE IF NOT EXISTS inbox_streams (
  node TEXT NOT NULL, epoch TEXT NOT NULL, stream TEXT NOT NULL, committed INTEGER NOT NULL,
  school_id TEXT, updated_at REAL NOT NULL,
  PRIMARY KEY (node, epoch, stream)
);
"""

MAX_ITEMS = 500
MAX_PAYLOAD = 64 * 1024
REPORT_KEYS = {"version", "answers", "routes", "cache_hits", "statuses", "sync", "period", "outbox"}
SYNC_EVENT_KEYS = {"at", "event", "version", "kind", "from", "sources", "chunks", "withdrawn", "vectors",
                   "reembedded", "probe_cosine", "bundle", "reason", "serving", "to", "bytes", "from_byte"}


IDENTITY_EVENTS = {"privilege_withheld", "provisional_grant", "provisional_confirmed", "refused_revoked", "reconciled"}


class Rejected(Exception):
    pass


def validate(kind: str, payload: Any) -> Any:
    """The stored form of a record, or Rejected with the reason."""
    if not isinstance(payload, dict):
        raise Rejected("payload must be an object")
    if len(json.dumps(payload)) > MAX_PAYLOAD:
        raise Rejected("payload too large")
    if kind == "report":
        return {k: v for k, v in payload.items() if k in REPORT_KEYS}
    if kind == "sync_event":
        if not isinstance(payload.get("event"), str):
            raise Rejected("sync_event needs an event name")
        return {k: v for k, v in payload.items() if k in SYNC_EVENT_KEYS}
    if kind == "identity_event":
        if payload.get("event") not in IDENTITY_EVENTS:
            raise Rejected("unknown identity event")
        return {k: v for k, v in payload.items() if k in {"event", "at", "sub", "roles", "withheld", "reason"}}
    if kind == "revocation":
        if not (payload.get("subject") or payload.get("email")) or not isinstance(payload.get("not_before"), (int, float)):
            raise Rejected("a revocation needs a subject or an email, and not_before")
        return {k: v for k, v in payload.items() if k in {"subject", "email", "not_before", "until", "reason"}}
    if kind == "node_health":
        # NEXA-M5-008: state, versions and counts only; never anything that identifies a person.
        from .health import KEYS as HEALTH_KEYS
        if payload.get("schema") != "nexa.node-health/1":
            raise Rejected("node_health needs schema nexa.node-health/1")
        kept = {k: v for k, v in payload.items() if k in HEALTH_KEYS}
        if "@" in json.dumps(kept):
            raise Rejected("node_health may not contain an email address")
        return kept
    if kind == "admin_result":
        # NEXA-M5-008: what happened to an operator command on a node.
        keep = {"schema", "id", "action", "school", "node", "signer", "issued_by", "at", "status", "detail",
                "duration_s", "release", "summary"}
        if payload.get("status") not in ("ok", "failed", "refused"):
            raise Rejected("admin_result needs status ok, failed or refused")
        return {k: v for k, v in payload.items() if k in keep}
    if kind == "node_profile":
        # NEXA-M5-009: configuration without secrets.
        from .profile import KEYS as PROFILE_KEYS, SCHEMA as PROFILE_SCHEMA, contains_secret
        if payload.get("schema") != PROFILE_SCHEMA:
            raise Rejected("node_profile needs schema " + PROFILE_SCHEMA)
        kept = {k: v for k, v in payload.items() if k in PROFILE_KEYS}
        if contains_secret({k: v for k, v in kept.items() if k != "models"}):
            raise Rejected("node_profile may not contain anything that looks like a secret")
        return kept
    if kind == "probe":
        if set(payload) - {"n", "run", "at"}:
            raise Rejected("probe carries only n, run and at")
        return payload
    raise Rejected(f"unknown kind {kind!r}")


class Inbox:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with self._db() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            yield db
        finally:
            db.close()

    def receive(self, node: str, school_id: Optional[str], epoch: str, items: list[dict]) -> dict[str, Any]:
        if not epoch or not isinstance(items, list):
            raise ValueError("epoch and items are required")
        if len(items) > MAX_ITEMS:
            raise ValueError(f"at most {MAX_ITEMS} records per batch")
        results = []
        with self._db() as db:
            for it in sorted(items, key=lambda x: (str(x.get("stream")), int(x.get("seq") or 0))):
                results.append(self._one(db, node, school_id, epoch, it))
            committed = {s: c for s, c in db.execute(
                "SELECT stream, committed FROM inbox_streams WHERE node=? AND epoch=?", (node, epoch))}
        return {"results": results, "committed": committed}

    def _one(self, db, node: str, school_id: Optional[str], epoch: str, it: dict) -> dict:
        rid, stream, kind = str(it.get("id") or ""), str(it.get("stream") or ""), str(it.get("kind") or "")
        try:
            seq = int(it.get("seq"))
        except (TypeError, ValueError):
            return {"id": rid, "status": "rejected", "detail": "seq must be an integer"}
        if not rid or not stream:
            return {"id": rid, "status": "rejected", "detail": "id and stream are required"}
        db.execute("BEGIN IMMEDIATE")
        try:
            prev = db.execute("SELECT status, detail FROM inbox WHERE node=? AND id=?", (node, rid)).fetchone()
            if prev:
                db.execute("COMMIT")
                return {"id": rid, "status": "duplicate" if prev[0] == "committed" else "rejected", "detail": prev[1]}
            row = db.execute("SELECT committed FROM inbox_streams WHERE node=? AND epoch=? AND stream=?",
                             (node, epoch, stream)).fetchone()
            committed = row[0] if row else 0
            if seq <= committed:
                db.execute("COMMIT")
                return {"id": rid, "status": "rejected",
                        "detail": f"sequence {seq} of stream {stream} was already committed under another record"}
            if seq != committed + 1:
                db.execute("COMMIT")
                return {"id": rid, "status": "out_of_order", "detail": f"expected sequence {committed + 1}"}
            try:
                stored, status, detail = validate(kind, it.get("payload")), "committed", None
            except Rejected as exc:
                stored, status, detail = {}, "rejected", str(exc)   # the reason is kept, the content is not
            db.execute("INSERT INTO inbox VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (node, epoch, stream, seq, rid, kind, json.dumps(stored, sort_keys=True)[:MAX_PAYLOAD * 2],
                        status, detail, school_id, time.time()))
            db.execute("INSERT INTO inbox_streams VALUES (?,?,?,?,?,?) ON CONFLICT(node, epoch, stream) DO UPDATE "
                       "SET committed=excluded.committed, updated_at=excluded.updated_at",
                       (node, epoch, stream, seq, school_id, time.time()))
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
        return {"id": rid, "status": status, "detail": detail}

    def status(self, school_id: Optional[str] = None) -> dict[str, Any]:
        where, args = ("WHERE school_id=?", [school_id]) if school_id else ("", [])
        with self._db() as db:
            streams = [dict(zip(("node", "epoch", "stream", "committed", "school_id", "updated_at"), r)) for r in db.execute(
                f"SELECT node, epoch, stream, committed, school_id, updated_at FROM inbox_streams {where} "
                "ORDER BY school_id, node, stream", args)]
            counts = {f"{s}/{k}/{st}": n for s, k, st, n in db.execute(
                f"SELECT COALESCE(school_id,'-'), kind, status, COUNT(*) FROM inbox {where} GROUP BY 1,2,3", args)}
            rejected = [dict(zip(("school_id", "stream", "seq", "kind", "detail"), r)) for r in db.execute(
                f"SELECT school_id, stream, seq, kind, detail FROM inbox {where} {'AND' if where else 'WHERE'} "
                "status='rejected' ORDER BY received_at DESC LIMIT 20", args)]
        for s in streams:
            s["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(s["updated_at"]))
        return {"streams": streams, "records": counts, "recent_rejections": rejected}

    def revocations_for(self, school_id: str) -> list[dict]:
        """Revocations a school's node sent (kind 'revocation'), to give back to that school's
        nodes on reconnection, so a rebuilt node does not forget them."""
        with self._db() as db:
            return [json.loads(p) for (p,) in db.execute(
                "SELECT payload FROM inbox WHERE school_id=? AND kind='revocation' AND status='committed' "
                "ORDER BY received_at", (school_id,))]

    def verify(self, epoch: str) -> dict[str, Any]:
        """For one school server's epoch: per stream, whether the committed records are exactly
        sequence 1..committed, each once (no gap, no duplicate)."""
        out = {}
        with self._db() as db:
            for node, stream, committed, school in db.execute(
                    "SELECT node, stream, committed, school_id FROM inbox_streams WHERE epoch=?", (epoch,)):
                rows, ids, lo, hi, rej = db.execute(
                    "SELECT COUNT(*), COUNT(DISTINCT id), MIN(seq), MAX(seq), SUM(status='rejected') FROM inbox "
                    "WHERE node=? AND epoch=? AND stream=?", (node, epoch, stream)).fetchone()
                out[stream] = {"school_id": school, "node": node, "committed": committed, "rows": rows,
                               "distinct_ids": ids, "rejected": rej or 0,
                               "exactly_once_in_order": rows == ids == committed and lo == 1 and hi == committed}
        return out

    def fleet(self, school_id: Optional[str] = None, now: Optional[float] = None) -> list[dict]:
        """The latest health record of each school node (NEXA-M5-008), newest first."""
        from .health import summarise
        now = now or time.time()
        where, args = ("AND school_id=?", [school_id]) if school_id else ("", [])
        with self._db() as db:
            rows = db.execute(
                "SELECT i.node, i.school_id, i.payload, i.received_at FROM inbox i JOIN ("
                " SELECT node, MAX(received_at) r FROM inbox WHERE kind='node_health' AND status='committed' "
                f" {where} GROUP BY node) m ON i.node=m.node AND i.received_at=m.r "
                f"WHERE i.kind='node_health' AND i.status='committed' {where.replace('school_id', 'i.school_id')}",
                args + args).fetchall()
        out = []
        for node, school, payload, received in rows:
            h = json.loads(payload)
            row = summarise(h, now - received)
            row.update({"node_id": node, "school": school or row.get("school"), "received_at": received, "health": h})
            out.append(row)
        return sorted(out, key=lambda r: ({"offline": 0, "stale": 1, "attention": 2, "ok": 3}[r["state"]], r["school"] or ""))

    def profile(self, school_id: str, node: Optional[str] = None) -> Optional[dict]:
        """The latest configuration profile of a school's node (NEXA-M5-009)."""
        q = ("SELECT node, payload, received_at FROM inbox WHERE kind='node_profile' AND status='committed' "
             "AND school_id=?" + (" AND json_extract(payload, '$.node')=?" if node else "") + " ORDER BY received_at DESC LIMIT 1")
        with self._db() as db:
            r = db.execute(q, [school_id] + ([node] if node else [])).fetchone()
        return dict(json.loads(r[1]), node_id=r[0], received_at=r[2]) if r else None

    def admin_results(self, school_id: Optional[str] = None, limit: int = 50) -> list[dict]:
        """Operator command results reported by nodes (NEXA-M5-008), newest first."""
        where, args = ("AND school_id=?", [school_id]) if school_id else ("", [])
        with self._db() as db:
            return [dict(json.loads(p), node_id=n, received_at=r) for n, p, r in db.execute(
                f"SELECT node, payload, received_at FROM inbox WHERE kind='admin_result' AND status='committed' {where} "
                "ORDER BY received_at DESC LIMIT ?", args + [limit])]

    def records(self, node: str, epoch: str, stream: str) -> list[dict]:
        with self._db() as db:
            return [dict(zip(("seq", "id", "kind", "status", "payload"), (s, i, k, st, json.loads(p)))) for s, i, k, st, p in
                    db.execute("SELECT seq, id, kind, status, payload FROM inbox WHERE node=? AND epoch=? AND stream=? "
                               "ORDER BY seq", (node, epoch, stream))]
