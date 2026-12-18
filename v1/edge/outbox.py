"""Store-and-forward outbox of a school server (NEXA-M5-004).

Records the school server produces for core NEXA (sync events, usage reports,
and any other stream registered later) are written here first and sent when
the core can be reached. The outbox survives restarts, power cuts and any
number of disconnections; the core's inbox (inbox.py) turns at-least-once
delivery into exactly-once commitment.

Guarantees, per stream:
- durable: a record is on disk (SQLite, WAL, synchronous=FULL) before enqueue
  returns; nothing is held only in memory;
- idempotent: every record has a unique id; resending it after a lost
  acknowledgement is reported by the core as a duplicate and acknowledged;
- ordered: each stream has its own sequence; records are sent and committed
  in sequence order, and a record is never sent ahead of an earlier
  unacknowledged one in the same stream;
- acknowledged: a record leaves the pending set only when the core says it is
  committed (or already was); a crash between sending and the acknowledgement
  just sends it again;
- auditable: pending, retrying and rejected records are listed with their
  attempts, next attempt and last error; every batch outcome is logged.

A record the core rejects for good (unknown kind, invalid content) is kept as
"dead" with the reason, and the stream continues: the core commits the
rejection as that sequence number, so one bad record never blocks the stream.
A dead record can be requeued (a new record, a new sequence number) once the
cause is fixed. Transport failures never kill a record: they are retried with
exponential backoff and jitter, for as long as it takes.

Bandwidth: sends and package downloads share a token bucket
(NEXA_EDGE_SYNC_MAX_KBPS; 0 = unlimited), so a slow school link is not
saturated by a reconnection backlog.

The epoch: a new outbox database gets a new random epoch, sent with every
batch. The core keys sequences by (node, epoch, stream), so a school server
rebuilt from scratch starts new streams instead of colliding with its old
sequence numbers.
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import sqlite3
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Iterable, Optional

STATES = ("pending", "acked", "dead", "requeued")

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS streams (stream TEXT PRIMARY KEY, next_seq INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS outbox (
  id TEXT PRIMARY KEY,
  stream TEXT NOT NULL,
  seq INTEGER NOT NULL,
  kind TEXT NOT NULL,
  payload TEXT NOT NULL,
  size INTEGER NOT NULL,
  created_at REAL NOT NULL,
  state TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0,
  next_at REAL NOT NULL DEFAULT 0,
  last_error TEXT,
  done_at REAL,
  UNIQUE (stream, seq)
);
CREATE INDEX IF NOT EXISTS outbox_due ON outbox (state, stream, seq);
"""


class OutboxError(ValueError):
    pass


class TokenBucket:
    """Bytes-per-second limiter shared by uploads and downloads. rate 0 = unlimited."""

    def __init__(self, rate_bytes_s: float, burst: Optional[float] = None,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep):
        self.rate = float(rate_bytes_s)
        self.capacity = float(burst if burst is not None else max(self.rate, 1.0))
        self.tokens = self.capacity
        self.clock, self.sleep = clock, sleep
        self.last = clock()
        self.waited_s = 0.0

    async def consume(self, n: int) -> None:
        if self.rate <= 0 or n <= 0:
            return
        while True:
            now = self.clock()
            self.tokens = min(self.capacity, self.tokens + (now - self.last) * self.rate)
            self.last = now
            if self.tokens >= min(n, self.capacity):
                self.tokens -= n                      # may go negative for a chunk bigger than the burst
                return
            wait = (min(n, self.capacity) - self.tokens) / self.rate
            self.waited_s += wait
            await self.sleep(wait)


def backoff_s(attempts: int, base: float, cap: float, rng: random.Random) -> float:
    """Exponential backoff with jitter: a random time between half and all of
    min(cap, base * 2**(attempts-1)), so many school servers coming back at once spread out."""
    top = min(cap, base * (2 ** max(0, attempts - 1)))
    return rng.uniform(top / 2, top)


@dataclass
class SendResult:
    sent: int = 0
    acked: int = 0
    duplicates: int = 0
    dead: int = 0
    out_of_order: int = 0
    failed: int = 0
    error: Optional[str] = None


# Transport: posts one batch (a JSON-able dict) to the core and returns (HTTP status, parsed JSON or None).
# Raises on network errors.
Transport = Callable[[dict], Awaitable[tuple[int, Optional[dict]]]]


class Outbox:
    def __init__(self, path: str, *, batch_items: int = 50, batch_bytes: int = 256 * 1024,
                 item_max_bytes: int = 64 * 1024, retry_base_s: float = 5.0, retry_max_s: float = 900.0,
                 clock: Callable[[], float] = time.time, rng: Optional[random.Random] = None,
                 audit_path: Optional[str] = None):
        self.path = path
        self.batch_items, self.batch_bytes, self.item_max_bytes = batch_items, batch_bytes, item_max_bytes
        self.retry_base_s, self.retry_max_s = retry_base_s, retry_max_s
        self.clock = clock
        self.rng = rng or random.Random()
        self.audit_path = audit_path or os.path.join(os.path.dirname(os.path.abspath(path)), "outbox-audit.jsonl")
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with self._db() as db:
            db.executescript(SCHEMA)
            if not db.execute("SELECT 1 FROM meta WHERE key='epoch'").fetchone():
                db.execute("INSERT INTO meta VALUES ('epoch', ?)", (uuid.uuid4().hex,))
            self.epoch = db.execute("SELECT value FROM meta WHERE key='epoch'").fetchone()[0]

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            yield db
        finally:
            db.close()

    def _audit(self, event: dict[str, Any]) -> None:
        event = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.clock())), **event}
        with open(self.audit_path, "a") as fh:
            fh.write(json.dumps(event, sort_keys=True) + "\n")

    # ------------------------------------------------------------ enqueue

    def enqueue(self, stream: str, kind: str, payload: Any, record_id: Optional[str] = None) -> str:
        """Store a record for sending. Returns its id. With record_id, enqueuing the same
        record again is a no-op (the existing id is returned), so a producer that retries
        after a crash does not create a second record."""
        if not stream or not kind:
            raise OutboxError("stream and kind are required")
        body = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        if len(body.encode()) > self.item_max_bytes:
            raise OutboxError(f"record is {len(body.encode())} bytes; the limit is {self.item_max_bytes}")
        rid = record_id or uuid.uuid4().hex
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                if db.execute("SELECT 1 FROM outbox WHERE id=?", (rid,)).fetchone():
                    db.execute("COMMIT")
                    return rid
                row = db.execute("SELECT next_seq FROM streams WHERE stream=?", (stream,)).fetchone()
                seq = row[0] if row else 1
                db.execute("INSERT INTO outbox (id, stream, seq, kind, payload, size, created_at, state, next_at) "
                           "VALUES (?,?,?,?,?,?,?, 'pending', 0)",
                           (rid, stream, seq, kind, body, len(body.encode()), self.clock()))
                db.execute("INSERT INTO streams VALUES (?, ?) ON CONFLICT(stream) DO UPDATE SET next_seq=excluded.next_seq",
                           (stream, seq + 1))
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return rid

    # ------------------------------------------------------------ sending

    def due_batch(self) -> list[dict[str, Any]]:
        """The next records to send: per stream, the unacknowledged records in sequence
        order, stopping at the first that is waiting for its retry time (so a record is
        never sent ahead of an earlier one). Bounded by batch_items and batch_bytes."""
        now = self.clock()
        out, size = [], 0
        with self._db() as db:
            streams = [r[0] for r in db.execute("SELECT DISTINCT stream FROM outbox WHERE state='pending' ORDER BY stream")]
            for s in streams:
                for rid, seq, kind, payload, sz, next_at in db.execute(
                        "SELECT id, seq, kind, payload, size, next_at FROM outbox WHERE state='pending' AND stream=? "
                        "ORDER BY seq LIMIT ?", (s, self.batch_items)):
                    if next_at > now:
                        break
                    if out and (len(out) >= self.batch_items or size + sz > self.batch_bytes):
                        return out
                    out.append({"id": rid, "stream": s, "seq": seq, "kind": kind, "payload": json.loads(payload)})
                    size += sz
        return out

    async def send_once(self, transport: Transport, bucket: Optional[TokenBucket] = None) -> SendResult:
        batch = self.due_batch()
        res = SendResult(sent=len(batch))
        if not batch:
            return res
        body = {"epoch": self.epoch, "items": batch}
        if bucket:
            await bucket.consume(len(json.dumps(body).encode()))
        try:
            status, reply = await transport(body)
        except Exception as exc:  # noqa: BLE001 - any network failure is a retry
            status, reply, err = 0, None, f"{type(exc).__name__}: {exc}"[:300]
        else:
            err = None if status == 200 and isinstance(reply, dict) else f"core answered {status}"
        if err:
            self._retry([b["id"] for b in batch], err)
            res.failed, res.error = len(batch), err
            self._audit({"event": "send_failed", "records": len(batch), "error": err})
            return res
        results = {r.get("id"): r for r in reply.get("results", []) if isinstance(r, dict)}
        acked, dead, retry, ooo = [], [], [], []
        for b in batch:
            r = results.get(b["id"])
            st = (r or {}).get("status")
            if st in ("committed", "duplicate"):
                acked.append(b["id"])
                res.acked += st == "committed"
                res.duplicates += st == "duplicate"
            elif st == "rejected":
                dead.append((b["id"], str(r.get("detail") or "rejected by core")[:300]))
            elif st == "out_of_order":
                ooo.append(b["id"])
            else:
                retry.append(b["id"])
        now = self.clock()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.executemany("UPDATE outbox SET state='acked', done_at=?, last_error=NULL WHERE id=? AND state='pending'",
                           [(now, i) for i in acked])
            db.executemany("UPDATE outbox SET state='dead', done_at=?, last_error=? WHERE id=? AND state='pending'",
                           [(now, why, i) for i, why in dead])
            db.executemany("UPDATE outbox SET next_at=0 WHERE id=? AND state='pending'", [(i,) for i in ooo])
            db.execute("COMMIT")
        if retry:
            self._retry(retry, "no acknowledgement for this record")
        res.dead, res.out_of_order, res.failed = len(dead), len(ooo), len(retry)
        self._audit({"event": "batch", "records": len(batch), "committed": res.acked, "duplicates": res.duplicates,
                     "rejected": [{"id": i, "reason": why} for i, why in dead], "out_of_order": len(ooo),
                     "unacknowledged": len(retry)})
        return res

    def _retry(self, ids: Iterable[str], error: str) -> None:
        now = self.clock()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            for i in ids:
                row = db.execute("SELECT attempts FROM outbox WHERE id=? AND state='pending'", (i,)).fetchone()
                if not row:
                    continue
                a = row[0] + 1
                db.execute("UPDATE outbox SET attempts=?, next_at=?, last_error=? WHERE id=?",
                           (a, now + backoff_s(a, self.retry_base_s, self.retry_max_s, self.rng), error, i))
            db.execute("COMMIT")

    async def drain(self, transport: Transport, bucket: Optional[TokenBucket] = None,
                    max_batches: int = 1000) -> SendResult:
        """Send due records until none are due or a batch fails (the link is down: stop and
        let the backoff decide when to try again)."""
        total = SendResult()
        for _ in range(max_batches):
            r = await self.send_once(transport, bucket)
            for k in ("sent", "acked", "duplicates", "dead", "out_of_order", "failed"):
                setattr(total, k, getattr(total, k) + getattr(r, k))
            if r.error:
                total.error = r.error
                break
            if r.sent == 0 or (r.acked + r.duplicates + r.dead + r.out_of_order) == 0:
                break
        return total

    def reconnected(self) -> int:
        """The core answered again: make every waiting record due now, so the backlog goes
        out at once instead of after each record's backoff. Returns how many were waiting."""
        with self._db() as db:
            n = db.execute("UPDATE outbox SET next_at=0 WHERE state='pending' AND next_at>0").rowcount
        if n:
            self._audit({"event": "reconnected", "records_made_due": n})
        return n

    # ------------------------------------------------------------ operator actions

    def requeue_dead(self, ids: Optional[list[str]] = None) -> list[str]:
        """Send rejected records again, as new records (new id, next sequence number), once the
        cause is fixed. The old record is kept, marked 'requeued', for the audit trail."""
        with self._db() as db:
            q = "SELECT id, stream, kind, payload FROM outbox WHERE state='dead'"
            rows = db.execute(q + (f" AND id IN ({','.join('?' * len(ids))})" if ids else ""), ids or []).fetchall()
        new = []
        for rid, stream, kind, payload in rows:
            nid = self.enqueue(stream, kind, json.loads(payload), record_id=f"{rid}-r{uuid.uuid4().hex[:8]}")
            with self._db() as db:
                db.execute("UPDATE outbox SET state='requeued', last_error=COALESCE(last_error,'')||? WHERE id=?",
                           (f" | requeued as {nid}", rid))
            new.append(nid)
        if new:
            self._audit({"event": "requeued", "records": len(new)})
        return new

    def prune(self, keep_days: float) -> int:
        """Forget acknowledged records older than keep_days (the audit log keeps the history).
        Pending and dead records are never pruned."""
        cutoff = self.clock() - keep_days * 86400
        with self._db() as db:
            return db.execute("DELETE FROM outbox WHERE state IN ('acked','requeued') AND done_at < ?", (cutoff,)).rowcount

    def status(self, list_limit: int = 20) -> dict[str, Any]:
        now = self.clock()
        with self._db() as db:
            counts: dict[str, dict[str, int]] = {}
            for s, st, n in db.execute("SELECT stream, state, COUNT(*) FROM outbox GROUP BY stream, state"):
                counts.setdefault(s, {k: 0 for k in STATES})[st] = n
            retrying = db.execute("SELECT COUNT(*) FROM outbox WHERE state='pending' AND attempts>0").fetchone()[0]
            oldest = db.execute("SELECT MIN(created_at) FROM outbox WHERE state='pending'").fetchone()[0]
            nxt = db.execute("SELECT MIN(next_at) FROM outbox WHERE state='pending'").fetchone()[0]
            last_ack = db.execute("SELECT MAX(done_at) FROM outbox WHERE state='acked'").fetchone()[0]
            failing = [dict(zip(("id", "stream", "seq", "kind", "attempts", "next_at", "last_error"), r)) for r in db.execute(
                "SELECT id, stream, seq, kind, attempts, next_at, last_error FROM outbox WHERE state='pending' AND attempts>0 "
                "ORDER BY stream, seq LIMIT ?", (list_limit,))]
            dead = [dict(zip(("id", "stream", "seq", "kind", "reason", "rejected_at"), r)) for r in db.execute(
                "SELECT id, stream, seq, kind, last_error, done_at FROM outbox WHERE state='dead' ORDER BY done_at DESC LIMIT ?",
                (list_limit,))]

        def iso(t):
            return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t)) if t else None
        for f in failing:
            f["next_attempt"] = iso(f.pop("next_at"))
        for d in dead:
            d["rejected_at"] = iso(d["rejected_at"])
        pending = sum(c["pending"] for c in counts.values())
        return {"epoch": self.epoch, "streams": counts, "pending": pending, "retrying": retrying,
                "dead": sum(c["dead"] for c in counts.values()),
                "oldest_pending_age_s": round(now - oldest) if oldest else None,
                "next_attempt": iso(nxt) if nxt and nxt > now else ("now" if pending else None),
                "last_acknowledged": iso(last_ack), "retrying_records": failing, "dead_records": dead}


def http_transport(core_url: str, token: str, timeout_s: float = 30) -> Transport:
    import httpx

    async def post(body: dict) -> tuple[int, Optional[dict]]:
        async with httpx.AsyncClient(timeout=timeout_s) as c:
            r = await c.post(core_url.rstrip("/") + "/v1/edge/inbox", json=body,
                             headers={"Authorization": f"Bearer {token}"})
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, None
    return post
