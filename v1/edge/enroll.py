"""NEXA-M5-009: enrol a (re)built school node without copying secrets.

An operator creates a one-time enrolment code at core:

    edge.cli enroll-code --school hutjena --node tegra-ubuntu        (prints NX-XXXXX-XXXXX-XXXXX-XXXXX)

and types it on the new node, which asks core over the SSH tunnel for its credentials:

    edge.cli enroll --code NX-...                                    (as root on the node)

Core answers with a node token (role edge_node, subject edge:<school>:<node>, 180 days)
and the school's sync key, and the node writes them straight into /etc/nexa-edge/edge.env.
They are never shown, pasted, emailed or copied by hand. The code:
  - holds 100 random bits; core stores only its SHA-256;
  - works once, for one school and node, for at most a few hours.

Enrolling a node again, or `edge.cli node-revoke`, makes every earlier token of that node
subject invalid at core (tokens issued before the recorded time are refused), so the token
of a dead, replaced or stolen node stops working.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
from typing import Any, Optional

TOKEN_TTL_S = 180 * 86400
MAX_CODE_TTL_S = 12 * 3600


def _dir(package_dir: str) -> str:
    d = os.path.join(package_dir, "enroll")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def _digest(code: str) -> str:
    return hashlib.sha256(code.strip().upper().encode()).hexdigest()


def subject(school: str, node: str) -> str:
    return f"edge:{school}:{node}"


def valid_name(s: str) -> bool:
    return bool(s) and len(s) <= 63 and all(c.isalnum() or c in "-_." for c in s)


def make_code(package_dir: str, school: str, node: str, ttl_s: int = 3600, issued_by: str = "") -> str:
    if not (valid_name(school) and valid_name(node)):
        raise ValueError("school and node must be short names (letters, digits, - _ .)")
    if not 0 < ttl_s <= MAX_CODE_TTL_S:
        raise ValueError(f"the code may be valid for at most {MAX_CODE_TTL_S // 3600} hours")
    from .registry import Registry, RegistryError
    try:                                                     # NEXA-M6-001: only registered nodes are enrolled
        Registry.at(package_dir).on_code_issued(school, node, actor=issued_by, expires_at=time.time() + ttl_s)
    except RegistryError as exc:
        raise ValueError(str(exc))
    raw = base64.b32encode(secrets.token_bytes(13)).decode()[:20]          # 100 bits
    code = "NX-" + "-".join(raw[i:i + 5] for i in range(0, 20, 5))
    rec = {"school": school, "node": node, "expires_at": time.time() + ttl_s, "issued_by": issued_by,
           "issued_at": time.time()}
    p = os.path.join(_dir(package_dir), _digest(code) + ".json")
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(rec, fh)
    return code


class EnrollError(Exception):
    pass


def redeem(package_dir: str, code: str, node: str, master_key: bytes, issue_token, now: Optional[float] = None
           ) -> dict[str, Any]:
    """Core: exchange a valid code for the node's credentials. The code is spent even if it was wrong for
    the node, so a guessed or leaked code is useful at most once."""
    from .package import school_key
    now = time.time() if now is None else now
    d = _dir(package_dir)
    p = os.path.join(d, _digest(code) + ".json")
    spent = p + ".used"
    try:
        os.rename(p, spent)                                  # atomic: only one request can redeem a code
    except FileNotFoundError:
        raise EnrollError("unknown or already used enrolment code")
    rec = json.load(open(spent))
    if now > rec["expires_at"]:
        raise EnrollError("enrolment code expired")
    if node != rec["node"]:
        raise EnrollError("enrolment code is for another node")
    school = rec["school"]
    from .registry import Registry
    reg = Registry.at(package_dir)
    live = reg.live(school, node)
    if not live or live["state"] not in ("planned", "active"):
        raise EnrollError("this node is not registered, or is suspended or decommissioned, at core")
    sub = subject(school, node)
    revoke_before(package_dir, sub, now)                     # the old node's tokens end here
    token = issue_token(sub, ["edge_node"], "service", TOKEN_TTL_S, {"school_id": school})
    reg.on_enrolled(school, node, actor=rec.get("issued_by") or "", at=now, token_expires_at=now + TOKEN_TTL_S)
    log = {"at": now, "event": "enrolled", "school": school, "node": node, "subject": sub,
           "issued_by": rec.get("issued_by")}
    with open(os.path.join(d, "enroll-log.jsonl"), "a") as fh:
        fh.write(json.dumps(log) + "\n")
    return {"school_id": school, "subject": sub, "node_id": live["node_id"], "core_token": token,
            "sync_key": school_key(master_key, school).hex(), "expires_at": int(now + TOKEN_TTL_S)}


# ---- node token revocation at core ---------------------------------------------------------------

_CACHE: dict[str, Any] = {"path": None, "mtime": None, "data": {}}


def _revocations_path(package_dir: str) -> str:
    return os.path.join(_dir(package_dir), "node-revocations.json")


def revocations(package_dir: str) -> dict[str, float]:
    p = _revocations_path(package_dir)
    try:
        m = os.path.getmtime(p)
    except OSError:
        return {}
    if _CACHE["path"] != p or _CACHE["mtime"] != m:
        _CACHE.update(path=p, mtime=m, data=json.load(open(p)))
    return _CACHE["data"]


def revoke_before(package_dir: str, sub: str, when: float) -> None:
    """Tokens of `sub` issued before `when` are refused from now on."""
    p = _revocations_path(package_dir)
    data = dict(revocations(package_dir))
    data[sub] = max(float(when), float(data.get(sub, 0)))
    tmp = p + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(data, fh)
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)


def token_revoked(package_dir: str, sub: str, issued_at: Optional[float]) -> bool:
    nb = revocations(package_dir).get(sub)
    return nb is not None and (issued_at is None or issued_at < int(nb))


# ---- node side -----------------------------------------------------------------------------------

def update_env(path: str, values: dict[str, str]) -> None:
    """Set keys in an env file in place, keeping its other lines, owner and mode."""
    st = os.stat(path) if os.path.exists(path) else None
    lines = open(path).read().splitlines() if st else []
    seen = set()
    out = []
    for ln in lines:
        k = ln.split("=", 1)[0].strip()
        if k in values:
            out.append(f"{k}={values[k]}")
            seen.add(k)
        else:
            out.append(ln)
    out += [f"{k}={v}" for k, v in values.items() if k not in seen]
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write("\n".join(out) + "\n")
    if st:
        os.chown(tmp, st.st_uid, st.st_gid)
        os.chmod(tmp, st.st_mode & 0o777)
    os.replace(tmp, path)
