"""NEXA-M5-008: signed remote administration and signed code updates for school nodes.

Nodes accept no incoming administration. An operator issues a command at core,
signed with an operator SSH key (`ssh-keygen -Y sign`, namespace nexa-admin).
The node's knowledge service pulls it into EDGE_HOME/admin/inbox. A root agent
(nexa-edge-admin.timer, every 2 minutes) then runs it only if:

  - the signature verifies against /etc/nexa-edge/admin_signers (public keys, root-owned:
    a compromised NEXA service can drop files in the inbox but cannot sign);
  - it is for this school and node, inside its validity time, and not seen before;
  - the action is on the allowlist (ACTIONS) with valid arguments;
  - a disruptive action falls in the school's maintenance window, or is marked emergency.

Every command, run or refused, is logged on the node (/var/log/nexa-edge-admin.jsonl,
root-only) and reported to core through the outbox (stream 'admin', kind 'admin_result').

Code updates are releases built and signed at core (namespace nexa-release). The
agent checks the signature and the bundle's sha256, installs with install.sh (which
keeps the previous code), and rolls back by itself if the install or the health check
fails. Only the standard library is used here: this module runs as root.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sys
import shutil
import socket
import subprocess
import tarfile
import tempfile
import time
import uuid
from typing import Any, Optional

COMMAND_SCHEMA = "nexa.admin-command/1"
RELEASE_SCHEMA = "nexa.release/1"
RESULT_SCHEMA = "nexa.admin-result/1"
NS_ADMIN, NS_RELEASE = "nexa-admin", "nexa-release"
MAX_ENVELOPE = 64 * 1024
MAX_TTL_S = 7 * 86400

SERVICES = ("nexa", "nexa-edge-gateway", "nexa-edge-knowledge", "nexa-core-tunnel", "ollama")
# name -> (disruptive, allowed argument names). Nothing outside this list can run.
ACTIONS: dict[str, tuple[bool, set]] = {
    "collect_state": (False, set()),        # refresh OS-update and audit state, and the node profile, now
    "run_audit": (False, set()),            # security_audit.sh --summary (counts and check IDs)
    "run_boundary_check": (False, set()),   # data_boundary_check.sh (PASS/FAIL lines)
    "restart_service": (True, {"service"}),
    "update_code": (True, {"release"}),
    "rollback_code": (True, set()),
    "rollback_package": (True, set()),
    "reboot": (True, set()),
}

APP = os.environ.get("NEXA_EDGE_APP", "/opt/nexa-edge/app")
CONF = os.environ.get("NEXA_EDGE_ADMIN_CONF", "/etc/nexa-edge/admin.json")
STATE_DIR = os.environ.get("NEXA_EDGE_ADMIN_STATE", "/var/lib/nexa-edge-admin")
LOG = os.environ.get("NEXA_EDGE_ADMIN_LOG", "/var/log/nexa-edge-admin.jsonl")
DEFAULT_WINDOWS = ["Mon-Fri 18:00-06:00", "Sat-Sun 00:00-24:00"]
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def now_iso(t: Optional[float] = None) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t if t is not None else time.time()))


def parse_iso(s: str) -> float:
    return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc).timestamp()


def canonical(obj: dict) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


# ---- signatures (OpenSSH) -----------------------------------------------------------------------

def sign_bytes(data: bytes, key: str, namespace: str) -> str:
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "data")
        with open(p, "wb") as fh:
            fh.write(data)
        subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", key, "-n", namespace, p], check=True)
        return open(p + ".sig").read()


def verify_bytes(data: bytes, signature: str, signers: str, namespace: str) -> Optional[str]:
    """The signer's principal when the signature is valid for this namespace, else None."""
    if not signature or not os.path.exists(signers):
        return None
    with tempfile.TemporaryDirectory() as d:
        sig = os.path.join(d, "s.sig")
        with open(sig, "w") as fh:
            fh.write(signature)
        r = subprocess.run(["ssh-keygen", "-Y", "find-principals", "-s", sig, "-f", signers],
                           capture_output=True, text=True)
        if r.returncode != 0 or not r.stdout.strip():
            return None
        for principal in r.stdout.split():
            v = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", signers, "-I", principal, "-n", namespace, "-s", sig],
                               input=data, capture_output=True)
            if v.returncode == 0:
                return principal
    return None


# ---- commands (core) ----------------------------------------------------------------------------

def make_command(school: str, action: str, args: Optional[dict] = None, node: str = "*", ttl_s: int = 86400,
                 issued_by: str = "", emergency: bool = False, not_before: Optional[float] = None) -> dict:
    if action not in ACTIONS:
        raise ValueError(f"unknown action {action!r}; allowed: {', '.join(ACTIONS)}")
    args = dict(args or {})
    check_args(action, args)
    if not 0 < ttl_s <= MAX_TTL_S:
        raise ValueError(f"ttl must be between 1 s and {MAX_TTL_S} s")
    t = time.time() if not_before is None else not_before
    return {"schema": COMMAND_SCHEMA, "id": uuid.uuid4().hex, "school": school, "node": node or "*",
            "action": action, "args": args, "issued_by": issued_by, "emergency": bool(emergency),
            "issued_at": now_iso(), "not_before": now_iso(t), "expires_at": now_iso(t + ttl_s)}


def check_args(action: str, args: dict) -> None:
    allowed = ACTIONS[action][1]
    if set(args) - allowed or set(allowed) - set(args):
        raise ValueError(f"{action} takes exactly: {', '.join(sorted(allowed)) or 'no arguments'}")
    if action == "restart_service" and args["service"] not in SERVICES:
        raise ValueError(f"service must be one of {', '.join(SERVICES)}")
    if action == "update_code" and not (isinstance(args["release"], str) and args["release"].isalnum()
                                        and 7 <= len(args["release"]) <= 40):
        raise ValueError("release must be a git commit id")


def sign_command(cmd: dict, key: str) -> dict:
    return {"command": cmd, "signature": sign_bytes(canonical(cmd), key, NS_ADMIN)}


# ---- maintenance windows ------------------------------------------------------------------------

def _days(spec: str) -> set[int]:
    out: set[int] = set()
    for part in spec.split(","):
        if "-" in part:
            a, b = (DAYS.index(x) for x in part.split("-"))
            i = a
            while True:
                out.add(i)
                if i == b:
                    break
                i = (i + 1) % 7
        else:
            out.add(DAYS.index(part))
    return out


def in_window(when: dt.datetime, windows: list[str]) -> bool:
    """when is local time. 'Mon-Fri 18:00-06:00' runs overnight into the next morning."""
    minute = when.hour * 60 + when.minute
    for w in windows:
        days, span = w.split()
        a, b = span.split("-")
        start = int(a[:2]) * 60 + int(a[3:])
        end = int(b[:2]) * 60 + int(b[3:])
        d = _days(days)
        if start < end:
            if when.weekday() in d and start <= minute < end:
                return True
        else:
            if (when.weekday() in d and minute >= start) or ((when.weekday() - 1) % 7 in d and minute < end):
                return True
    return False


def load_conf() -> dict:
    c = {"signers": "/etc/nexa-edge/admin_signers", "windows": DEFAULT_WINDOWS, "timezone": "Pacific/Port_Moresby"}
    if os.path.exists(CONF):
        with open(CONF) as fh:
            c.update(json.load(fh))
    return c


def local_now(tz: str) -> dt.datetime:
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo(tz))
    except Exception:  # noqa: BLE001
        return dt.datetime.now()


# ---- the decision (node) ------------------------------------------------------------------------

def decide(envelope: Any, school: str, node: str, seen: set, conf: dict, now: Optional[float] = None,
           local: Optional[dt.datetime] = None) -> tuple[Optional[dict], Optional[str], Optional[str]]:
    """(command, signer, refusal). A command runs only when refusal is None."""
    now = time.time() if now is None else now
    if not isinstance(envelope, dict) or not isinstance(envelope.get("command"), dict):
        return None, None, "not a command envelope"
    cmd = envelope["command"]
    signer = verify_bytes(canonical(cmd), str(envelope.get("signature") or ""), conf["signers"], NS_ADMIN)
    if not signer:
        return cmd, None, "signature not valid for an approved operator"
    if cmd.get("schema") != COMMAND_SCHEMA:
        return cmd, signer, "unknown command schema"
    if cmd.get("school") != school:
        return cmd, signer, "for another school"
    if cmd.get("node") not in ("*", node):
        return cmd, signer, "for another node"
    if cmd.get("id") in seen:
        return cmd, signer, "already run (a command is used once)"
    try:
        if not parse_iso(cmd["not_before"]) <= now <= parse_iso(cmd["expires_at"]):
            return cmd, signer, "outside its validity time"
    except (KeyError, ValueError):
        return cmd, signer, "missing validity time"
    if cmd.get("action") not in ACTIONS:
        return cmd, signer, "action not on the allowlist"
    try:
        check_args(cmd["action"], cmd.get("args") or {})
    except ValueError as exc:
        return cmd, signer, str(exc)
    if ACTIONS[cmd["action"]][0] and not cmd.get("emergency"):
        if not in_window(local or local_now(conf["timezone"]), conf["windows"]):
            return cmd, signer, "outside the maintenance window (not run; issue again in the window, or as emergency)"
    return cmd, signer, None


# ---- releases -----------------------------------------------------------------------------------

def build_release(repo: str, release: str, out_dir: str, key: str) -> dict:
    """At core: the v1 tree at a commit, as a tar, with a signed manifest."""
    os.makedirs(out_dir, exist_ok=True)
    full = subprocess.run(["git", "-C", repo, "rev-parse", release], capture_output=True, text=True, check=True).stdout.strip()
    rel = full[:12]
    tar = os.path.join(out_dir, f"{rel}.tar")
    subprocess.run(["git", "-C", repo, "archive", "--format=tar", "-o", tar, full, "v1"], check=True)
    digest = hashlib.sha256(open(tar, "rb").read()).hexdigest()
    manifest = {"schema": RELEASE_SCHEMA, "release": rel, "commit": full, "sha256": digest,
                "size": os.path.getsize(tar), "created_at": now_iso()}
    envelope = {"manifest": manifest, "signature": sign_bytes(canonical(manifest), key, NS_RELEASE)}
    with open(os.path.join(out_dir, f"{rel}.json"), "w") as fh:
        json.dump(envelope, fh, indent=1)
    return manifest


def check_release(envelope: dict, tar_path: str, signers: str, release: str) -> Optional[str]:
    """None when the release may be installed, else the reason."""
    m = envelope.get("manifest") if isinstance(envelope, dict) else None
    if not isinstance(m, dict) or m.get("schema") != RELEASE_SCHEMA:
        return "not a release manifest"
    if not verify_bytes(canonical(m), str(envelope.get("signature") or ""), signers, NS_RELEASE):
        return "release signature not valid for an approved operator"
    if not (m.get("release") == release or str(m.get("commit", "")).startswith(release)):
        return "manifest is for another release"
    if not os.path.exists(tar_path):
        return "release bundle not downloaded yet"
    h = hashlib.sha256()
    with open(tar_path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    if h.hexdigest() != m.get("sha256"):
        return "bundle does not match the signed manifest"
    return None


def _safe_extract(tar_path: str, dest: str) -> None:
    with tarfile.open(tar_path) as tf:
        for m in tf.getmembers():
            p = os.path.realpath(os.path.join(dest, m.name))
            if not (p == os.path.realpath(dest) or p.startswith(os.path.realpath(dest) + os.sep)):
                raise ValueError(f"unsafe path in bundle: {m.name}")
            if m.issym() or m.islnk() or m.isdev():
                raise ValueError(f"links and devices are not allowed in a release: {m.name}")
        tf.extractall(dest)


# ---- the root agent (node) ----------------------------------------------------------------------

class Agent:
    def __init__(self, home: str, school: str, conf: Optional[dict] = None, run=subprocess.run,
                 state_dir: str = STATE_DIR, log_path: str = LOG, app: str = APP, owner: str = "nexa-edge"):
        self.home, self.school, self.conf = home, school, conf or load_conf()
        self.run, self.state_dir, self.log_path, self.app, self.owner = run, state_dir, log_path, app, owner
        self.node = socket.gethostname()
        self.admin = os.path.join(home, "admin")
        for d in ("inbox", "results", "releases"):
            os.makedirs(os.path.join(self.admin, d), exist_ok=True)
        os.makedirs(state_dir, mode=0o700, exist_ok=True)

    # -- bookkeeping
    def _seen_path(self) -> str:
        return os.path.join(self.state_dir, "seen.json")

    def seen(self) -> set:
        p = self._seen_path()
        return set(json.load(open(p))) if os.path.exists(p) else set()

    def _remember(self, cid: str) -> None:
        s = list(self.seen() | {cid})[-1000:]
        tmp = self._seen_path() + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(s, fh)
        os.replace(tmp, self._seen_path())

    def _log(self, rec: dict) -> None:
        fd = os.open(self.log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a") as fh:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")

    def _result(self, rec: dict) -> None:
        p = os.path.join(self.admin, "results", f"{rec['id'] or uuid.uuid4().hex}.json")
        with open(p + ".tmp", "w") as fh:
            json.dump(rec, fh)
        os.replace(p + ".tmp", p)
        try:
            shutil.chown(p, self.owner, self.owner)     # the service sends it to core, then removes it
        except (LookupError, PermissionError, OSError):
            pass

    def _sh(self, cmd: list[str], timeout: int = 1800) -> tuple[int, str]:
        r = self.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, ((r.stdout or "") + (r.stderr or ""))[-4000:]

    # -- node state for the health report
    def node_state(self, force: bool = False) -> dict:
        p = os.path.join(self.admin, "node-state.json")
        old = json.load(open(p)) if os.path.exists(p) else {}
        if not force and old and time.time() - parse_iso(old.get("at", "1970-01-01T00:00:00Z")) < 1800:
            return old
        st: dict[str, Any] = {"at": now_iso()}
        _, out = self._sh(["bash", "-c", "apt list --upgradable 2>/dev/null | grep -c -- -security || true"], 120)
        st["security_updates"] = int((out.strip().splitlines() or ["0"])[-1] or 0)
        st["reboot_required"] = os.path.exists("/var/run/reboot-required")
        last_audit = (old.get("audit") or {}).get("at")
        if force or not last_audit or time.time() - parse_iso(last_audit) > 6 * 3600:
            st["audit"] = self.audit_counts()
        else:
            st["audit"] = old.get("audit")
        with open(p + ".tmp", "w") as fh:
            json.dump(st, fh)
        os.chmod(p + ".tmp", 0o644)
        os.replace(p + ".tmp", p)
        return st

    def audit_counts(self) -> dict:
        rc, out = self._sh(["bash", os.path.join(self.app, "v1/edge/deploy/security_audit.sh"), "--summary"], 600)
        fails = sorted({ln.split()[1] for ln in out.splitlines() if ln.startswith("FAIL ")})
        res = [ln for ln in out.splitlines() if ln.startswith("RESULT ")]
        f = w = None
        if res:
            parts = res[-1].replace(",", "").split()
            f, w = int(parts[1]), int(parts[3])
        return {"at": now_iso(), "fail": f, "warn": w, "failing": fails}

    # -- actions
    def _restart(self, service: str) -> tuple[bool, str]:
        rc, out = self._sh(["systemctl", "restart", service], 300)
        ok = rc == 0 and self._sh(["systemctl", "is-active", service], 30)[0] == 0
        return ok, out[-500:] or ("active" if ok else "not active")

    def _install_from(self, src_root: str, release: str) -> tuple[bool, str]:
        env_release = f"NEXA_RELEASE={release}"
        rc, out = self._sh(["env", env_release, "bash", os.path.join(src_root, "v1/edge/deploy/install.sh"), self.school],
                           1800)
        healthy = "services healthy" in out
        return rc == 0 and healthy, "\n".join(out.splitlines()[-12:])

    def update_code(self, release: str) -> tuple[bool, str]:
        rel = os.path.join(self.admin, "releases")
        man_p, tar_p = os.path.join(rel, f"{release}.json"), os.path.join(rel, f"{release}.tar")
        if not os.path.exists(man_p):
            return False, "release manifest not downloaded yet"
        why = check_release(json.load(open(man_p)), tar_p, self.conf["signers"], release)
        if why:
            return False, why
        stage = os.path.join(self.state_dir, "stage", release)
        shutil.rmtree(stage, ignore_errors=True)
        os.makedirs(stage)
        _safe_extract(tar_p, stage)
        ok, out = self._install_from(stage, release)
        if ok:
            return True, out
        back_ok, back = self.rollback_code()
        return False, f"install failed; rolled back: {'ok' if back_ok else 'FAILED'}\n{out}\n--\n{back}"

    def rollback_code(self) -> tuple[bool, str]:
        prev = os.path.join(self.app, "prev")
        if not os.path.isdir(os.path.join(prev, "v1")):
            return False, "no previous code kept"
        if not os.path.exists(os.path.join(prev, "v1", "edge", "admin.py")):
            # Rolling back to code without this agent would end remote control of the node for good.
            return False, "previous code has no admin agent (pre-M5-008); not rolled back, roll back on site if needed"
        rel = "unknown"
        try:
            rel = json.load(open(os.path.join(prev, "RELEASE.json"))).get("release", "unknown")
        except (OSError, ValueError):
            pass
        stage = os.path.join(self.state_dir, "stage", "rollback")
        shutil.rmtree(stage, ignore_errors=True)
        shutil.copytree(prev, stage)
        return self._install_from(stage, rel)

    def rollback_package(self) -> tuple[bool, str]:
        cmd = (f"set -a; . /etc/nexa-edge/edge.env; set +a; cd {self.app} && "
               "/opt/nexa-edge/venv/bin/python -m v1.edge.cli rollback")
        rc, out = self._sh(["sudo", "-u", self.owner, "bash", "-c", cmd], 1200)
        return rc == 0, out[-1500:]

    def execute(self, cmd: dict) -> tuple[bool, str, dict]:
        a, args = cmd["action"], cmd.get("args") or {}
        extra: dict = {}
        if a == "collect_state":
            st = self.node_state(force=True)
            self.profile(force=True)
            return True, "state refreshed", {"summary": st}
        if a == "run_audit":
            c = self.audit_counts()
            return c["fail"] is not None, f"{c['fail']} FAIL, {c['warn']} WARN", {"summary": c}
        if a == "run_boundary_check":
            rc, out = self._sh(["bash", os.path.join(self.app, "v1/edge/deploy/data_boundary_check.sh")], 300)
            lines = [ln for ln in out.splitlines() if ln.split(" ")[0] in ("PASS", "FAIL", "RESULT")]
            return rc == 0, "\n".join(lines), {}
        if a == "restart_service":
            ok, out = self._restart(args["service"])
            return ok, out, {}
        if a == "update_code":
            ok, out = self.update_code(args["release"])
            return ok, out, {"release": args["release"]}
        if a == "rollback_code":
            ok, out = self.rollback_code()
            return ok, out, {}
        if a == "rollback_package":
            ok, out = self.rollback_package()
            return ok, out, {}
        if a == "reboot":
            self._sh(["systemd-run", "--on-active=90", "--unit=nexa-admin-reboot", "systemctl", "reboot"], 30)
            return True, "reboot in 90 seconds", {}
        return False, "not implemented", extra

    def process(self, path: str) -> dict:
        t0 = time.time()
        try:
            if os.path.getsize(path) > MAX_ENVELOPE:
                raise ValueError("command too large")
            envelope = json.load(open(path))
        except (OSError, ValueError) as exc:
            envelope, err = None, str(exc)
        else:
            err = None
        cmd, signer, refusal = decide(envelope, self.school, self.node, self.seen(), self.conf) if err is None \
            else (None, None, f"unreadable: {err}")
        cid = (cmd or {}).get("id") or os.path.basename(path)[:-5]
        rec = {"schema": RESULT_SCHEMA, "id": cid, "action": (cmd or {}).get("action"), "school": self.school,
               "node": self.node, "signer": signer, "issued_by": (cmd or {}).get("issued_by"), "at": now_iso()}
        if refusal:
            rec.update({"status": "refused", "detail": refusal})
        else:
            self._remember(cid)                    # before running: a command is used once, even if it reboots
            self._log({**rec, "status": "started", "args": cmd.get("args")})
            try:
                ok, detail, extra = self.execute(cmd)
                rec.update({"status": "ok" if ok else "failed", "detail": detail[-2000:], **extra})
            except Exception as exc:  # noqa: BLE001
                rec.update({"status": "failed", "detail": f"{type(exc).__name__}: {exc}"[:500]})
        rec["duration_s"] = round(time.time() - t0, 1)
        self._log(rec)
        self._result(rec)
        os.remove(path)
        return rec

    def profile(self, force: bool = False) -> Optional[dict]:
        """The node's configuration without secrets (NEXA-M5-009), for core to keep."""
        from .profile import collect
        p = os.path.join(self.admin, "profile.json")
        if not force and os.path.exists(p) and time.time() - os.path.getmtime(p) < 6 * 3600:
            return None
        prof = collect(self.home, self.school, run=self.run)
        with open(p + ".tmp", "w") as fh:
            json.dump(prof, fh)
        os.chmod(p + ".tmp", 0o644)
        os.replace(p + ".tmp", p)
        return prof

    def run_once(self) -> list[dict]:
        out = []
        inbox = os.path.join(self.admin, "inbox")
        for name in sorted(os.listdir(inbox)):
            if name.endswith(".json"):
                out.append(self.process(os.path.join(inbox, name)))
        for step in (self.node_state, self.profile):
            try:
                step()
            except Exception as exc:  # noqa: BLE001 - state and profile are best effort, but never silently
                print(f"nexa-edge-admin: {step.__name__} failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return out


def main(argv: Optional[list[str]] = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="NEXA school node admin agent (runs as root; NEXA-M5-008)")
    ap.add_argument("action", choices=["run", "state"])
    a = ap.parse_args(argv)
    home = os.environ.get("NEXA_EDGE_HOME", "/var/lib/nexa-edge")
    school = os.environ.get("NEXA_EDGE_SCHOOL_ID", "")
    agent = Agent(home, school)
    if a.action == "state":
        print(json.dumps(agent.node_state(force=True), indent=1))
        return 0
    for r in agent.run_once():
        print(json.dumps({k: r.get(k) for k in ("id", "action", "status", "detail")})[:400])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
