"""NEXA-M5-006: retention and erasure for the v0 chat's local learner data.

The v0 chat keeps transcripts (nexa_chat_logs), share links (nexa_shared_chats),
uploaded documents (uploads/) and remembered terms (user_memory.json) on the
school's own server. M5-006 says they stay local and how long they are kept;
this tool enforces that.

    v0_retention.py report                      counts only, changes nothing
    v0_retention.py purge [--apply]             delete what is past retention
    v0_retention.py erase-user EMAIL [--apply]  delete one person's data

Without --apply nothing is deleted: it prints what would be. The output never
contains message text, names or emails (an erased user is shown by a hash).

Retention (registry flows L1-L3, docs/architecture/NEXA-M5-006-data-flows.json):
  conversations  NEXA_V0_CHAT_RETENTION_DAYS    (365) from a session's LAST
                 message, so a conversation is kept or deleted whole
  share links    expired or pointing at a deleted conversation
  uploads        NEXA_V0_UPLOAD_RETENTION_DAYS  (30) by file age
  user memory    removed with erase-user. v0 keeps it in memory, so erase-user
                 tells you to restart the chat service afterwards.

Database settings come from the same environment as v0 (NEXA_DB_HOST,
NEXA_DB_PORT, NEXA_DB_USER, NEXA_DB_PASSWORD, NEXA_DB_NAME); run it with
v0's env file, e.g.
  sudo bash -c 'set -a; . /etc/nexa-v0/v0.env; set +a; \
    /opt/nexa-edge/venv/bin/python v0_retention.py report --home /opt/nexa-v0'
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sys
import time
from typing import Any, Callable

CHAT_DAYS = int(os.environ.get("NEXA_V0_CHAT_RETENTION_DAYS", "365"))
UPLOAD_DAYS = int(os.environ.get("NEXA_V0_UPLOAD_RETENTION_DAYS", "30"))


def _who(email: str) -> str:
    return "user#" + hashlib.sha256(email.strip().lower().encode()).hexdigest()[:12]


class Db:
    """A DB-API connection plus its placeholder (%s for MySQL, ? for sqlite)."""

    def __init__(self, conn: Any, ph: str = "%s"):
        self.conn, self.ph = conn, ph

    def q(self, sql: str, args: tuple = ()) -> list:
        cur = self.conn.cursor()
        cur.execute(sql.replace("?", self.ph), args)
        rows = cur.fetchall() if cur.description else []
        cur.close()
        return rows

    def x(self, sql: str, args: tuple = ()) -> int:
        cur = self.conn.cursor()
        cur.execute(sql.replace("?", self.ph), args)
        n = cur.rowcount
        cur.close()
        return n


def _has_table(db: Db, name: str) -> bool:
    try:
        db.q(f"SELECT 1 FROM {name} WHERE 1=0")
        return True
    except Exception:  # noqa: BLE001 - table missing on an older install
        return False


def expired_sessions(db: Db, days: int, now: dt.datetime) -> list[str]:
    cutoff = now - dt.timedelta(days=days)
    rows = db.q("SELECT session_id, MAX(timestamp_utc) FROM nexa_chat_logs "
                "WHERE session_id IS NOT NULL GROUP BY session_id")
    out = []
    for sid, last in rows:
        last = dt.datetime.fromisoformat(str(last)) if not isinstance(last, dt.datetime) else last
        if last < cutoff:
            out.append(sid)
    return out


def _delete_sessions(db: Db, sids: list[str]) -> int:
    n = 0
    for i in range(0, len(sids), 200):
        chunk = sids[i:i + 200]
        marks = ",".join("?" * len(chunk))
        n += db.x(f"DELETE FROM nexa_chat_logs WHERE session_id IN ({marks})", tuple(chunk))
    return n


def report(db: Db, home: str, now: dt.datetime) -> dict:
    total, users, first = db.q("SELECT COUNT(*), COUNT(DISTINCT user_email), MIN(timestamp_utc) "
                               "FROM nexa_chat_logs")[0]
    sessions = db.q("SELECT COUNT(DISTINCT session_id) FROM nexa_chat_logs")[0][0]
    up = _uploads(home, UPLOAD_DAYS, time.time())
    mem = _memory(home)
    return {"messages": total, "sessions": sessions, "users": users, "oldest": str(first) if first else None,
            "sessions_past_retention": len(expired_sessions(db, CHAT_DAYS, now)),
            "chat_retention_days": CHAT_DAYS, "uploads": up["count"], "uploads_past_retention": len(up["old"]),
            "upload_retention_days": UPLOAD_DAYS, "users_with_memory": len(mem)}


def _uploads(home: str, days: int, now: float) -> dict:
    d = os.path.join(home, "uploads")
    files, old = [], []
    for root, _dirs, names in os.walk(d):
        for name in names:
            p = os.path.join(root, name)
            files.append(p)
            if now - os.path.getmtime(p) > days * 86400:
                old.append(p)
    return {"count": len(files), "old": old}


def _memory(home: str) -> dict:
    p = os.path.join(home, "user_memory.json")
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def _orphan_shares(db: Db, now: dt.datetime) -> int:
    if not _has_table(db, "nexa_shared_chats"):
        return 0
    return db.x("DELETE FROM nexa_shared_chats WHERE (expires_at_utc IS NOT NULL AND expires_at_utc < ?) "
                "OR session_id NOT IN (SELECT DISTINCT session_id FROM nexa_chat_logs "
                "WHERE session_id IS NOT NULL)", (now.strftime("%Y-%m-%d %H:%M:%S"),))


def purge(db: Db, home: str, now: dt.datetime, apply: bool) -> dict:
    sids = expired_sessions(db, CHAT_DAYS, now)
    up = _uploads(home, UPLOAD_DAYS, now.timestamp())
    out = {"sessions": len(sids), "uploads": len(up["old"]), "applied": apply}
    if apply:
        out["messages_deleted"] = _delete_sessions(db, sids)
        out["share_links_deleted"] = _orphan_shares(db, now)
        db.conn.commit()
        for p in up["old"]:
            os.remove(p)
    return out


def erase_user(db: Db, home: str, email: str, apply: bool) -> dict:
    email = email.strip().lower()
    sids = [r[0] for r in db.q("SELECT DISTINCT session_id FROM nexa_chat_logs "
                               "WHERE LOWER(user_email)=? AND session_id IS NOT NULL", (email,))]
    msgs = db.q("SELECT COUNT(*) FROM nexa_chat_logs WHERE LOWER(user_email)=?", (email,))[0][0]
    mem = _memory(home)
    keys = [k for k in mem if k.strip().lower() == email]
    out = {"user": _who(email), "sessions": len(sids), "messages": msgs, "memory_entries": len(keys),
           "applied": apply}
    if apply:
        db.x("DELETE FROM nexa_chat_logs WHERE LOWER(user_email)=?", (email,))
        if _has_table(db, "nexa_shared_chats"):
            db.x("DELETE FROM nexa_shared_chats WHERE LOWER(created_by_email)=?", (email,))
        _orphan_shares(db, dt.datetime.utcnow())
        db.conn.commit()
        if keys:
            for k in keys:
                mem.pop(k, None)
            p = os.path.join(home, "user_memory.json")
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(mem, f, ensure_ascii=False, indent=2)
            os.replace(tmp, p)
            out["next"] = "restart the chat service (systemctl restart nexa) so it drops the erased memory"
    return out


def _mysql() -> Db:
    import mysql.connector  # v0's own driver
    conn = mysql.connector.connect(host=os.getenv("NEXA_DB_HOST", "127.0.0.1"),
                                   port=int(os.getenv("NEXA_DB_PORT", "3306")),
                                   user=os.getenv("NEXA_DB_USER", "nexa_user"),
                                   password=os.environ["NEXA_DB_PASSWORD"],
                                   database=os.getenv("NEXA_DB_NAME", "nexa_ai"))
    return Db(conn, "%s")


def main(argv: list[str] | None = None, connect: Callable[[], Db] = _mysql) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--home", default=os.environ.get("NEXA_V0_HOME", "/opt/nexa-v0"),
                    help="the v0 directory holding uploads/ and user_memory.json")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("report")
    p = sub.add_parser("purge")
    p.add_argument("--apply", action="store_true")
    e = sub.add_parser("erase-user")
    e.add_argument("email")
    e.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    db = connect()
    now = dt.datetime.utcnow()
    if a.cmd == "report":
        out = report(db, a.home, now)
    elif a.cmd == "purge":
        out = purge(db, a.home, now, a.apply)
    else:
        out = erase_user(db, a.home, a.email, a.apply)
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
