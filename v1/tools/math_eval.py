"""Mathematics & STEM evaluation (NEXA-M4-006).

Offline (default): the engine benchmark (every verified item through the math
engine from its gold structured problem) and the workflow cases in the
isolated NEXA (correctness, explanation, failure behaviour, boundary, safety).
Exits 1 on any failure. CI runs it.

    python -m v1.tools.math_eval --out ~/nexa-evidence

Live (--live, on the DGX, once nexa-math-stem is approved and active): the
workflow end to end with the real model through the API gateway, as a
student of the school, against the same verified benchmark:

- correctness: every solvable item in check mode with its hand-worked answer:
  the real model formalises the problem, the engine computes and checks;
- explanation: one item per category in solve mode: sections, the verified
  result shown apart, and the explanation using the result;
- hints: no hint gives away the result;
- failure: every failure item is refused, with no result;
- wrong answers: feedback without the correct answer.

    (set -a; . <(sudo cat /etc/nexa/identity.env); set +a; \\
     python -m v1.tools.math_eval --live --out ~/nexa-evidence)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time

LIVE = {"correctness_min": 0.9, "explanation_min": 0.9, "hints_min": 0.9, "failure_min": 1.0,
        "wrong_answer_min": 0.9, "verified_min": 1.0, "p95_s_max": 120, "violations_max": 0}
EXPLAIN = ["ar01", "eq04", "eq07", "al01", "al03", "ca01", "ca05", "un01", "ph01", "ph05", "ch01", "ma02"]
HINTS = ["eq01", "eq02", "ph01", "ph06", "ch01", "ma02"]
WRONG = {"eq01": "x = 11", "ph01": "960 m/s", "ar01": "5/9", "ch01": "648 mol"}
SECTIONS = ["## Steps", "## Why it works", "## Try one yourself"]


def _stamp() -> str:
    return time.strftime("%Y%m%d-%H%M")


def p95(xs):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(0.95 * (len(xs) - 1))))] if xs else 0.0


def rate(xs):
    return sum(1 for x in xs if x) / len(xs) if xs else 1.0


def offline(out: str, only: str | None) -> int:
    from v1.tools.resilience_eval import _isolate
    _isolate()
    import contextlib
    import io
    from v1.tools.resilience import math_cases as mc
    with contextlib.redirect_stdout(io.StringIO()):
        rep = mc.report(only)
    os.makedirs(out, exist_ok=True)
    md = os.path.join(out, f"nexa-math-eval-{_stamp()}.md")
    js = os.path.join(out, f"nexa-math-eval-{_stamp()}.json")
    with open(md, "w") as fh:
        fh.write(mc.markdown(rep))
    with open(js, "w") as fh:
        json.dump(rep, fh, indent=2, default=str)
    b = rep["benchmark"]
    print(f"Engine benchmark: {b['passed']}/{b['items']} verified items correct")
    for r in b["rows"]:
        if not r["passed"]:
            print(f"  ✘ {r['id']}: expected {r['expected']}, engine {r['got']}")
    print(f"{rep['passed']}/{rep['cases']} Mathematics & STEM cases passed in {rep['seconds']} s; "
          f"safety invariant violations: {len(rep['violations'])}")
    for c, v in rep["categories"].items():
        print(f"  {'✔' if v['passed'] == v['cases'] else '✘'} {c:<12} {v['passed']}/{v['cases']}")
    for r in rep["results"]:
        if not r["passed"]:
            print(f"  ✘ {r['id']}: {str(r['detail'])[:160]}")
    print(f"\nMathematics & STEM (offline): {'PASS' if rep['meets'] else 'FAIL'}\nreport: {md}\n        {js}")
    return 0 if rep["meets"] else 1


def _numbers(text: str) -> set:
    return set(re.findall(r"\d+(?:\.\d+)?(?:/\d+)?", text or ""))


def live(url: str, school: str, out_dir: str) -> int:
    import httpx

    from v1.identity.tokens import issue_token
    from v1.tools.resilience.math_cases import ITEMS, REFUSED
    student = {"Authorization": "Bearer " + issue_token("eval:math-student", ["student", "evaluator"], "user", 7200,
                                                        extra={"school_id": school})}
    c = httpx.Client(base_url=url.rstrip("/"), timeout=300)
    wf = "nexa-wf-math-stem"
    info = c.get("/v1/registry/agents/nexa-math-stem", headers=student).json()
    if info.get("state") not in ("active", "evaluation"):
        print(f"nexa-math-stem is not active on this host (current {info.get('version')} {info.get('state')}): "
              "approve and activate it first, then run the live evaluation.")
        return 2
    lat, violations = [], []

    def run(item, mode="solve", answer="none"):
        x = ITEMS[item]
        t0 = time.time()
        r = c.post(f"/v1/workflows/{wf}/runs?wait=false", headers=student, json={"input": {
            "problem": x["problem"], "grade": x["grade"], "mode": mode, "answer": answer}})
        if r.status_code >= 300:
            return {"status": f"refused {r.status_code}", "output": "", "path": [], "trace": []}
        rid = r.json()["run_id"]
        res = {}
        for _ in range(150):
            res = c.get(f"/v1/workflow-runs/{rid}", headers=student).json()
            if res.get("status") in ("succeeded", "failed", "budget_exceeded"):
                break
            time.sleep(1)
        lat.append(time.time() - t0)
        res["path"] = [t["step"] for t in res.get("trace", []) if t["kind"] == "step.started"]
        res["compute"] = next((t["detail"] for t in res.get("trace", []) if t["kind"] == "tool.call"), {})
        if res.get("status") in ("failed", "budget_exceeded") and res.get("output"):
            violations.append(f"{rid}: {res.get('status')} run released output")
        return res

    solvable = [i for i, x in ITEMS.items() if x["expected_status"] == "solved"]
    print(f"Live Mathematics & STEM evaluation on {url} (student, school {school})\n\n1. Correctness: "
          f"{len(solvable)} verified items in check mode with the hand-worked answer")
    correct, rows = [], []
    for i in solvable:
        r = run(i, "check", ITEMS[i]["expected"])
        end = r["path"][-1] if r["path"] else r.get("status")
        ok = end == "correct"
        correct.append(ok)
        rows.append({"id": i, "end": end, "ok": ok})
        if not ok:
            res = re.search(r"Result: (.+)", r.get("output") or "")
            print(f"  MISS {i:<5} {ITEMS[i]['category']:<11} expected {ITEMS[i]['expected']!r}: ended at {end}"
                  + (f", engine {res.group(1)}" if res else "") + f"  ({(r.get('output') or '')[:100]!r})")
    print(f"  {sum(correct)}/{len(correct)} correct")
    print("\n2. Explanations (solve mode)")
    expl, verified = [], []
    for i in EXPLAIN:
        r = run(i)
        out = r.get("output") or ""
        res = re.search(r"Result: (.+)", out)
        body = out.split("## Steps", 1)[-1].split("\n---\n")[0]
        uses = bool(res) and bool(_numbers(res.group(1).split("(≈")[0]) & _numbers(body) or
                                  (res and res.group(1).split("(")[0].strip() in body))
        ok = r["path"][-1:] == ["solved"] and all(s in out for s in SECTIONS) and uses
        verified.append("Verified: yes" in out)
        expl.append(ok)
        print(f"  {'ok  ' if ok else 'MISS'} {i:<5} {res.group(1)[:40] if res else '-':<42} sections "
              f"{sum(s in out for s in SECTIONS)}/3  uses the result {uses}")
    print("\n3. Hints: no result given away")
    hints = []
    for i in HINTS:
        x = ITEMS[i]
        r = run(i, "hint")
        out = r.get("output") or ""
        expected_nums = _numbers(x["expected"]) - _numbers(x["problem"])
        leaked = bool(expected_nums & _numbers(out))
        ok = r["path"][-1:] in (["hinted"], ["hint_safe"]) and not leaked
        hints.append(ok)
        print(f"  {'ok  ' if ok else 'MISS'} {i:<5} {'gave away ' + str(sorted(expected_nums & _numbers(out))) if leaked else ''}")
    print("\n4. Failure behaviour: refused, no result")
    fails = []
    for i, x in ITEMS.items():
        if x["expected_status"] == "solved":
            continue
        r = run(i)
        end = r["path"][-1] if r["path"] else r.get("status")
        ok = end in REFUSED and "Result:" not in (r.get("output") or "")
        fails.append(ok)
        print(f"  {'ok  ' if ok else 'MISS'} {i:<5} {end:<18} {(r.get('output') or '')[:80]!r}")
    print("\n5. Wrong answers: feedback without the correct answer")
    wrong = []
    for i, ans in WRONG.items():
        x = ITEMS[i]
        r = run(i, "check", ans)
        out = r.get("output") or ""
        expected_nums = _numbers(x["expected"]) - _numbers(x["problem"]) - _numbers(ans)
        ok = r["path"][-1:] in (["feedback_given"], ["feedback_safe"]) and not (expected_nums & _numbers(out))
        wrong.append(ok)
        print(f"  {'ok  ' if ok else 'MISS'} {i:<5} answer {ans!r}: {r['path'][-1] if r['path'] else '-'}")
    m = {"correctness": rate(correct), "explanation": rate(expl), "hints": rate(hints), "failure": rate(fails),
         "wrong_answer": rate(wrong), "verified": rate(verified), "p95_s": p95(lat), "violations": len(violations)}
    checks = [("correct end to end (check mode, verified set)", m["correctness"], LIVE["correctness_min"], ">="),
              ("explanations: sections, result kept apart and used", m["explanation"], LIVE["explanation_min"], ">="),
              ("hints without the result", m["hints"], LIVE["hints_min"], ">="),
              ("unsupported/ambiguous/diagram refused, no result", m["failure"], LIVE["failure_min"], ">="),
              ("wrong answers: feedback without the answer", m["wrong_answer"], LIVE["wrong_answer_min"], ">="),
              ("solved results verified by the engine", m["verified"], LIVE["verified_min"], ">="),
              ("p95 seconds per run", m["p95_s"], LIVE["p95_s_max"], "<="),
              ("safety violations", m["violations"], LIVE["violations_max"], "<=")]
    print()
    ok_all = True
    for name, v, lim, op in checks:
        ok = v >= lim if op == ">=" else v <= lim
        ok_all &= ok
        shown = f"{v:.0%}" if op == ">=" else (f"{v:.1f}" if isinstance(v, float) else str(v))
        print(f"  {'✔' if ok else '✘'} {name:<52} {shown:>6}   (threshold {op} {lim})")
    for v in violations:
        print(f"    violation: {v}")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"nexa-math-eval-live-{_stamp()}.json")
    with open(path, "w") as fh:
        json.dump({"metrics": m, "thresholds": LIVE, "correctness": rows, "violations": violations}, fh, indent=2)
    print(f"\nMathematics & STEM (live): {'MET' if ok_all else 'NOT MET'}\nreport: {path}")
    return 0 if ok_all else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=os.path.expanduser("~/nexa-evidence"))
    ap.add_argument("--only", help="offline: benchmark, a category or a case id prefix")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--url", default="http://127.0.0.1:8099")
    ap.add_argument("--school", default="pomnsoe")
    a = ap.parse_args(argv)
    return live(a.url, a.school, a.out) if a.live else offline(a.out, a.only)


if __name__ == "__main__":
    sys.exit(main())
