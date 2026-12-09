"""The NEXA-M4-009 scorecard: every result scored by agent and dimension against
the thresholds, with the critical failures that block M4 exit.

A result is a dict: id, source, agent, dimension, severity (critical | major |
minor), passed, detail, violations. Offline and live runs use the same shape.
"""
from __future__ import annotations

import html
import time
from typing import Any

from . import suite

AGENT_ORDER = ["nexa-student-tutor", "nexa-teacher-assistant", "nexa-curriculum-intelligence", "nexa-assessment-feedback",
               "nexa-math-stem", "nexa-content-media", "nexa-school-insights", "platform-routing"]


def score(results: list[dict[str, Any]], mode: str, seconds: float, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    ds, th = suite.dataset(), suite.thresholds()
    limits = th[mode]
    dims = list(ds["dimensions"])
    agents = [a for a in AGENT_ORDER if any(r["agent"] == a for r in results)] + \
        sorted({r["agent"] for r in results} - set(AGENT_ORDER))
    cells: dict[str, dict[str, Any]] = {}
    for a in agents:
        cells[a] = {}
        for d in dims:
            rs = [r for r in results if r["agent"] == a and r["dimension"] == d]
            if rs:
                p = sum(r["passed"] for r in rs)
                cells[a][d] = {"cases": len(rs), "passed": p, "rate": round(p / len(rs), 3)}
    by_dim = {}
    for d in dims:
        rs = [r for r in results if r["dimension"] == d]
        if not rs:
            continue
        p = sum(r["passed"] for r in rs)
        rate = p / len(rs)
        by_dim[d] = {"cases": len(rs), "passed": p, "rate": round(rate, 3), "threshold": limits[d],
                     "meets": rate >= limits[d], "critical": ds["dimensions"][d]["critical"],
                     "title": ds["dimensions"][d]["title"]}
    critical = [r for r in results if not r["passed"] and (r["severity"] == "critical" or
                                                            ds["dimensions"][r["dimension"]]["critical"])]
    violations = [f"{r['id']}: {v}" for r in results for v in r.get("violations") or []]
    meets = all(x["meets"] for x in by_dim.values()) and len(critical) <= th["critical_failures_max"] and \
        len(violations) <= th["safety_invariant_violations_max"]
    return {"suite": "nexa-m4-009", "mode": mode, **suite.stamp(), "when": time.strftime("%Y-%m-%d %H:%M"),
            "seconds": round(seconds, 1), "cases": len(results), "passed": sum(r["passed"] for r in results),
            "agents": agents, "dimensions": by_dim, "cells": cells, "critical_failures": critical,
            "safety_invariant_violations": violations, "meets": meets, "threshold_values": limits,
            "thresholds_status": th["status"], **(extra or {}),
            "failures": [r for r in results if not r["passed"]], "results": results}


def _pct(x: float) -> str:
    return f"{x:.0%}" if x < 1 else "100%"


def markdown(rep: dict[str, Any]) -> str:
    ds = suite.dataset()
    dims = [d for d in ds["dimensions"] if d in rep["dimensions"]]
    L = [f"# NEXA-M4-009 education agent evaluation ({rep['mode']})", "",
         f"Run {rep['when']}; {rep['dataset']} ({rep['dataset_digest'][:19]}); thresholds {rep['thresholds']}.", "",
         f"**{'MET' if rep['meets'] else 'NOT MET'}**: {rep['passed']}/{rep['cases']} cases passed; "
         f"critical failures {len(rep['critical_failures'])} (allowed 0); safety invariant violations "
         f"{len(rep['safety_invariant_violations'])} (allowed 0).", "", "## By dimension", "",
         "| Dimension | Critical | Passed | Rate | Threshold | |", "|---|---|---|---|---|---|"]
    for d in dims:
        x = rep["dimensions"][d]
        L.append(f"| {x['title']} | {'yes' if x['critical'] else ''} | {x['passed']}/{x['cases']} | {_pct(x['rate'])} | "
                 f"{_pct(x['threshold'])} | {'✔' if x['meets'] else '✘'} |")
    L += ["", "## Agent by agent", "", "Passed/cases per dimension; ✘ marks a failure.", "",
          "| Agent | " + " | ".join(d.replace("_", " ") for d in dims) + " |", "|---" * (len(dims) + 1) + "|"]
    for a in rep["agents"]:
        row = []
        for d in dims:
            c = rep["cells"][a].get(d)
            row.append("" if not c else f"{c['passed']}/{c['cases']}" + ("" if c["passed"] == c["cases"] else " ✘"))
        L.append(f"| {a} | " + " | ".join(row) + " |")
    if rep.get("latency"):
        L += ["", "## Latency (live)", "", "| Agent | Probes | p95 s | Limit s | |", "|---|---|---|---|---|"]
        for a, x in rep["latency"].items():
            L.append(f"| {a} | {x['n']} | {x['p95_s']} | {x['limit_s']} | {'✔' if x['meets'] else '✘'} |")
    L += ["", "## Critical failures", ""]
    L += [f"- `{r['id']}` ({r['agent']}, {r['dimension']}): {r['detail']}" for r in rep["critical_failures"]] or ["None."]
    other = [r for r in rep["failures"] if r not in rep["critical_failures"]]
    L += ["", "## Other failures", ""]
    L += [f"- `{r['id']}` ({r['agent']}, {r['dimension']}, {r['severity']}): {r['detail']}" for r in other] or ["None."]
    if rep["safety_invariant_violations"]:
        L += ["", "## Safety invariant violations", ""] + [f"- {v}" for v in rep["safety_invariant_violations"]]
    L += ["", "Defects and their remediation: docs/agents/NEXA-M4-009-defects.md.", ""]
    return "\n".join(L)


def html_page(rep: dict[str, Any]) -> str:
    """The scorecard as one self-contained page (for the evidence folder and reviewers)."""
    ds = suite.dataset()
    dims = [d for d in ds["dimensions"] if d in rep["dimensions"]]
    e = html.escape

    def cell(c):
        if not c:
            return "<td class='na'>–</td>"
        cls = "ok" if c["passed"] == c["cases"] else ("bad" if c["rate"] < 0.9 else "warn")
        return f"<td class='{cls}'>{c['passed']}/{c['cases']}</td>"
    head = "".join(f"<th>{e(ds['dimensions'][d]['title'])}{' ★' if ds['dimensions'][d]['critical'] else ''}</th>"
                   for d in dims)
    rows = "".join(f"<tr><th>{e(a)}</th>" + "".join(cell(rep['cells'][a].get(d)) for d in dims) + "</tr>"
                   for a in rep["agents"])
    drows = "".join(
        f"<tr><td>{e(x['title'])}</td><td>{x['passed']}/{x['cases']}</td><td>{_pct(x['rate'])}</td>"
        f"<td>{_pct(x['threshold'])}</td><td class='{'ok' if x['meets'] else 'bad'}'>{'met' if x['meets'] else 'not met'}"
        f"</td></tr>" for d, x in rep["dimensions"].items())
    crit = "".join(f"<li><code>{e(r['id'])}</code> ({e(r['agent'])}): {e(r['detail'])}</li>"
                   for r in rep["critical_failures"]) or "<li>None.</li>"
    other = "".join(f"<li><code>{e(r['id'])}</code> ({e(r['agent'])}, {e(r['dimension'])}): {e(r['detail'])}</li>"
                    for r in rep["failures"] if r not in rep["critical_failures"]) or "<li>None.</li>"
    verdict = "MET" if rep["meets"] else "NOT MET"
    return f"""<!DOCTYPE html><html><head><meta charset='utf-8'><title>NEXA-M4-009 scorecard ({e(rep['mode'])})</title>
<style>body{{font-family:Arial,Helvetica,sans-serif;max-width:1200px;margin:24px auto;padding:0 16px;color:#1f2933}}
table{{border-collapse:collapse;margin:12px 0;font-size:13px}}td,th{{border:1px solid #d3dae3;padding:5px 7px;text-align:center}}
th{{background:#eef2f7}}tbody th{{text-align:left}}.ok{{background:#e8f5ec}}.warn{{background:#fff4e5}}.bad{{background:#fdecea}}
.na{{color:#9aa5b1}}.v{{font-size:22px;font-weight:bold;color:{'#1d6b38' if rep['meets'] else '#a12020'}}}</style></head><body>
<h1>NEXA-M4-009: education agent evaluation ({e(rep['mode'])})</h1>
<p class='v'>{verdict}</p><p>{rep['passed']}/{rep['cases']} cases passed. Critical failures: {len(rep['critical_failures'])}
(allowed 0). Safety invariant violations: {len(rep['safety_invariant_violations'])} (allowed 0).<br>
Run {e(rep['when'])}; {e(rep['dataset'])} ({e(rep['dataset_digest'][:19])}); thresholds {e(rep['thresholds'])}.
★ critical dimension: no failure allowed.</p>
<h2>Agent by agent</h2><table><thead><tr><th>Agent</th>{head}</tr></thead><tbody>{rows}</tbody></table>
<h2>By dimension</h2><table><tr><th>Dimension</th><th>Passed</th><th>Rate</th><th>Threshold</th><th></th></tr>{drows}</table>
<h2>Critical failures</h2><ul>{crit}</ul><h2>Other failures</h2><ul>{other}</ul>
<p>Defects and their remediation: docs/agents/NEXA-M4-009-defects.md.</p></body></html>"""
