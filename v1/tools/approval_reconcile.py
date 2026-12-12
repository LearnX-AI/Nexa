"""Reconcile the registry's approval records (the approver's decision of 12 Dec 2026, item 1).

Before 12 Dec 2026 an approval was a typed name. Eight agent versions were
recorded as "approved by Mr. Chandana" without his production approval (see
docs/agents/NEXA-approval-records-investigation.md). His decision: those approvals were
technical-milestone or controlled-evaluation approvals, not production
activation; keep the history, and keep the versions evaluation-only.

This tool finds every version whose record names an approver but carries no
signed approval (outside the pre-governance baseline), and for each one:

  * appends a reconciliation note to its history (nothing is edited or removed:
    the original record stays as it was written, and is shown as unverified);
  * if it is still runnable by general users (approved or active), moves it to
    evaluation, through suspended, with that reason. Suspended, evaluation and
    retired versions stay where they are.

Dry run by default; --apply makes the changes. Running it again changes nothing.

    (set -a; . <(sudo cat /etc/nexa/identity.env); set +a; \\
     python -m v1.tools.approval_reconcile --actor user:<you> [--apply])
"""
from __future__ import annotations

import argparse
import sys

import httpx

from v1.identity.tokens import issue_token

MARK = "RECONCILED 2026-12-12"
DECISION = ("The approver's decision of 12 Dec 2026: earlier technical-milestone and controlled-evaluation "
            "approvals are not production activation approvals; the version stays evaluation-only until he "
            "signs an approval of this exact version.")


def note_for(v: dict) -> str:
    return (f"{MARK}: the record 'approved_by {v['approved_by']}' (approved_on {v['approved_on']}) was typed by "
            f"the operator, without a signed approval, and is not a production approval. {DECISION} "
            "Investigation: docs/agents/NEXA-approval-records-investigation.md. The original record is kept unchanged.")


def plan(c: httpx.Client, h: dict) -> list[dict]:
    out = []
    for a in c.get("/v1/registry/agents", headers=h).raise_for_status().json()["agents"]:
        aid = a["agent_id"]
        detail = c.get(f"/v1/registry/agents/{aid}", headers=h).raise_for_status().json()
        hist = c.get(f"/v1/registry/agents/{aid}/history", params={"limit": 1000},
                     headers=h).raise_for_status().json()["events"]
        for v in detail["version_detail"]:
            appr = v.get("approval") or {}
            if appr.get("verified") or appr.get("baseline"):
                continue
            if not v.get("approved_by") and v["state"] not in ("approved", "active", "deprecated"):
                continue
            noted = any(e["action"] == "version.note" and e["version"] == v["version"]
                        and MARK in e["detail"].get("note", "") for e in hist)
            steps = {"active": ["suspended", "evaluation"], "approved": ["evaluation"],
                     "deprecated": ["suspended", "evaluation"]}.get(v["state"], [])
            if v["state"] == "deprecated":
                steps = []          # deprecated -> retired only; reported for a decision, not moved
            out.append({"agent": aid, "version": v["version"], "state": v["state"], "noted": noted,
                        "steps": steps, "note": note_for(v) if v.get("approved_by") else
                        f"{MARK}: runnable without a signed approval. {DECISION}"})
    return out


def main(argv=None, client: httpx.Client | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--actor", required=True, help="who is running this, for the audit trail (user:name)")
    ap.add_argument("--apply", action="store_true", help="make the changes (default: show them)")
    ap.add_argument("--url", default="http://127.0.0.1:8102", help="Agent Runtime")
    a = ap.parse_args(argv)
    h = {"Authorization": "Bearer " + issue_token(a.actor, ["admin"], "user", 600)}
    c = client or httpx.Client(base_url=a.url.rstrip("/"), timeout=30)
    todo = plan(c, h)
    if not todo:
        print("Nothing to reconcile: every runnable version has a signed approval or is in the baseline.")
        return 0
    bad = 0
    for t in todo:
        what = ([] if t["noted"] else ["add note"]) + [f"-> {s}" for s in t["steps"]]
        if t["state"] == "deprecated":
            what.append("DEPRECATED: still runnable, needs a decision (retire, or a signed approval)")
        print(f"{t['agent']} {t['version']} ({t['state']}): {', '.join(what) or 'already reconciled'}")
        if not a.apply:
            continue
        if not t["noted"]:
            r = c.post(f"/v1/registry/agents/{t['agent']}/versions/{t['version']}/notes", headers=h,
                       json={"note": t["note"]})
            bad += r.status_code != 200
            print(f"    note: {r.status_code}")
        for s in t["steps"]:
            r = c.put(f"/v1/registry/agents/{t['agent']}/versions/{t['version']}/state", headers=h,
                      json={"state": s, "reason": f"{MARK}: {DECISION}"})
            bad += r.status_code != 200
            print(f"    -> {s}: {r.status_code}" + ("" if r.status_code == 200 else f" {r.text[:200]}"))
    if not a.apply:
        print("\nDry run: nothing changed. Run again with --apply to make these changes.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
