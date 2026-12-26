"""NEXA-M5-009: find and repair damaged local state on a school node.

    edge.cli recover check      what is damaged (read-only)
    edge.cli recover outbox     a damaged outbox: keep what can be read, start a new epoch
    edge.cli recover package    a damaged curriculum package: serve the previous one, fetch the current again

Nothing here holds learner data. The curriculum always comes back from core (signed),
the outbox can be rebuilt from what is still readable, and core de-duplicates records by
their id, so a record that was already delivered is not counted twice.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import time
from typing import Any, Optional

DATABASES = ("registry.db", "outbox.sqlite", "identity/identity.sqlite")


def integrity(path: str) -> tuple[bool, str]:
    if not os.path.exists(path):
        return True, "not present"
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
        try:
            r = db.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            db.close()
        return r == "ok", r[:200]
    except sqlite3.DatabaseError as exc:
        return False, str(exc)[:200]


def package_status(home: str, key: Optional[bytes]) -> dict[str, Any]:
    """The installed package as sync installed it: the manifest it was installed with (its signature was
    checked at install; the installed copy keeps only manifest.json), an intact database, and every source in
    the database exactly as the manifest lists it (the same check install makes)."""
    from .edgestore import current_version, package_dir
    from .package import db_sources, verify
    v = current_version(home)
    if v is None:
        return {"ok": False, "detail": "no package installed"}
    d = package_dir(home, v)
    try:
        raw = open(os.path.join(d, "manifest.json"), "rb").read()
    except OSError as exc:
        return {"ok": False, "version": v, "detail": f"manifest missing: {exc}"}
    sig_path = os.path.join(d, "manifest.sig")
    if key is not None and os.path.exists(sig_path) and not verify(raw, open(sig_path).read(), key):
        return {"ok": False, "version": v, "detail": "manifest signature does not match"}
    try:
        m = json.loads(raw)
    except ValueError:
        return {"ok": False, "version": v, "detail": "manifest.json unreadable"}
    db = os.path.join(d, "knowledge.sqlite")
    ok, detail = integrity(db)
    if not ok:
        return {"ok": False, "version": v, "detail": f"knowledge.sqlite damaged: {detail}"}
    try:
        have = db_sources(db)
    except sqlite3.DatabaseError as exc:
        return {"ok": False, "version": v, "detail": f"knowledge.sqlite unreadable: {exc}"}
    want = m.get("sources") or {}
    field = "content_sha256" if want and all("content_sha256" in w for w in want.values()) else "sha256"
    bad = sorted(s for s in set(have) | set(want) if have.get(s, {}).get(field) != want.get(s, {}).get(field))
    if bad:
        return {"ok": False, "version": v, "detail": f"{len(bad)} source(s) differ from the manifest (first: {bad[0]})"}
    return {"ok": True, "version": v, "detail": f"database ok, {len(have)} sources match the manifest"}


def check(home: str, key: Optional[bytes] = None) -> list[dict[str, Any]]:
    out = []
    for rel in DATABASES:
        ok, detail = integrity(os.path.join(home, rel))
        out.append({"item": rel, "ok": ok, "detail": detail})
    p = package_status(home, key)
    out.append({"item": "package", "ok": p["ok"], "detail": p.get("detail"), "version": p.get("version")})
    try:
        st = shutil.disk_usage(home)
        out.append({"item": "disk", "ok": st.free > 5e9, "detail": f"{st.free / 1e9:.1f} GB free"})
    except OSError as exc:
        out.append({"item": "disk", "ok": False, "detail": str(exc)})
    return out


def reset_outbox(home: str) -> dict[str, Any]:
    """Move a damaged outbox aside and start a new one (a new epoch). Every record that can still be
    read and was not acknowledged is queued again under its own id, so core keeps it once."""
    from .outbox import Outbox
    path = os.path.join(home, "outbox.sqlite")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    aside = f"{path}.damaged-{stamp}"
    salvaged: list[tuple] = []
    if os.path.exists(path):
        try:
            db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
            salvaged = db.execute("SELECT stream, kind, payload, id FROM outbox WHERE state='pending' "
                                  "ORDER BY stream, seq").fetchall()
            db.close()
        except sqlite3.DatabaseError:
            salvaged = []
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(path + suffix):
                os.replace(path + suffix, aside + suffix)
    ob = Outbox(path)
    kept = 0
    for stream, kind, payload, rid in salvaged:
        try:
            ob.enqueue(stream, kind, json.loads(payload), record_id=rid)
            kept += 1
        except (ValueError, TypeError):
            continue
    return {"moved_aside": aside if os.path.exists(aside) else None, "new_epoch": ob.epoch,
            "requeued": kept, "unreadable": max(0, len(salvaged) - kept)}


async def refetch_package(home: str, core_url: str, token: str, key: bytes, school_id: str, probe=None,
                          reembed=None) -> dict[str, Any]:
    """Serve the previous package (if it is sound), set the damaged one aside, and fetch the latest
    package from core again as a full package."""
    from .edgestore import current_version, package_dir
    from .sync import pull
    cur = current_version(home)
    note = {}
    if cur is not None:
        bad = package_dir(home, cur)
        aside = f"{bad}.damaged-{time.strftime('%Y%m%d-%H%M%S')}"
        os.replace(bad, aside)
        note["set_aside"] = aside
        prev_p = os.path.join(home, "previous")
        prev = int(open(prev_p).read().strip()) if os.path.exists(prev_p) else None
        if prev is not None and os.path.isdir(package_dir(home, prev)):
            with open(os.path.join(home, "current.tmp"), "w") as fh:
                fh.write(str(prev))
            os.replace(os.path.join(home, "current.tmp"), os.path.join(home, "current"))
            note["serving"] = prev
        else:
            os.remove(os.path.join(home, "current"))
            note["serving"] = None
    r = await pull(home, core_url, token, key, school_id, probe=probe, reembed=reembed)
    note["installed"] = getattr(r, "version", None) if r is not None else None
    note["now_serving"] = current_version(home)
    return note
