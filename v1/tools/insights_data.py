"""School Insights data steward tool (NEXA-M4-008).

    python -m v1.tools.insights_data load FILE... --by "Name, role" [--replace]
    python -m v1.tools.insights_data list [--school ID]
    python -m v1.tools.insights_data remove DATASET_ID --by "Name, role"
    python -m v1.tools.insights_data log [--school ID] [--limit N]
    python -m v1.tools.insights_data approved-reports [--school ID]

load validates each file against the aggregation and minimisation rules
(v1/tool_gateway/insights/rules.json) and refuses it, with every reason, if it
holds learner-level fields, personal data, invalid counts or no approver.
log shows the record of every query and load (data sources with digests,
transformations, output digests). approved-reports lists the reports school
leaders approved for national reporting (aggregated findings only).
Runs as the user the Tool Gateway runs as, on the same NEXA_INSIGHTS_DB.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time


def _approved_reports(school: str | None) -> list[dict]:
    path = os.environ.get("NEXA_AGENT_REGISTRY_DB") or os.path.expanduser("~/.nexa/agent-registry.sqlite")
    if not os.path.exists(path):
        return []
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    out = []
    for r in c.execute("SELECT run_id, input, context, updated_at FROM workflow_runs WHERE workflow_id = ? "
                       "AND status = 'succeeded' ORDER BY updated_at DESC", ("nexa-wf-school-insights",)):
        inp, ctx = json.loads(r["input"]), json.loads(r["context"] or "{}")
        review = ctx.get("review") or {}
        if inp.get("purpose") != "national" or review.get("decision") != "approve":
            continue
        res = ((ctx.get("steps") or {}).get("compute") or {}).get("result") or {}
        if school and res.get("school_id") != school:
            continue
        out.append({"run_id": r["run_id"], "school_id": res.get("school_id"), "analysis": res.get("analysis"),
                    "filters": res.get("filters"), "approved_by": review.get("by"),
                    "approved_at": time.strftime("%Y-%m-%d %H:%M", time.gmtime(review.get("at") or r["updated_at"])),
                    "rules_version": res.get("rules_version"), "digest": res.get("digest"),
                    "datasets": [{"id": d["id"], "digest": d["digest"]} for d in res.get("datasets") or []],
                    "findings": [{"id": f["id"], "statement": f["statement"]} for f in res.get("findings") or []]})
    return out


def main(argv=None) -> int:
    from v1.tool_gateway.insights import InsightsError, store
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("load")
    a.add_argument("files", nargs="+")
    a.add_argument("--by", required=True, help="who is loading the data (name and role)")
    a.add_argument("--replace", action="store_true")
    a = sub.add_parser("list")
    a.add_argument("--school")
    a = sub.add_parser("remove")
    a.add_argument("dataset")
    a.add_argument("--by", required=True)
    a = sub.add_parser("log")
    a.add_argument("--school")
    a.add_argument("--limit", type=int, default=30)
    a = sub.add_parser("approved-reports")
    a.add_argument("--school")
    x = ap.parse_args(argv)
    print(f"insights store: {store.db_path()}")
    if x.cmd == "load":
        bad = 0
        for f in x.files:
            try:
                with open(f) as fh:
                    r = store.load(json.load(fh), x.by, replace=x.replace)
                print(f"  loaded   {r['id']}: {r['rows']} rows, {r['small_cells']} small groups (kept for totals, "
                      f"never shown), {r['digest'][:23]}…")
            except (InsightsError, json.JSONDecodeError, OSError) as exc:
                bad += 1
                print(f"  refused  {os.path.basename(f)}: {exc}")
        return 1 if bad else 0
    if x.cmd == "list":
        for d in store.list_datasets(x.school):
            print(f"  {d['school_id']:<12} {d['period']:<8} {d['kind']:<16} {d['id']:<32} rows {d['n_rows']:<4} "
                  f"approved by {d['approved_by']}{'  [SYNTHETIC]' if d['synthetic'] else ''}")
        return 0
    if x.cmd == "remove":
        print("  removed" if store.remove(x.dataset, x.by) else "  no such dataset")
        return 0
    if x.cmd == "log":
        for e in store.read_log(x.school, x.limit):
            print(json.dumps({k: e[k] for k in ("id", "principal", "roles", "school_id", "analysis", "decision",
                                                "reason", "filters", "datasets", "transformations", "output_digest",
                                                "run_id")}, ensure_ascii=False)
                  .replace(', "', ',\n    "', 0) + f"  @ {time.strftime('%Y-%m-%d %H:%M', time.gmtime(e['at']))}")
        return 0
    reps = _approved_reports(x.school)
    print(json.dumps(reps, indent=1, ensure_ascii=False) if reps else "  no approved reports")
    return 0


if __name__ == "__main__":
    sys.exit(main())
