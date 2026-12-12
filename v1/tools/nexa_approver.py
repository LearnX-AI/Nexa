#!/usr/bin/env python3
"""NEXA approver tool: create your approval key, and sign approval decisions.

For NEXA's release approver only. Runs on YOUR OWN computer with plain Python 3.8
or newer: nothing to install, and it never connects to anything.

  1. Once: create your key.
         python nexa_approver.py keygen --name "Your Name"
     Your private key is saved in a folder in your home directory (.nexa-approver), readable only by you.
     It never leaves your computer. The command prints your PUBLIC key: send that to NEXA engineering,
     who register it in NEXA after you confirm it is yours.

  2. For each decision: NEXA engineering sends you an approval request file (request-<agent>-<version>.json).
         python nexa_approver.py sign request-<agent>-<version>.json
     It shows exactly which agent version is to be decided, and the evidence. You type APPROVE or REJECT,
     and add a note if you wish. It writes approval-<agent>-<version>.json: send that file back.
     NEXA accepts it only if your signature verifies, for that exact version, signed in the last 30 days.

  3. To see your key again:
         python nexa_approver.py show

No one else, not even someone with full access to NEXA's servers, can make an approval in your name:
they would need your private key. Keep it like a password; if it may be lost or copied, tell NEXA
engineering to revoke it and create a new one.
"""
import argparse
import base64
import hashlib
import json
import os
import sys
from datetime import datetime, timezone

# ---- Ed25519 (RFC 8032), the same code as NEXA's v1/shared/ed25519.py ----
_p = 2 ** 255 - 19
_q = 2 ** 252 + 27742317777372353535851937790883648493


def _sha512(b: bytes) -> bytes:
    return hashlib.sha512(b).digest()


def _inv(x: int) -> int:
    return pow(x, _p - 2, _p)


_d = -121665 * _inv(121666) % _p
_sqrt_m1 = pow(2, (_p - 1) // 4, _p)


def _add(P, Q):
    A = (P[1] - P[0]) * (Q[1] - Q[0]) % _p
    B = (P[1] + P[0]) * (Q[1] + Q[0]) % _p
    C = 2 * P[3] * Q[3] * _d % _p
    D = 2 * P[2] * Q[2] % _p
    E, F, G, H = B - A, D - C, D + C, B + A
    return (E * F, G * H, F * G, E * H)


def _mul(s: int, P):
    Q = (0, 1, 1, 0)
    while s > 0:
        if s & 1:
            Q = _add(Q, P)
        P = _add(P, P)
        s >>= 1
    return Q


def _equal(P, Q) -> bool:
    return (P[0] * Q[2] - Q[0] * P[2]) % _p == 0 and (P[1] * Q[2] - Q[1] * P[2]) % _p == 0


def _recover_x(y: int, sign: int):
    if y >= _p:
        return None
    x2 = (y * y - 1) * _inv(_d * y * y + 1)
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_p + 3) // 8, _p)
    if (x * x - x2) % _p != 0:
        x = x * _sqrt_m1 % _p
    if (x * x - x2) % _p != 0:
        return None
    if (x & 1) != sign:
        x = _p - x
    return x


_gy = 4 * _inv(5) % _p
_gx = _recover_x(_gy, 0)
_G = (_gx, _gy, 1, _gx * _gy % _p)


def _compress(P) -> bytes:
    zi = _inv(P[2])
    x, y = P[0] * zi % _p, P[1] * zi % _p
    return int.to_bytes(y | ((x & 1) << 255), 32, "little")


def _decompress(s: bytes):
    if len(s) != 32:
        return None
    y = int.from_bytes(s, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    x = _recover_x(y, sign)
    return None if x is None else (x, y, 1, x * y % _p)


def _expand(secret: bytes):
    if len(secret) != 32:
        raise ValueError("an Ed25519 private key is 32 bytes")
    h = _sha512(secret)
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a, h[32:]


def _modq(b: bytes) -> int:
    return int.from_bytes(_sha512(b), "little") % _q


def new_private_key() -> bytes:
    return os.urandom(32)


def public_key(secret: bytes) -> bytes:
    a, _ = _expand(secret)
    return _compress(_mul(a, _G))


def sign(secret: bytes, message: bytes) -> bytes:
    a, prefix = _expand(secret)
    A = _compress(_mul(a, _G))
    r = _modq(prefix + message)
    R = _compress(_mul(r, _G))
    h = _modq(R + A + message)
    s = (r + h * a) % _q
    return R + int.to_bytes(s, 32, "little")


def verify(public: bytes, message: bytes, signature: bytes) -> bool:
    if len(public) != 32 or len(signature) != 64:
        return False
    A = _decompress(public)
    R = _decompress(signature[:32])
    if A is None or R is None:
        return False
    s = int.from_bytes(signature[32:], "little")
    if s >= _q:
        return False
    h = _modq(signature[:32] + public + message)
    return _equal(_mul(s, _G), _add(R, _mul(h, A)))


# ---- the approver's commands ----

KEY_DIR = os.path.join(os.path.expanduser("~"), ".nexa-approver")
KEY_FILE = os.path.join(KEY_DIR, "approver-key.json")


def key_id(public):
    return "nexa-approver:" + hashlib.sha256(public).hexdigest()[:16]


def canonical(statement):
    return json.dumps(statement, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def load_key(path):
    with open(path) as fh:
        k = json.load(fh)
    return bytes.fromhex(k["private_key"]), k


def keygen(a):
    path = a.key or KEY_FILE
    if os.path.exists(path):
        sys.exit(f"A key already exists at {path}. Use 'show' to see it; delete the file only if you mean "
                 "to replace your key (then tell NEXA engineering).")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    sk = new_private_key()
    pub = public_key(sk)
    rec = {"person": a.name, "key_id": key_id(pub), "public_key": base64.b64encode(pub).decode(),
           "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump({**rec, "private_key": sk.hex(), "warning": "PRIVATE: never share this file"}, fh, indent=2)
    print(f"Your private key is saved in {path} (only you can read it). Do not share that file.\n")
    print("Send this PUBLIC key to NEXA engineering:\n")
    print(json.dumps({**rec, "role": "release approver"}, indent=2))


def show(a):
    _, k = load_key(a.key or KEY_FILE)
    print(json.dumps({x: k[x] for x in ("person", "key_id", "public_key", "created")}, indent=2))


def sign_request(a):
    sk, k = load_key(a.key or KEY_FILE)
    with open(a.request) as fh:
        req = json.load(fh)
    if req.get("schema") != "nexa.approval-request/1.0":
        sys.exit("This is not a NEXA approval request file.")
    print("\nNEXA approval request\n")
    print(f"  Agent:        {req['agent_id']}")
    print(f"  Version:      {req['version']}")
    print(f"  Fingerprint:  {req['fingerprint']}")
    print(f"  For:          {req['scope']} (students and teachers in schools)")
    print(f"  Requested by: {req['requested_by']} on {req['requested_at']}")
    print("  Evidence:")
    for e in req.get("evidence", []):
        print(f"    - {e}")
    print()
    choice = (a.decision or input("Type APPROVE or REJECT (anything else cancels): ")).strip().upper()
    if choice not in ("APPROVE", "REJECT"):
        sys.exit("Cancelled: nothing was signed.")
    note = a.note if a.note is not None else input("Note (optional, press Enter to skip): ").strip()
    st = {"schema": "nexa.approval/1.0", "agent_id": req["agent_id"], "version": req["version"],
          "fingerprint": req["fingerprint"], "decision": choice.lower(), "scope": req["scope"],
          "approver_key": k["key_id"], "note": note,
          "signed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    out = {"statement": st, "signature": base64.b64encode(sign(sk, canonical(st))).decode()}
    name = a.out or f"approval-{req['agent_id']}-{req['version']}.json"
    with open(name, "w") as fh:
        json.dump(out, fh, indent=2)
    print(f"\nSigned ({choice}). Send this file back to NEXA engineering: {os.path.abspath(name)}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="NEXA approver tool: create your key, sign approval decisions.")
    ap.add_argument("--key", help=f"your key file (default {KEY_FILE})")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("keygen", help="create your approval key (once)")
    g.add_argument("--name", required=True, help="your name, as NEXA should record your approvals")
    sub.add_parser("show", help="show your public key")
    s = sub.add_parser("sign", help="sign a decision on an approval request file")
    s.add_argument("request")
    s.add_argument("--decision", choices=["approve", "reject", "APPROVE", "REJECT"], help=argparse.SUPPRESS)
    s.add_argument("--note", help=argparse.SUPPRESS)
    s.add_argument("--out", help="where to write the signed decision")
    a = ap.parse_args(argv)
    {"keygen": keygen, "show": show, "sign": sign_request}[a.cmd](a)


if __name__ == "__main__":
    main()
