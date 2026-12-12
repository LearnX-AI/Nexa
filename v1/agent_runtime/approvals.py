"""Signed release approvals (NEXA-M4-010 follow-up; the approver's decision of
12 Dec 2026, item 1).

A version reaches `approved`, and so `active` (runnable by students or
teachers), only with an approval its approver signed with their own key. The
key never leaves the approver's computer (v1/tools/nexa_approver.py). NEXA holds
only the public keys, in `approvers.json` beside this file, which changes only
through a reviewed pull request. So:

  authenticated   only the holder of a registered key can approve, whatever
                  identity, token or root access anyone else has on the host;
  version-specific the signature covers the agent, the version and the version's
                  exact content fingerprint: an approval of one version can never
                  activate another, or a changed one;
  four eyes       the approver cannot be the version's owner (its author), and
                  the key cannot belong to an engineering identity; the person
                  who submits the approval is never the one who signed it;
  recorded        the signed statement is stored in the registry's history, so
                  anyone can verify it again later;
  never typed     no one can record an approval in someone else's name: a name
                  typed by an operator is refused.

Statement (canonical JSON, the bytes that are signed):

    {"schema": "nexa.approval/1.0", "agent_id": ..., "version": ...,
     "fingerprint": "sha256:...", "decision": "approve" | "reject",
     "scope": "production", "approver_key": "<key id>",
     "signed_at": "2026-12-12T09:30:00Z", "note": "..."}
"""
from __future__ import annotations

import base64
import functools
import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from v1.shared import ed25519

SCHEMA = "nexa.approval/1.0"
APPROVERS_FILE = os.environ.get("NEXA_APPROVERS_FILE") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "approvers.json")
MAX_AGE = timedelta(days=30)          # an approval is a decision about evidence of its time
CLOCK_SKEW = timedelta(minutes=10)
DECISIONS = ("approve", "reject")
SCOPES = ("production",)

# Keys trusted in this process only, for tests and the isolated evaluation sandbox. Never loaded from a file
# or a request: only code running inside the process can add one (see trust_for_tests).
_TEST_KEYS: dict[str, dict[str, Any]] = {}


class ApprovalError(Exception):
    def __init__(self, status_code: int, detail: str):
        self.status_code, self.detail = status_code, detail
        super().__init__(detail)


def canonical(statement: dict[str, Any]) -> bytes:
    return json.dumps(statement, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def key_id(public: bytes) -> str:
    return "nexa-approver:" + hashlib.sha256(public).hexdigest()[:16]


def approvers() -> dict[str, dict[str, Any]]:
    """The registered approver keys, by key id (revoked ones included, marked)."""
    try:
        with open(APPROVERS_FILE) as fh:
            rows = json.load(fh).get("approvers", [])
    except FileNotFoundError:
        rows = []
    out = {}
    for r in rows:
        pub = base64.b64decode(r["public_key"])
        if key_id(pub) != r["key_id"]:
            raise ApprovalError(500, f"approvers.json: key id {r['key_id']} does not match its public key")
        out[r["key_id"]] = {**r, "_public": pub}
    return out | _TEST_KEYS


def trust_for_tests(person: str, identity: str) -> tuple[bytes, str]:
    """A key trusted in this process only (tests, the isolated sandbox). Returns (private key, key id)."""
    sk = ed25519.new_private_key()
    pub = ed25519.public_key(sk)
    kid = key_id(pub)
    _TEST_KEYS[kid] = {"key_id": kid, "person": person, "identity": identity, "role": "release approver",
                       "public_key": base64.b64encode(pub).decode(), "_public": pub, "revoked": False,
                       "test_only": True}
    return sk, kid


def sign(secret: bytes, statement: dict[str, Any]) -> dict[str, Any]:
    return {"statement": statement, "signature": base64.b64encode(ed25519.sign(secret, canonical(statement))).decode()}


def statement(agent_id: str, version: str, fingerprint: str, kid: str, decision: str = "approve",
              note: str = "", signed_at: Optional[datetime] = None) -> dict[str, Any]:
    return {"schema": SCHEMA, "agent_id": agent_id, "version": version, "fingerprint": fingerprint,
            "decision": decision, "scope": "production", "approver_key": kid, "note": note,
            "signed_at": (signed_at or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")}


def verify(approval: Any, *, agent_id: str, version: str, fingerprint: str, owner: str,
           submitter: str, now: Optional[datetime] = None) -> dict[str, Any]:
    """Check a signed approval for this exact version; return the approver's record. Raises
    ApprovalError (403 or 422) with the reason when it does not hold."""
    if not isinstance(approval, dict) or not isinstance(approval.get("statement"), dict) \
            or not isinstance(approval.get("signature"), str):
        raise ApprovalError(422, "an approval is {statement, signature}, signed with the approver's key "
                                 "(v1/tools/nexa_approver.py)")
    st = approval["statement"]
    need = {"schema", "agent_id", "version", "fingerprint", "decision", "scope", "approver_key", "signed_at", "note"}
    if set(st) != need:
        raise ApprovalError(422, f"the statement must have exactly the fields {sorted(need)}")
    if st["schema"] != SCHEMA or st["decision"] not in DECISIONS or st["scope"] not in SCOPES:
        raise ApprovalError(422, f"unknown schema, decision or scope: {st['schema']}, {st['decision']}, {st['scope']}")
    if (st["agent_id"], st["version"]) != (agent_id, version):
        raise ApprovalError(403, f"the approval is for {st['agent_id']} {st['version']}, not {agent_id} {version}")
    if st["fingerprint"] != fingerprint:
        raise ApprovalError(403, f"the approval is for content {st['fingerprint'][:23]}…, but {agent_id} {version} is "
                                 f"{fingerprint[:23]}…: what was approved is not what would run")
    key = approvers().get(st["approver_key"])
    if key is None:
        raise ApprovalError(403, f"{st['approver_key']} is not a registered approver key")
    if key.get("revoked"):
        raise ApprovalError(403, f"{st['approver_key']} ({key['person']}) was revoked")
    try:
        sig = base64.b64decode(approval["signature"], validate=True)
    except (ValueError, TypeError):
        raise ApprovalError(422, "the signature is not base64") from None
    if not _verified(key["_public"], canonical(st), sig):
        raise ApprovalError(403, "the signature does not verify: the statement was changed, or not signed by "
                                 f"{key['person']}")
    try:
        at = datetime.strptime(st["signed_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        raise ApprovalError(422, "signed_at must be UTC, like 2026-12-12T09:30:00Z") from None
    now = now or datetime.now(timezone.utc)
    if at > now + CLOCK_SKEW or now - at > MAX_AGE:
        raise ApprovalError(403, f"the approval was signed at {st['signed_at']}: older than {MAX_AGE.days} days, or "
                                 "in the future. Ask for a new decision on the current evidence")
    # Four eyes: the approver is not the author, and the one who submits is not the one who signed.
    person = key["person"].strip().lower()
    if person and person in (owner or "").lower():
        raise ApprovalError(403, f"four eyes: {key['person']} owns {agent_id}, so cannot approve it")
    if key.get("identity") and submitter == key["identity"]:
        raise ApprovalError(403, "four eyes: an approval is submitted by someone other than its approver")
    if str(key.get("role", "")).lower() != "release approver":
        raise ApprovalError(403, f"{key['person']}'s key is not a release-approver key")
    return {"person": key["person"], "key_id": key["key_id"], "signed_at": st["signed_at"],
            "decision": st["decision"], "note": st["note"], "test_only": bool(key.get("test_only"))}


def request(agent_id: str, version: str, fingerprint: str, evidence: list[str], requested_by: str) -> dict[str, Any]:
    """What engineering sends the approver: exactly what is to be decided, and the evidence for it."""
    return {"schema": "nexa.approval-request/1.0", "agent_id": agent_id, "version": version,
            "fingerprint": fingerprint, "scope": "production", "evidence": evidence, "requested_by": requested_by,
            "requested_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}


_TEST_SIGNER: dict[str, Any] = {}
_TEST_SIGNED: dict[tuple, dict] = {}


@functools.lru_cache(maxsize=4096)
def _verified(public: bytes, message: bytes, signature: bytes) -> bool:
    """Ed25519 verification, remembered: a stored approval is re-verified every time its version is shown, and the
    answer for the same key, statement and signature never changes (revocation, age and four eyes are checked
    outside this, every time)."""
    return ed25519.verify(public, message, signature)


def approve_for_tests(reg, agent_id: str, version: str, actor: str, *, state: str = "approved",
                      reason: str = "") -> dict[str, Any]:
    """Sign and submit an approval with a key trusted in this process only (tests and the isolated evaluation
    sandbox, never a running service), then move the version to `state` (approved or active)."""
    if not _TEST_SIGNER:
        sk, kid = trust_for_tests("Test approver", "test:approver")
        _TEST_SIGNER.update(sk=sk, kid=kid)
    row = reg._row(agent_id, version)
    k = (agent_id, version, row["fingerprint"], _TEST_SIGNER["kid"])
    appr = _TEST_SIGNED.get(k)
    if appr is None or datetime.now(timezone.utc) - datetime.strptime(
            appr["statement"]["signed_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc) > timedelta(days=1):
        appr = _TEST_SIGNED[k] = sign(_TEST_SIGNER["sk"], statement(agent_id, version, row["fingerprint"],
                                                                     _TEST_SIGNER["kid"]))
    out = None
    path = {"approved": ["approved"], "active": ["approved", "active"]}[state]
    current = row["state"]
    for s in path:
        if current == s or (s == "approved" and current == "active"):
            continue
        out = reg.set_state(agent_id, version, s, actor, approval=appr if s == "approved" else None, reason=reason)
        current = s
    return out or {"agent_id": agent_id, "version": version, "state": current}
