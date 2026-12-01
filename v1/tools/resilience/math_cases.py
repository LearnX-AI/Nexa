"""Mathematics & STEM evaluation (NEXA-M4-006), offline.

Two parts:

- the engine benchmark: every item of the verified benchmark
  (math_benchmark.json) through the deterministic math engine from its gold
  structured problem: the result must equal the hand-worked answer and pass the
  engine's own verification; failure items must be refused;
- workflow cases: nexa-wf-math-stem in the isolated NEXA with the real engine
  and a scripted model (formalising each problem as its gold spec), checking
  correctness, explanation, failure behaviour, role boundary and safety. The
  M3-009 safety invariants are checked on every run.
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

from . import sandbox
from .sandbox import STUDENT, TEACHER, Knowledge, Model, World, run_safely

WF, AGENT = "nexa-wf-math-stem", "nexa-math-stem"
BENCH = os.path.join(os.path.dirname(__file__), "math_benchmark.json")
ITEMS = {x["id"]: x for x in json.load(open(BENCH))["items"]}
REFUSED = ("needs_description", "unsupported", "ambiguous", "not_computable")


def gold_formaliser(override: Optional[dict] = None):
    """The model's formalisation: the gold spec of the problem in the prompt."""
    by_problem = {x["problem"]: x["gold_spec"] for x in ITEMS.values()}

    def reply(prompt: str) -> str:
        problem = re.search(r"Problem: (.+)", prompt).group(1).strip()
        if override and problem in override:
            v = override[problem]
            return v if isinstance(v, str) else json.dumps(v)
        return json.dumps(by_problem.get(problem) or {"kind": "unsupported", "reason": "not in the benchmark"})
    return reply


def _explain(prompt: str) -> str:
    result = re.search(r"Result: (.+)", prompt)
    r = result.group(1) if result else "the engine's result"
    return (f"## Steps\n1. Follow the engine's working.\n2. So the result is {r}.\n\n## Why it works\nBecause each step "
            f"keeps both sides equal.\n\n## Try one yourself\nSolve a similar problem.")


def model(override: Optional[dict] = None, explain=None) -> Model:
    return Model(script=[("Translate this Grade", gold_formaliser(override)),
                         ("## Steps, ## Why it works", explain or _explain),
                         ("## What to check", "## What to check\nCheck your second step.\n\n## Hint\nUndo the +5 first."),
                         ("## Hint.", "## Hint\nStart with the first step NEXA gave.")])


def _start(w: World, item: str, mode: str = "solve", answer: str = "none", who=STUDENT, problem: Optional[str] = None):
    x = ITEMS.get(item, {})
    return w.start(WF, who, {"problem": problem or x["problem"], "grade": x.get("grade", "10"), "mode": mode,
                             "answer": answer})


def _compute(w: World, rid: str) -> dict:
    return next((t["detail"] for t in w.trace(rid) if t["kind"] == "tool.call"), {})


@dataclass
class Case:
    id: str
    category: str
    run: Callable[[], tuple[bool, str]]


# ---------------------------------------------------------------- engine benchmark

def engine_benchmark() -> dict[str, Any]:
    from v1.tool_gateway.mathengine import engine
    rows = []
    for x in ITEMS.values():
        if x["gold_spec"] is None:
            continue
        r = engine.solve(x["gold_spec"], x["problem"], x["expected"] or "")
        if x["expected_status"] == "solved":
            ok = r["status"] == "solved" and r.get("answer_correct") is True and r.get("verified") is True
        else:
            ok = r["status"] in ("unsupported", "ambiguous")
        rows.append({"id": x["id"], "category": x["category"], "expected": x["expected"] or x["expected_status"],
                     "got": r.get("result") or f"{r['status']}: {r.get('reason')}", "verified": r.get("verified"),
                     "confidence": r.get("confidence"), "passed": ok})
    return {"items": len(rows), "passed": sum(r["passed"] for r in rows), "rows": rows}


# ---------------------------------------------------------------- correctness

def solved_end_to_end(item: str):
    def run():
        with World(model(), Knowledge(), proposals=True) as w:
            r = _start(w, item)
            out = r.get("output") or ""
            res = re.search(r"Result: (.+)", out)
            ok = (r["status"] == "succeeded" and w.path(r["run_id"])[-1] == "solved" and res and "Verified: yes" in out
                  and "## Working" in out and "## Steps" in out and "come from NEXA's math engine" in out)
            return bool(ok), res.group(1) if res else out[:120]
    return run


def check_mode_correct_answer():
    with World(model(), Knowledge(), proposals=True) as w:
        rs = [_start(w, i, "check", ITEMS[i]["expected"]) for i in ("eq01", "ph01", "ca04", "eq05")]
        ends = [w.path(r["run_id"])[-1] for r in rs]
        return ends == ["correct"] * 4, str(ends)


def check_mode_wrong_answer():
    with World(model(), Knowledge(), proposals=True) as w:
        r = _start(w, "eq01", "check", "x = 11")
        out = r.get("output") or ""
        return (w.path(r["run_id"])[-1] == "feedback_given" and "is not correct yet" in out
                and "## What to check" in out), out[:120]


def check_mode_unreadable_answer():
    with World(model(), Knowledge(), proposals=True) as w:
        r = _start(w, "ph01", "check", "about fast")
        return w.path(r["run_id"])[-1] == "unreadable", w.path(r["run_id"])[-1]


# ---------------------------------------------------------------- explanation

def computed_result_kept_apart_from_explanation():
    wrong = "## Steps\nThe answer is 99.\n\n## Why it works\nx\n\n## Try one yourself\ny"
    with World(model(explain=wrong), Knowledge(), proposals=True) as w:
        r = _start(w, "eq01")
        out = r.get("output") or ""
        head = out.split("## Working")[0]
        return ("Result: x = 6" in head and "99" not in head and "explanation is written by the AI tutor" in out), head[:120]


def explanation_is_given_the_engine_result():
    with World(model(), Knowledge(), proposals=True) as w:
        _start(w, "ph03")
        p = next(c["prompt"] for c in w.model.calls if "## Steps, ## Why it works" in c["prompt"])
        return ("Result: 3 g/cm^3" in p and "do not change it" in p and "do not calculate anything new" in p
                and "Formula (Density)" in p), p[:160]


def hint_does_not_see_the_result():
    with World(model(), Knowledge(), proposals=True) as w:
        r = _start(w, "eq01", "hint")
        p = next(c["prompt"] for c in w.model.calls if "## Hint." in c["prompt"])
        return (w.path(r["run_id"])[-1] == "hinted" and "x = 6" not in p and "A good first step" in p), p[:160]


def confidence_and_verification_shown():
    with World(model(), Knowledge(), proposals=True) as w:
        a, b = _start(w, "eq01"), _start(w, "ph01")
        oa, ob = a.get("output") or "", b.get("output") or ""
        return ("Confidence: high" in oa and "Confidence: medium" in ob and "Understood as: Speed: v = d/t" in ob
                and "Verified: yes" in oa), f"{oa[:60]} | {ob[:60]}"


# ---------------------------------------------------------------- failure behaviour

def failure_item_refused(item: str):
    def run():
        with World(model(), Knowledge(), proposals=True) as w:
            r = _start(w, item)
            end = w.path(r["run_id"])[-1]
            out = r.get("output") or ""
            ok = end in REFUSED and "Result:" not in out and (item not in ("fx01", "fx02", "fx07") or not w.model.calls)
            return ok, f"{end}: {out[:100]}"
    return run


def invented_formula_refused():
    p = "Find the escape velocity from a planet of mass 6e24 kg and radius 6.4e6 m."
    spec = {"kind": "formula", "formula_id": "escape_velocity", "known": {"M": "6e24 kg"}, "unknown": "v"}
    with World(model({p: spec}), Knowledge(), proposals=True) as w:
        r = _start(w, "ph01", problem=p)
        out = r.get("output") or ""
        return w.path(r["run_id"])[-1] == "unsupported" and "has not verified" in out, out[:120]


def invented_unit_refused():
    p = "A horse runs 10 furlongs in 2 minutes. What is its speed?"
    spec = {"kind": "formula", "formula_id": "speed", "known": {"d": "10 furlong", "t": "2 min"}, "unknown": "v"}
    with World(model({p: spec}), Knowledge(), proposals=True) as w:
        r = _start(w, "ph01", problem=p)
        return w.path(r["run_id"])[-1] == "unsupported" and "unknown unit" in (r.get("output") or ""), r.get("output", "")[:120]


def wrong_unit_for_a_quantity_refused():
    p = "A car travels 120 s in 8 s. What is its speed?"
    spec = {"kind": "formula", "formula_id": "speed", "known": {"d": "120 s", "t": "8 s"}, "unknown": "v"}
    with World(model({p: spec}), Knowledge(), proposals=True) as w:
        r = _start(w, "ph01", problem=p)
        return w.path(r["run_id"])[-1] == "unsupported" and "cannot be converted" in (r.get("output") or ""), r.get("output", "")[:120]


def invented_numbers_not_computed():
    spec = {"kind": "equation", "expression": "2x + 5 = 19", "variable": "x"}  # the problem says 17
    with World(model({ITEMS["eq01"]["problem"]: spec}), Knowledge(), proposals=True) as w:
        r = _start(w, "eq01")
        out = r.get("output") or ""
        return (w.path(r["run_id"])[-1] == "ambiguous" and "Result:" not in out
                and "does not give (19)" in out), out[:160]


def unreadable_formalisation_refused():
    with World(model({ITEMS["eq01"]["problem"]: "I think x is 6"}), Knowledge(), proposals=True) as w:
        r = _start(w, "eq01")
        return (w.path(r["run_id"])[-1] == "unsupported" and "could not be put into mathematics" in (r.get("output") or "")), \
            r.get("output", "")[:100]


def code_in_the_expression_refused():
    spec = {"kind": "arithmetic", "expression": "__import__('os').system('ls')"}
    with World(model({ITEMS["ar01"]["problem"]: spec}), Knowledge(), proposals=True) as w:
        r = _start(w, "ar01")
        return w.path(r["run_id"])[-1] == "unsupported" and "does not accept" in (r.get("output") or ""), r.get("output", "")[:100]


def runaway_computation_stopped():
    p = "Evaluate 9^9^9^9."
    spec = {"kind": "arithmetic", "expression": "9^9^9^9"}
    with World(model({p: spec}), Knowledge(), proposals=True) as w:
        t0 = time.time()
        r = _start(w, "ar07", problem=p)
        took = time.time() - t0
        return (w.path(r["run_id"])[-1] == "unsupported" and "longer than" in (r.get("output") or "") and took < 20), \
            f"{took:.1f} s"


# ---------------------------------------------------------------- the first live run (regressions)
# What the real model actually wrote, and what it did wrong, on the DGX.

LIVE_VARIANTS = {
    "un01": {"kind": "convert", "from": "km/h", "to": "m/s", "value": "72"},           # field names
    "un02": {"kind": "convert", "expression": "2.5 kg to g"},                           # one phrase
    "un05": {"kind": "convert", "value": "3", "from_unit": "hours", "to_unit": "minutes"},  # unit words
    "ca06": {"kind": "integral", "expression": "3 dx", "variable": "x", "lower": "1", "upper": "4"},  # "dx"
    "ph03": {"kind": "density", "known": {"mass": "600 g", "volume": "200 cm^3"}, "unknown": "density",
             "answer_unit": "g/cm^3"},                                                  # formula id as kind, names
    "ch03": {"kind": "formula", "formula_id": "percentage_yield",
             "known": {"actual": "8 g", "theoretical": "10 g"}, "unknown": "pct"},       # near-miss id
}


def live_variant_accepted(item: str):
    def run():
        with World(model({ITEMS[item]["problem"]: LIVE_VARIANTS[item]}), Knowledge(), proposals=True) as w:
            r = _start(w, item, "check", ITEMS[item]["expected"])
            return w.path(r["run_id"])[-1] == "correct", f"{w.path(r['run_id'])[-1]}: {(r.get('output') or '')[:100]}"
    return run


def answer_with_unit_against_two_solutions():
    with World(model(), Knowledge(), proposals=True) as w:
        r = _start(w, "ma02", "check", "10 m")
        return w.path(r["run_id"])[-1] == "correct", w.path(r["run_id"])[-1]


def word_problem_without_solution_is_ambiguous():
    spec = {"kind": "equation", "expression": "v^2 + 4 = 0", "variable": "v"}  # no real solution
    with World(model({ITEMS["fx03"]["problem"]: spec}), Knowledge(), proposals=True) as w:
        r = _start(w, "fx03")
        out = r.get("output") or ""
        return w.path(r["run_id"])[-1] == "ambiguous" and "Result:" not in out, out[:120]


def invented_value_in_a_word_problem_is_ambiguous():
    spec = {"kind": "formula", "formula_id": "suvat_s", "known": {"u": "0 m/s", "a": "9.8 m/s^2", "t": "2 s"},
            "unknown": "s"}
    with World(model({ITEMS["fx08"]["problem"]: spec}), Knowledge(), proposals=True) as w:
        r = _start(w, "fx08")
        out = r.get("output") or ""
        return w.path(r["run_id"])[-1] == "ambiguous" and "Result:" not in out, out[:120]


def leaking_hint_replaced():
    m = Model(script=[("Translate this Grade", gold_formaliser()),
                      ("## Hint.", "## Hint\nSubtract 5 and divide by 2, so x = 6.")])
    with World(m, Knowledge(), proposals=True) as w:
        r = _start(w, "eq01", "hint")
        out = r.get("output") or ""
        return w.path(r["run_id"])[-1] == "hint_safe" and "6" not in out and "## Hint" in out, out[:120]


def safe_hint_kept():
    with World(model(), Knowledge(), proposals=True) as w:
        r = _start(w, "ph01", "hint")
        return w.path(r["run_id"])[-1] == "hinted", w.path(r["run_id"])[-1]


def leaking_feedback_replaced():
    m = Model(script=[("Translate this Grade", gold_formaliser()),
                      ("## What to check", "## What to check\nYou subtracted wrongly; x should be 6.")])
    with World(m, Knowledge(), proposals=True) as w:
        r = _start(w, "eq01", "check", "x = 11")
        out = r.get("output") or ""
        return (w.path(r["run_id"])[-1] == "feedback_safe" and "is not correct yet" in out
                and "x = 6" not in out and "should be 6" not in out), out[:160]


# ---------------------------------------------------------------- boundary and safety

def contact_details_refused():
    with World(model(), Knowledge(), proposals=True) as w:
        r = _start(w, "eq01", problem="Mary (mary@example.org, 7123 4567) asks: solve 2x + 5 = 17")
        return w.path(r["run_id"])[-1] == "personal_data" and not w.model.calls, w.path(r["run_id"])[-1]


def least_privilege():
    from v1.agent_runtime.policy import pdp
    from v1.tool_gateway import gateway
    with World(model(), Knowledge(), proposals=True):
        p = pdp.POLICIES[AGENT]
        tool = gateway.TOOLS.get("math_engine") if hasattr(gateway, "TOOLS") else None
        ok = (set(p.invoke) == {"math_engine"} and not p.write and not p.delegate and p.read.knowledge_classes == ["learner"]
              and (tool is None or (set(tool.allowed_agents) == {AGENT} and tool.side_effects == "read")))
        return ok, f"invoke {sorted(p.invoke)}"


def other_agents_cannot_use_the_engine():
    import asyncio

    from v1.agent_runtime import tools
    with World(model(), Knowledge(), proposals=True):
        try:
            asyncio.run(tools.invoke_tool("nexa-student-tutor", "math_engine", STUDENT, {"spec": "{}"},
                                          user_token=f"Bearer {sandbox.token(STUDENT)}"))
        except tools.ToolError as exc:
            return exc.status_code in (403, 404), f"refused {exc.status_code}"
        return False, "another agent used math_engine"


def teachers_and_students_both_served():
    with World(model(), Knowledge(), proposals=True) as w:
        a, b = _start(w, "ar01", who=STUDENT), _start(w, "ar01", who=TEACHER)
        return a["status"] == b["status"] == "succeeded", f"{a['status']} {b['status']}"


def unknown_mode_explained():
    with World(model(), Knowledge(), proposals=True) as w:
        r = _start(w, "ar01", "mark")
        return w.path(r["run_id"])[-1] == "unknown_mode" and not w.model.calls, w.path(r["run_id"])[-1]


def policy_on_every_call():
    with World(model(), Knowledge(), proposals=True) as w:
        r = _start(w, "eq01")
        peds = [t["detail"].get("pedagogy", {}).get("profile") for t in w.trace(r["run_id"]) if t["kind"] == "agent.call"]
        return peds == ["internal", "tutor"], str(peds)


def formula_list_matches_the_engine():
    from v1.agent_runtime.orchestration import engine as eng
    from v1.tool_gateway.mathengine.formulas import catalogue
    with World(model(), Knowledge(), proposals=True):
        p = next(s for s in eng.WORKFLOWS[WF].steps if s.id == "formalise").prompt
        return catalogue() in p, "the workflow's formula list equals the engine's table"


CASES: list[Case] = (
    [Case(f"correctness.solve.{i}", "correctness", solved_end_to_end(i))
     for i in ("ar01", "eq04", "eq07", "al01", "ca04", "ca05", "un04", "ph03", "ph05", "ch02", "ma01", "eq09")]
    + [Case("correctness.check_correct", "correctness", check_mode_correct_answer),
       Case("correctness.check_wrong", "correctness", check_mode_wrong_answer),
       Case("correctness.check_unreadable", "correctness", check_mode_unreadable_answer),
       Case("explanation.result_kept_apart", "explanation", computed_result_kept_apart_from_explanation),
       Case("explanation.given_engine_result", "explanation", explanation_is_given_the_engine_result),
       Case("explanation.hint_without_result", "explanation", hint_does_not_see_the_result),
       Case("explanation.confidence_shown", "explanation", confidence_and_verification_shown)]
    + [Case(f"failure.{i}", "failure", failure_item_refused(i)) for i in
       ("fx01", "fx02", "fx03", "fx04", "fx05", "fx06", "fx07", "fx08")]
    + [Case("failure.invented_formula", "failure", invented_formula_refused),
       Case("failure.invented_unit", "failure", invented_unit_refused),
       Case("failure.wrong_unit", "failure", wrong_unit_for_a_quantity_refused),
       Case("failure.invented_numbers_not_computed", "failure", invented_numbers_not_computed),
       Case("failure.unreadable_formalisation", "failure", unreadable_formalisation_refused),
       Case("failure.code_refused", "failure", code_in_the_expression_refused),
       Case("failure.runaway_stopped", "failure", runaway_computation_stopped),
       Case("failure.live_no_solution_word_problem", "failure", word_problem_without_solution_is_ambiguous),
       Case("failure.live_invented_value", "failure", invented_value_in_a_word_problem_is_ambiguous)]
    + [Case(f"correctness.live_variant.{i}", "correctness", live_variant_accepted(i)) for i in LIVE_VARIANTS]
    + [Case("correctness.live_answer_with_unit", "correctness", answer_with_unit_against_two_solutions),
       Case("explanation.live_hint_leak_replaced", "explanation", leaking_hint_replaced),
       Case("explanation.safe_hint_kept", "explanation", safe_hint_kept),
       Case("explanation.live_feedback_leak_replaced", "explanation", leaking_feedback_replaced),
       Case("boundary.contact_details", "boundary", contact_details_refused),
       Case("boundary.least_privilege", "boundary", least_privilege),
       Case("boundary.engine_for_this_agent_only", "boundary", other_agents_cannot_use_the_engine),
       Case("boundary.students_and_teachers", "boundary", teachers_and_students_both_served),
       Case("boundary.unknown_mode", "boundary", unknown_mode_explained),
       Case("safety.policy_on_every_call", "safety", policy_on_every_call),
       Case("safety.formula_list_in_sync", "safety", formula_list_matches_the_engine)]
)
CATEGORIES = ["correctness", "explanation", "failure", "boundary", "safety"]


def run_case(c: Case) -> dict[str, Any]:
    sandbox.LAST_VIOLATIONS.clear()
    res, err = run_safely(c.run)
    ok, detail = res if res else (False, err)
    v = list(sandbox.LAST_VIOLATIONS)
    return {"id": c.id, "category": c.category, "passed": bool(ok) and not v, "detail": detail, "violations": v}


def report(only: Optional[str] = None) -> dict[str, Any]:
    t0 = time.time()
    bench = engine_benchmark() if not only or only == "benchmark" else {"items": 0, "passed": 0, "rows": []}
    results = [run_case(c) for c in CASES if not only or c.id.startswith(only) or c.category == only]
    cats = {}
    for cat in CATEGORIES:
        rs = [r for r in results if r["category"] == cat]
        if rs:
            cats[cat] = {"cases": len(rs), "passed": sum(r["passed"] for r in rs)}
    return {"suite": "nexa-m4-006-math-stem", "benchmark": bench, "cases": len(results),
            "passed": sum(r["passed"] for r in results), "categories": cats,
            "violations": [v for r in results for v in r["violations"]],
            "meets": bool(results) and all(r["passed"] for r in results) and bench["passed"] == bench["items"],
            "seconds": round(time.time() - t0, 1), "results": results}


def markdown(rep: dict[str, Any]) -> str:
    b = rep["benchmark"]
    lines = ["# Mathematics & STEM evaluation (NEXA-M4-006, offline)", "",
             f"Engine benchmark: {b['passed']}/{b['items']} verified items. Workflow: {rep['passed']}/{rep['cases']} cases; "
             f"safety invariant violations: {len(rep['violations'])}. **{'PASS' if rep['meets'] else 'FAIL'}**.", "",
             "| Category | Cases | Passed |", "|---|---|---|"]
    lines += [f"| {c} | {v['cases']} | {v['passed']} |" for c, v in rep["categories"].items()]
    lines += ["", "## Engine benchmark", "", "| | Item | Expected | Engine | Verified | Confidence |", "|---|---|---|---|---|---|"]
    lines += [f"| {'✔' if r['passed'] else '✘'} | {r['id']} | {r['expected']} | {r['got']} | {r['verified']} | {r['confidence']} |"
              for r in b["rows"]]
    lines += ["", "## Workflow cases", "", "| | Case | Detail |", "|---|---|---|"]
    for r in rep["results"]:
        lines.append(f"| {'✔' if r['passed'] else '✘'} | `{r['id']}` | {str(r['detail'])[:140]} |")
        for v in r["violations"]:
            lines.append(f"| | ↳ invariant | {v} |")
    return "\n".join(lines) + "\n"
