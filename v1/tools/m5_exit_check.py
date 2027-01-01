"""NEXA-M5-010: the M5 exit checks.

Checks the six things the M5 exit gate asks for, and the seventh that qualifies them all ("under the 7-school
pilot profile"). It checks from the repository (design documents, field evidence and tests) and, with
--live on core, from the national node registry (NEXA-M6-001) and the nodes' health records:

  X1  continued essential operation while disconnected
  X2  deterministic recovery and synchronisation after reconnection
  X3  controlled data movement
  X4  secure fleet management
  X5  remote update and rollback
  X6  auditable security and operations behaviour
  X7  demonstrated under the 7-school pilot profile

Each check is pass, condition (met where tested, but it needs more sites or a decision outside engineering)
or fail. M5 is technically ready to exit when nothing fails, and complete when every condition is cleared.

    python -m v1.tools.m5_exit_check --out ~/nexa-evidence                  # anywhere (CI)
    (set -a; . <(sudo cat /etc/nexa/knowledge.env); set +a; cd ~/Nexa/Nexa && \\
     /home/admin/Nexa/venv-v1/bin/python -m v1.tools.m5_exit_check --live --out ~/nexa-evidence)   # core
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
ARCH = os.path.join(ROOT, "docs", "architecture")
TESTS = os.path.join(ROOT, "v1", "tests")
PILOT_SCHOOLS = 7

# Criterion -> the work items, field evidence and tests that establish it.
CRITERIA: dict[str, dict[str, Any]] = {
    "X1": {"name": "Continued essential operation while disconnected",
           "docs": ["NEXA-M5-001-school-edge-node.md", "NEXA-M5-002-local-model-runtime.md",
                    "NEXA-M5-003-local-knowledge-cache.md", "NEXA-M5-005-edge-identity.md"],
           "evidence": ["m5-001-load", "m5-002-offline", "m5-003-knowledge",
                        "m5-005-identity"],
           "tests": ["test_edge_offline_check.py", "test_edge_m5_003.py", "test_edge_m5_005.py"]},
    "X2": {"name": "Deterministic recovery and synchronisation after reconnection",
           "docs": ["NEXA-M5-004-store-and-forward.md", "NEXA-M5-009-backup-recovery-rebuild.md"],
           "evidence": ["m5-004-outbox", "m5-009-recovery"],
           "tests": ["test_edge_m5_004.py", "test_edge_m5_009.py"]},
    "X3": {"name": "Controlled data movement",
           "docs": ["NEXA-M5-006-learner-data-boundaries.md", "NEXA-M5-006-data-flows.json"],
           "evidence": ["m5-006-boundaries"],
           "tests": ["test_data_flows_m5_006.py"]},
    "X4": {"name": "Secure fleet management",
           "docs": ["NEXA-M5-007-edge-security.md", "NEXA-M5-008-edge-operations.md", "NEXA-M6-001-node-registry.md"],
           "evidence": ["m5-007-hardening", "m5-008-operations"],
           "tests": ["test_edge_security_m5_007.py", "test_edge_admin_m5_008.py", "test_registry_m6_001.py"]},
    "X5": {"name": "Remote update and rollback",
           "docs": ["NEXA-M5-008-edge-operations.md", "NEXA-M5-003-local-knowledge-cache.md"],
           "evidence": ["m5-008-operations"],
           "tests": ["test_edge_admin_m5_008.py", "test_edge_m5_003.py"]},
    "X6": {"name": "Auditable security and operations behaviour",
           "docs": ["NEXA-M5-007-edge-security.md", "NEXA-M5-008-edge-operations.md", "NEXA-M6-001-node-registry.md"],
           "evidence": ["m5-007-hardening", "m5-008-operations"],
           "tests": ["test_edge_security_m5_007.py", "test_edge_m5_008.py", "test_registry_m6_001.py"]},
}
# Work items whose design is still waiting for the reviewer's decision.
REVIEW_PENDING = re.compile(r"^Status:\s*\**\s*(draft|submitted for review|implemented, awaiting)", re.I | re.M)


def _status_line(doc: str) -> str:
    p = os.path.join(ARCH, doc)
    if not doc.endswith(".md") or not os.path.exists(p):
        return ""
    m = re.search(r"^Status:.*$", open(p, encoding="utf-8").read(), re.M)
    return m.group(0) if m else ""


def repo_check(c: dict[str, Any]) -> dict[str, Any]:
    ev = os.listdir(os.path.join(ARCH, "evidence")) if os.path.isdir(os.path.join(ARCH, "evidence")) else []
    missing_docs = [d for d in c["docs"] if not os.path.exists(os.path.join(ARCH, d))]
    missing_ev = [e for e in c["evidence"] if not any(f.startswith(e + "-") for f in ev)]
    missing_tests = [t for t in c["tests"] if not os.path.exists(os.path.join(TESTS, t))]
    pending = [d for d in c["docs"] if REVIEW_PENDING.search(_status_line(d))]
    sites = sorted({m.group(1) for f in ev for e in c["evidence"] if f.startswith(e + "-")
                    for m in [re.match(r"m5-\d+-[a-z]+-([a-z]+)-\d{8}", f)] if m})
    if missing_docs or missing_ev or missing_tests:
        result = "fail"
    elif pending:
        result = "condition"
    else:
        result = "pass"
    return {"name": c["name"], "result": result, "missing_docs": missing_docs, "missing_evidence": missing_ev,
            "missing_tests": missing_tests, "awaiting_review": pending, "field_sites": sites}


def live_pilot(package_dir: str) -> dict[str, Any]:
    """From the registry at core: how much of the 7-school pilot runs the M5 edge stack, trusted and healthy."""
    sys.path.insert(0, ROOT)
    from v1.edge.enroll import revocations
    from v1.edge.inbox import Inbox
    from v1.edge.registry import Registry, summary
    rows = Registry.at(package_dir).status(Inbox(os.path.join(package_dir, "inbox.sqlite")).fleet(),
                                           revocations=revocations(package_dir))
    minis = [r for r in rows if r.get("role") == "mini" or r["status"] == "unregistered"]
    healthy = sorted({r["school_id"] for r in minis if r["status"] in ("ok", "drift") and r["trust"] in ("trusted", "expiring")})
    return {"summary": summary(rows), "schools_registered": sorted({r["school_id"] for r in minis if r.get("node_id")}),
            "schools_healthy_on_m5": healthy, "pilot_target": PILOT_SCHOOLS,
            "flagged": [{k: r[k] for k in ("school_id", "hostname", "status", "flags")} for r in rows
                        if r["status"] not in ("ok", "planned")]}


def run(live: bool, package_dir: str) -> dict[str, Any]:
    out: dict[str, Any] = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "checks": {}}
    for k, c in CRITERIA.items():
        out["checks"][k] = repo_check(c)
    sites = sorted({s for c in out["checks"].values() for s in c["field_sites"]})
    x7: dict[str, Any] = {"name": "Demonstrated under the 7-school pilot profile", "field_sites": sites}
    if live and package_dir:
        x7["live"] = live_pilot(package_dir)
        n = len(x7["live"]["schools_healthy_on_m5"])
    else:
        n = len(sites)
    x7["schools_demonstrated"] = n
    x7["result"] = "pass" if n >= PILOT_SCHOOLS else "condition"
    x7["detail"] = (f"{n} of {PILOT_SCHOOLS} pilot schools demonstrated on the M5 edge stack"
                    + ("" if live else " (from field evidence; --live on core reads the registry)"))
    out["checks"]["X7"] = x7
    results = [c["result"] for c in out["checks"].values()]
    out["technically_ready"] = "fail" not in results
    out["complete"] = all(r == "pass" for r in results)
    return out


def markdown(r: dict[str, Any]) -> str:
    lines = [f"# NEXA M5 exit check, {r['at']}", "", "| Check | Result | Detail |", "|---|---|---|"]
    for k, c in r["checks"].items():
        bits = []
        for key, label in (("missing_docs", "missing docs"), ("missing_evidence", "missing evidence"),
                           ("missing_tests", "missing tests"), ("awaiting_review", "awaiting review")):
            if c.get(key):
                bits.append(f"{label}: {', '.join(c[key])}")
        if c.get("detail"):
            bits.append(c["detail"])
        if c.get("field_sites") and k != "X7":
            bits.append("field evidence: " + ", ".join(c["field_sites"]))
        lines.append(f"| {k} {c['name']} | **{c['result'].upper()}** | {'; '.join(bits) or '-'} |")
    lines += ["", f"Technically ready to exit: **{'yes' if r['technically_ready'] else 'no'}**. "
              f"Complete: **{'yes' if r['complete'] else 'no'}**."]
    live = r["checks"]["X7"].get("live")
    if live:
        lines += ["", "## Pilot fleet (registry, live)", "", f"Registered: {', '.join(live['schools_registered']) or 'none'}",
                  f"Healthy on the M5 stack: {', '.join(live['schools_healthy_on_m5']) or 'none'}", ""]
        for f in live["flagged"]:
            lines.append(f"- {f['school_id']}/{f['hostname']}: {f['status']} {','.join(f['flags'])}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--live", action="store_true", help="on core: read the node registry and health records")
    ap.add_argument("--out", default="", help="directory for m5-exit-check.{json,md}")
    a = ap.parse_args(argv)
    package_dir = os.environ.get("NEXA_EDGE_PACKAGE_DIR", "")
    if a.live and not package_dir:
        print("--live needs NEXA_EDGE_PACKAGE_DIR (load /etc/nexa/knowledge.env first); not checking the registry")
        return 2
    r = run(a.live, package_dir)
    md = markdown(r)
    print(md)
    if a.out:
        os.makedirs(os.path.expanduser(a.out), exist_ok=True)
        base = os.path.join(os.path.expanduser(a.out), "m5-exit-check")
        json.dump(r, open(base + ".json", "w"), indent=1)
        open(base + ".md", "w").write(md)
    return 1 if not r["technically_ready"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
