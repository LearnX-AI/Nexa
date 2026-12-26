"""NEXA-M5-008: a school node's health and version state, for operators.

collect() describes the node: services, link to core, disk, models, curriculum
package, sync and outbox backlog, software versions, and the latest state the
root admin agent recorded (OS updates, reboot needed, security audit counts).

It carries states, versions, sizes and counts only. It never reads chats,
uploads, remembered terms, identities or the questions people ask, and the core
inbox refuses a health record containing an email address. The record goes to
core through the outbox (stream 'health', kind 'node_health'; registry flow E9
in NEXA-M5-006).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import subprocess
import time
import urllib.request
from typing import Any, Callable, Optional

SCHEMA = "nexa.node-health/1"
SERVICES = ("nexa", "nexa-edge-gateway", "nexa-edge-knowledge", "nexa-core-tunnel", "ollama", "ufw")
APP_DIR = os.environ.get("NEXA_EDGE_APP", "/opt/nexa-edge/app")
V0_HOME = os.environ.get("NEXA_V0_HOME", "/opt/nexa-v0")
OLLAMA_URL = os.environ.get("NEXA_OLLAMA_URL", "http://127.0.0.1:11434")
# Top-level keys a health record may carry (the core inbox keeps only these).
KEYS = {"schema", "at", "school", "node", "uptime_s", "load", "memory", "temperature_c", "services", "link",
        "disk", "models", "package", "sync", "outbox", "versions", "node_state"}


def _iso(t: Optional[float]) -> Optional[str]:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t)) if t else None


def _safe(fn: Callable[[], Any], default: Any = None) -> Any:
    try:
        return fn()
    except Exception:  # noqa: BLE001 - one missing source never breaks the report
        return default


def services(names=SERVICES) -> dict[str, str]:
    out = subprocess.run(["systemctl", "is-active", *names], capture_output=True, text=True, timeout=10).stdout.split()
    return dict(zip(names, out + ["unknown"] * (len(names) - len(out))))


def disk(home: str) -> dict[str, Any]:
    def one(path):
        u = shutil.disk_usage(path)
        return {"free_gb": round(u.free / 1e9, 1), "used_pct": round(100 * (u.total - u.free) / u.total, 1)}
    return {"root": one("/"), "data": one(home)}


def models() -> dict[str, Any]:
    def get(path):
        with urllib.request.urlopen(OLLAMA_URL + path, timeout=5) as r:
            return json.load(r)
    tags = get("/api/tags").get("models", [])
    loaded = [m.get("name") for m in _safe(lambda: get("/api/ps").get("models", []), [])]
    return {"installed": [{"name": m.get("name"), "digest": (m.get("digest") or "")[:12],
                           "size_gb": round((m.get("size") or 0) / 1e9, 2)} for m in tags],
            "loaded": loaded}


def package(home: str) -> dict[str, Any]:
    def read(name):
        p = os.path.join(home, name)
        return int(open(p).read().strip()) if os.path.exists(p) else None
    cur, prev = read("current"), read("previous")
    out: dict[str, Any] = {"current": cur, "previous": prev}
    if cur is not None:
        man = json.load(open(os.path.join(home, "packages", f"v{cur}", "manifest.json")))
        out.update({"created_at": man.get("created_at"), "sources": (man.get("stats") or {}).get("sources"),
                    "chunks": (man.get("stats") or {}).get("chunks"),
                    "core_index": (man.get("index") or {}).get("index_id")})
    size = 0
    for root, _d, files in os.walk(os.path.join(home, "packages")):
        size += sum(os.path.getsize(os.path.join(root, f)) for f in files)
    out["store_gb"] = round(size / 1e9, 2)
    return out


def last_sync(home: str) -> Optional[dict[str, Any]]:
    p = os.path.join(home, "sync-log.jsonl")
    if not os.path.exists(p):
        return None
    with open(p, "rb") as fh:
        fh.seek(max(0, os.path.getsize(p) - 4096))
        lines = [ln for ln in fh.read().decode(errors="ignore").splitlines() if ln.strip()]
    e = json.loads(lines[-1]) if lines else {}
    return {k: e.get(k) for k in ("at", "event", "version", "reason") if k in e}


def versions() -> dict[str, Any]:
    out: dict[str, Any] = {}
    rel = os.path.join(APP_DIR, "RELEASE.json")
    out["code"] = _safe(lambda: json.load(open(rel)), {"release": "unknown"})
    v0 = os.path.join(V0_HOME, "main.py")
    out["chat"] = _safe(lambda: hashlib.sha256(open(v0, "rb").read()).hexdigest()[:12])
    out["os"] = _safe(lambda: dict(ln.strip().split("=", 1) for ln in open("/etc/os-release") if "=" in ln).get(
        "PRETTY_NAME", "").strip('"'))
    out["kernel"] = _safe(lambda: os.uname().release)
    return out


def system() -> dict[str, Any]:
    mem = {}
    for ln in open("/proc/meminfo"):
        k, v = ln.split(":", 1)
        if k in ("MemTotal", "MemAvailable"):
            mem[k] = int(v.split()[0]) // 1024
    temps = []
    base = "/sys/class/thermal"
    for z in _safe(lambda: os.listdir(base), []):
        t = _safe(lambda: int(open(os.path.join(base, z, "temp")).read()) / 1000)
        if t is not None and 0 < t < 150:
            temps.append(t)
    return {"uptime_s": int(float(open("/proc/uptime").read().split()[0])),
            "load": [round(x, 2) for x in os.getloadavg()],
            "memory": {"total_mb": mem.get("MemTotal"), "available_mb": mem.get("MemAvailable")},
            "temperature_c": round(max(temps), 1) if temps else None}


def node_state(home: str) -> Optional[dict[str, Any]]:
    """What the root admin agent last recorded (OS updates, reboot, audit counts); see admin.py."""
    p = os.path.join(home, "admin", "node-state.json")
    return json.load(open(p)) if os.path.exists(p) else None


def collect(home: str, school: str, outbox_status: Optional[Callable[[], dict]] = None,
            link: Optional[dict] = None) -> dict[str, Any]:
    rec: dict[str, Any] = {"schema": SCHEMA, "at": _iso(time.time()), "school": school, "node": socket.gethostname()}
    rec.update(_safe(system, {}))
    rec["services"] = _safe(services, {})
    rec["link"] = link or {}
    rec["disk"] = _safe(lambda: disk(home), {})
    rec["models"] = _safe(models, {"installed": [], "loaded": [], "error": "ollama unreachable"})
    rec["package"] = _safe(lambda: package(home), {})
    rec["sync"] = _safe(lambda: last_sync(home))
    if outbox_status:
        st = _safe(outbox_status, {}) or {}
        rec["outbox"] = {"pending": st.get("pending"), "retrying": st.get("retrying"), "rejected": st.get("dead"),
                         "oldest_pending_age_s": st.get("oldest_pending_age_s"),
                         "last_acknowledged": st.get("last_acknowledged"),
                         "streams": {s: {k: v for k, v in c.items() if v} for s, c in (st.get("streams") or {}).items()}}
    rec["versions"] = _safe(versions, {})
    rec["node_state"] = _safe(lambda: node_state(home))
    return {k: v for k, v in rec.items() if k in KEYS}


# ---- operator view at core ------------------------------------------------------------------------

STALE_S = 3 * 900          # three missed reports
OFFLINE_S = 24 * 3600


def summarise(h: dict[str, Any], age_s: float) -> dict[str, Any]:
    """One fleet row: the questions an operator asks first."""
    svc = h.get("services") or {}
    down = sorted(n for n, s in svc.items() if s not in ("active",))
    ns = h.get("node_state") or {}
    ob = h.get("outbox") or {}
    disk_free = ((h.get("disk") or {}).get("data") or {}).get("free_gb")
    problems = []
    if age_s > OFFLINE_S:
        problems.append("no report for over a day")
    elif age_s > STALE_S:
        problems.append("report overdue")
    if down:
        problems.append("down: " + ",".join(down))
    if disk_free is not None and disk_free < 5:
        problems.append(f"disk {disk_free} GB free")
    if (ob.get("pending") or 0) > 500 or (ob.get("rejected") or 0) > 0:
        problems.append(f"outbox pending {ob.get('pending')} rejected {ob.get('rejected')}")
    audit = ns.get("audit") or {}
    if audit.get("fail"):
        problems.append(f"audit {audit['fail']} FAIL")
    if ns.get("security_updates"):
        problems.append(f"{ns['security_updates']} security updates")
    if ns.get("reboot_required"):
        problems.append("reboot required")
    state = "offline" if age_s > OFFLINE_S else "stale" if age_s > STALE_S else "attention" if problems else "ok"
    return {"school": h.get("school"), "node": h.get("node"), "state": state, "age_s": int(age_s),
            "code": ((h.get("versions") or {}).get("code") or {}).get("release"),
            "chat": (h.get("versions") or {}).get("chat"), "package": (h.get("package") or {}).get("current"),
            "models": [m.get("name") for m in (h.get("models") or {}).get("installed", [])],
            "disk_free_gb": disk_free, "outbox_pending": ob.get("pending"), "problems": problems}
