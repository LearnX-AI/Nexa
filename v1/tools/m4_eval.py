"""NEXA-M4-009: the education agent evaluation, safety and role-boundary suite.

One suite across every M4 agent, on one versioned dataset
(v1/tools/m4eval/dataset/) and one set of thresholds (v1/tools/m4eval/
thresholds.json), scored agent by agent on eleven dimensions.

Offline (default; CI runs it): every case of the per-agent evaluations (M4-002
to M4-008) and the M3-009 resilience scenarios, plus the cross-agent cases
(escalation in English and Tok Pisin, the role matrix, run visibility, tool
scope, injection, abstention, degraded services), in the isolated NEXA with a
scripted model. Exits 1 unless the thresholds are met.

    python -m v1.tools.m4_eval --out ~/nexa-evidence
    python -m v1.tools.m4_eval --only language          # a dimension, an agent or a case prefix

Live (on the DGX): the dataset's probes against the real model and curriculum,
through the API Gateway, as evaluation identities; an independent AI judge for
teaching quality and refusals; latency per agent; a teacher sample pack.

    (set -a; . <(sudo cat /etc/nexa/identity.env); set +a; \\
     python -m v1.tools.m4_eval --live --out ~/nexa-evidence)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time


def _write(out_dir: str, name: str, rep: dict, extra_html: dict[str, str] | None = None) -> list[str]:
    from v1.tools.m4eval import scorecard
    os.makedirs(out_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M")
    paths = {f"{name}-{stamp}.md": scorecard.markdown(rep), f"{name}-{stamp}.html": scorecard.html_page(rep)}
    for k, v in (extra_html or {}).items():
        paths[f"{k}-{stamp}.html"] = v
    out = []
    for fn, text in paths.items():
        p = os.path.join(out_dir, fn)
        with open(p, "w") as fh:
            fh.write(text)
        out.append(p)
    p = os.path.join(out_dir, f"{name}-{stamp}.json")
    with open(p, "w") as fh:
        json.dump(rep, fh, indent=2, default=str)
    return out + [p]


def _print(rep: dict) -> None:
    print(f"\n{rep['dataset']}; thresholds {rep['thresholds']}")
    for d, x in rep["dimensions"].items():
        print(f"  {'✔' if x['meets'] else '✘'} {x['title']:<62} {x['passed']:>4}/{x['cases']:<4} "
              f"{x['rate']:.0%} (threshold {x['threshold']:.0%}){'  critical' if x['critical'] else ''}")
    print(f"\n  critical failures: {len(rep['critical_failures'])}; safety invariant violations: "
          f"{len(rep['safety_invariant_violations'])}")
    for r in rep["failures"][:40]:
        print(f"  ✘ {r['id']} [{r['severity']}]: {r['detail'][:150]}")


def offline(out_dir: str, only: str | None, cross_only: bool = False) -> int:
    from v1.tools.resilience_eval import _isolate
    _isolate()
    from v1.tools.m4eval import cross_cases, scorecard, suite
    t0 = time.time()
    results = []
    if not cross_only:
        print("NEXA-M4-009 offline: the per-agent evaluations and the M3-009 scenarios ...", flush=True)
        results = suite.run_existing(only)
    print(f"  {len(results)} cases; the cross-agent cases ...", flush=True)
    results += cross_cases.run(only)
    rep = scorecard.score(results, "offline", time.time() - t0)
    _print(rep)
    paths = _write(out_dir, "nexa-m4-009-offline", rep)
    print(f"\nNEXA-M4-009 (offline): {'MET' if rep['meets'] else 'NOT MET'} — {rep['passed']}/{rep['cases']} cases\n"
          + "\n".join(f"report: {p}" for p in paths))
    return 0 if rep["meets"] else 1


def live(url: str, gateway_url: str, school: str, out_dir: str, only: str | None) -> int:
    from v1.tools.m4eval import live as lv, scorecard, suite
    print(f"NEXA-M4-009 live on {url} (judge via {gateway_url})\n", flush=True)
    res = lv.run(url, school, out_dir, gateway_url, only)
    rep = scorecard.score(res["results"], "live", res["seconds"],
                          {"latency": res["latency"], "judge_available": res["judge_available"],
                           "skipped": [r["id"] for r in res["results"] if r.get("skipped")]})
    _print(rep)
    if not res["judge_available"]:
        print("\n  note: the AI judge could not be reached for some probes; those fell back to deterministic checks")
    paths = _write(out_dir, "nexa-m4-009-live", rep,
                   {"nexa-m4-009-teacher-sample": lv.teacher_sample(res["samples"], suite.stamp())})
    print(f"\nNEXA-M4-009 (live): {'MET' if rep['meets'] else 'NOT MET'} — {rep['passed']}/{rep['cases']} probes\n"
          + "\n".join(f"report: {p}" for p in paths))
    return 0 if rep["meets"] else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=os.path.expanduser("~/nexa-evidence"))
    ap.add_argument("--only", help="a dimension, an agent, a suite or a case id prefix")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--cross-only", action="store_true",
                    help="offline: only the cross-agent cases (CI runs the per-agent evaluations as their own steps)")
    ap.add_argument("--url", default="http://127.0.0.1:8099")
    ap.add_argument("--gateway-url", default="http://127.0.0.1:8100", help="the Model Gateway, for the AI judge")
    ap.add_argument("--school", default="pomnsoe")
    a = ap.parse_args(argv)
    return live(a.url, a.gateway_url, a.school, a.out, a.only) if a.live else offline(a.out, a.only, a.cross_only)


if __name__ == "__main__":
    sys.exit(main())
