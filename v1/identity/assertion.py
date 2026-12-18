"""School identity assertions (NEXA-M5-005, NEXA-ADR-0005).

The school's LMS (Moodle, signed in through the school's own Keycloak) states
who the user is, for a few minutes, signed with a key it shares with that
school's NEXA node only. Both live inside the school, so a user can be
identified while the school is cut off from core NEXA.

Format: a compact JWS, HS256, claims
    iss        the LMS site, e.g. "moodle:https://hutjena.edunex.edu.pg"
    aud        "nexa-school:<school_id>"
    sub        the LMS user, e.g. "moodle:1234"
    email, name
    roles      ["student"] | ["teacher"] | ["school_admin"] (as the LMS sees the user)
    school_id
    iat, nbf, exp   lifetime at most MAX_LIFETIME_S
    jti        unique; the node accepts each assertion once

Standard library only, so the school chat (v0, its own Python environment)
uses the same code as the v1 services. The Moodle plugin produces the same
format in PHP (local_nexa_integration\\assertion).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import threading
import time
from typing import Any, Optional

MAX_LIFETIME_S = 600
CLOCK_SKEW_S = 90
ROLES = ("student", "teacher", "school_admin")


class AssertionError_(ValueError):
    pass


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def key_from(value: str) -> bytes:
    """A key from configuration: 64 hex characters, else the raw text."""
    value = (value or "").strip()
    if not value:
        raise AssertionError_("no assertion key configured")
    return bytes.fromhex(value) if re.fullmatch(r"[0-9a-fA-F]{64}", value) else value.encode()


def sign(claims: dict[str, Any], key: bytes) -> str:
    head = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    body = _b64(json.dumps(claims, separators=(",", ":")).encode())
    mac = hmac.new(key, f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}.{_b64(mac)}"


def issue(key: bytes, *, school_id: str, sub: str, email: str, name: str = "", roles=("student",),
          iss: str = "test", ttl: int = 300, now: Optional[float] = None) -> str:
    """For tests and the node's own tools; real assertions come from the school's LMS."""
    t = int(now if now is not None else time.time())
    return sign({"iss": iss, "aud": f"nexa-school:{school_id}", "sub": sub, "email": email, "name": name,
                 "roles": list(roles), "school_id": school_id, "iat": t, "nbf": t, "exp": t + ttl,
                 "jti": os.urandom(12).hex()}, key)


class _Seen:
    """jti values already accepted, until they would have expired anyway."""

    def __init__(self):
        self._d: dict[str, float] = {}
        self._lock = threading.Lock()

    def first_use(self, jti: str, exp: float, now: float) -> bool:
        with self._lock:
            for k in [k for k, e in self._d.items() if e < now]:
                del self._d[k]
            if jti in self._d:
                return False
            self._d[jti] = exp + CLOCK_SKEW_S
            return True


SEEN = _Seen()


def verify(token: str, key: bytes, *, school_id: str, issuers: Optional[set[str]] = None,
           now: Optional[float] = None, one_time: bool = True, seen: Optional[_Seen] = None) -> dict[str, Any]:
    """The verified claims, or AssertionError_ with the reason. Checks: HS256 signature
    (constant time), audience = this school, issuer allowed, time window and maximum
    lifetime, role vocabulary, and single use of the jti."""
    now = float(now if now is not None else time.time())
    try:
        head, body, mac = token.split(".")
        header = json.loads(_unb64(head))
        claims = json.loads(_unb64(body))
        given = _unb64(mac)
    except Exception as exc:  # noqa: BLE001
        raise AssertionError_("malformed assertion") from exc
    if header.get("alg") != "HS256":
        raise AssertionError_("unsupported algorithm")
    want = hmac.new(key, f"{head}.{body}".encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(want, given):
        raise AssertionError_("bad signature")
    if claims.get("aud") != f"nexa-school:{school_id}" or claims.get("school_id") != school_id:
        raise AssertionError_("assertion is for another school")
    if issuers and claims.get("iss") not in issuers:
        raise AssertionError_("issuer not allowed")
    try:
        iat, nbf, exp = float(claims["iat"]), float(claims.get("nbf", claims["iat"])), float(claims["exp"])
    except (KeyError, TypeError, ValueError) as exc:
        raise AssertionError_("assertion has no valid time window") from exc
    if exp - iat > MAX_LIFETIME_S:
        raise AssertionError_("assertion lifetime too long")
    if now + CLOCK_SKEW_S < nbf or now + CLOCK_SKEW_S < iat:
        raise AssertionError_("assertion not yet valid")
    if now - CLOCK_SKEW_S > exp:
        raise AssertionError_("assertion expired")
    roles = claims.get("roles")
    if not isinstance(roles, list) or not roles or any(r not in ROLES for r in roles):
        raise AssertionError_("unknown role in assertion")
    email = str(claims.get("email") or "").strip().lower()
    if "@" not in email or not str(claims.get("sub") or ""):
        raise AssertionError_("assertion has no user")
    if one_time:
        jti = str(claims.get("jti") or "")
        if not jti or not (seen or SEEN).first_use(jti, exp, now):
            raise AssertionError_("assertion already used")
    claims["email"] = email
    return claims


# ---------------------------------------------------------------- revocations

def revoked(revocations: list[dict], *, sub: str, email: str, issued_at: float) -> Optional[str]:
    """The reason, if a revocation covers this user and was made after this credential
    was issued. A revocation entry: {subject?, email?, not_before, until?, reason}: a credential
    issued before not_before is refused; with until, every credential is refused until then."""
    email = (email or "").lower()
    for r in revocations or []:
        hit = (r.get("subject") and r.get("subject") == sub) or (r.get("email") and r.get("email").lower() == email)
        if hit and (issued_at < float(r.get("not_before") or 0) or (r.get("until") and time.time() < float(r["until"]))):
            return str(r.get("reason") or "revoked")
    return None


def load_revocations(path: str, _cache: dict = {}) -> list[dict]:  # noqa: B006 - deliberate mtime cache
    """The node's revocation file (written by the edge service), re-read when it changes.
    A missing file means no revocations; an unreadable one is treated as an error by callers."""
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return []
    key = (path, st.st_mtime_ns, st.st_size)
    if _cache.get("key") != key:
        with open(path) as fh:
            data = json.load(fh)
        _cache["key"], _cache["value"] = key, list(data.get("revocations", []))
    return _cache["value"]
