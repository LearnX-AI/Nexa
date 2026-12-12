"""Move an agent version through its lifecycle on a NEXA host (release governance).

Engineering moves versions to review, into evaluation (evaluator identities
only) or out of service (suspended), always with a reason. Engineering cannot
approve: approving a version for schools, and activating it, needs the
approver's signed decision on that exact version (signed approvals, NEXA-M4-010
follow-up, the approver's decision of 12 Dec 2026). The approver signs on their
own computer with v1/tools/nexa_approver.py; no name can be typed here.

    # put a version in evaluation, or suspend it (a reason is required)
    python -m v1.tools.agent_lifecycle <agent> <version> --to evaluation --reason "..." --actor user:<you>

    # ask the approver for a decision: writes request-<agent>-<version>.json to send them
    python -m v1.tools.agent_lifecycle <agent> <version> --request-approval --evidence "..." --actor user:<you>

    # submit the approver's signed file, and approve (or approve and activate) that version
    python -m v1.tools.agent_lifecycle <agent> <version> --to active --approval approval-<agent>-<version>.json \\
        --reason "..." --actor user:<you>

Run on the host with identity.env sourced; --actor is who is running it, for the audit trail.
"""
from __future__ import annotations

import argparse
import json
import sys

import httpx

from v1.identity.tokens import issue_token

PATH = {"review": ["review"], "approved": ["review", "approved"], "active": ["review", "approved", "active"],
        "evaluation": ["evaluation"], "suspended": ["suspended"]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("agent")
    ap.add_argument("version")
    ap.add_argument("--to", choices=sorted(PATH))
    ap.add_argument("--approval", help="the approver's signed decision file (to approve or activate)")
    ap.add_argument("--request-approval", action="store_true", help="write an approval request for the approver")
    ap.add_argument("--evidence", action="append", default=[], help="evidence for the request (repeat)")
    ap.add_argument("--actor", required=True, help="who is running this, for the audit trail (user:name)")
    ap.add_argument("--reason", default="")
    ap.add_argument("--url", default="http://127.0.0.1:8102", help="Agent Runtime")
    a = ap.parse_args(argv)
    if not a.to and not a.request_approval:
        ap.error("give --to <state> or --request-approval")
    if a.to in ("approved", "active") and not a.approval:
        ap.error("approving or activating needs --approval: the approver's signed decision file")
    if a.to in ("evaluation", "suspended") and not a.reason:
        ap.error("--reason is required to suspend or to put a version in evaluation")
    h = {"Authorization": "Bearer " + issue_token(a.actor, ["admin"], "user", 600)}
    c = httpx.Client(base_url=a.url.rstrip("/"), timeout=30)
    cur = c.get(f"/v1/registry/agents/{a.agent}/versions/{a.version}", headers=h)
    if cur.status_code != 200:
        print(f"{a.agent} {a.version}: {cur.status_code} {cur.text[:200]}")
        return 1
    if a.request_approval:
        from v1.agent_runtime import approvals
        fp = cur.json()["content_fingerprint"]        # what identifies the version (the registry's fingerprint)
        req = approvals.request(a.agent, a.version, fp, a.evidence, a.actor)
        name = f"request-{a.agent}-{a.version}.json"
        with open(name, "w") as fh:
            json.dump(req, fh, indent=2)
        print(f"wrote {name}: send it to the approver, who signs it with nexa_approver.py")
        return 0
    approval = None
    if a.approval:
        with open(a.approval) as fh:
            approval = json.load(fh)
    state = cur.json()["manifest"]["lifecycle"]["state"]
    steps = PATH[a.to]
    steps = steps[steps.index(state) + 1:] if state in steps else steps
    if a.to == "evaluation" and state == "active":
        steps = ["suspended", "evaluation"]   # out of service first, recorded as such
    if a.to in ("approved", "active") and state == "evaluation":
        steps = ["approved", "active"][: 1 if a.to == "approved" else 2]
    if a.to in ("approved", "active") and state == "suspended":
        steps = ["active"]                  # back into service: needs the approver's decision all the same
    if approval:
        # The approver's decision is recorded first, verified, whatever comes next.
        r = c.post(f"/v1/registry/agents/{a.agent}/versions/{a.version}/decision", headers=h,
                   json={"approval": approval})
        print(f"{a.agent} {a.version}: decision: {r.status_code} {r.json()}")
        if r.status_code != 200:
            return 1
        if r.json().get("decision") != "approve":
            print(f"{a.agent} {a.version}: the approver rejected it; its state is unchanged ({state})")
            return 0
    for s in steps:
        body = {"state": s, "reason": a.reason}
        r = c.put(f"/v1/registry/agents/{a.agent}/versions/{a.version}/state", headers=h, json=body)
        print(f"{a.agent} {a.version}: -> {s}: {r.status_code} {r.json()}")
        if r.status_code != 200:
            return 1
    print(f"{a.agent} {a.version} is {a.to if steps else state}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
