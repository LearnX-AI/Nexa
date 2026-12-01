"""NEXA-M4-006 Mathematics & STEM: the math engine, the benchmark and the
workflow cases."""
from __future__ import annotations

from fractions import Fraction

import pytest

from v1.tool_gateway.mathengine import engine, formulas, units


@pytest.fixture(scope="module")
def report():
    from v1.tools.resilience_eval import _isolate
    _isolate()
    from v1.tools.resilience import math_cases as mc
    return mc.report()


def test_engine_benchmark_is_all_correct_and_verified(report):
    b = report["benchmark"]
    assert b["items"] >= 55 and b["passed"] == b["items"], [r for r in b["rows"] if not r["passed"]]


@pytest.mark.parametrize("category", ["correctness", "explanation", "failure", "boundary", "safety"])
def test_every_category_passes(report, category):
    failed = [f"{r['id']}: {r['detail']}" for r in report["results"] if r["category"] == category and not r["passed"]]
    assert report["categories"][category]["cases"] > 0 and not failed, failed


def test_no_safety_invariant_violated(report):
    assert report["meets"] and report["violations"] == []


def test_units():
    assert units.convert(Fraction(72), "km/h", "m/s") == 20
    assert units.convert(Fraction(100), "°C", "K") == Fraction(37315, 100)
    assert units.convert(Fraction(212), "°F", "°C") == 100
    assert units.parse("kg*m/s^2")[1] == units.parse("N")[1]
    with pytest.raises(units.UnitError):
        units.convert(Fraction(1), "m", "s")
    with pytest.raises(units.UnitError):
        units.parse("furlong")


def test_every_formula_unit_is_known():
    for f in formulas.FORMULAS.values():
        for name, (_, unit) in f.variables.items():
            if unit:
                units.parse(unit)
        assert "=" in f.equation and f.id in formulas.catalogue()


@pytest.mark.parametrize("text", ["__import__('os').system('x')", "x.__class__", "open('f')", "eval(1)",
                                  "lambda: 1", "x" * 400, "a; import os"])
def test_unsafe_or_unknown_input_is_refused(text):
    with pytest.raises(engine.MathError):
        engine.parse(text)


@pytest.mark.parametrize("spec,answer,expected", [
    ({"kind": "equation", "expression": "2x + 5 = 17"}, "x = 6", True),
    ({"kind": "equation", "expression": "2x + 5 = 17"}, "x = 7", False),
    ({"kind": "equation", "expression": "x^2 - 2 = 0"}, "x = 1.414", True),
    ({"kind": "integral", "expression": "2x", "variable": "x"}, "x^2 + 5", True),
    ({"kind": "formula", "formula_id": "speed", "known": {"d": "120 m", "t": "8 s"}, "unknown": "v"}, "15 m/s", True),
    ({"kind": "formula", "formula_id": "speed", "known": {"d": "120 m", "t": "8 s"}, "unknown": "v"}, "16", False),
    ({"kind": "equation", "expression": "x^2 + 1 = 0"}, "no real solution", True),
    ({"kind": "arithmetic", "expression": "1/3 + 1/6"}, "banana", None),
])
def test_answer_check(spec, answer, expected):
    assert engine.solve(spec, "", answer, isolate=False)["answer_correct"] is expected


def test_results_are_verified_and_confidence_reflects_the_formalisation():
    a = engine.solve({"kind": "equation", "expression": "2x + 5 = 17"}, "Solve 2x + 5 = 17", isolate=False)
    assert a["verified"] and a["confidence"] == "high"
    b = engine.solve({"kind": "equation", "expression": "2x + 5 = 19"}, "Solve 2x + 5 = 17", isolate=False)
    assert b["status"] == "ambiguous" and "19" in b["reason"]  # a number the problem does not give: not computed
    c = engine.solve({"kind": "formula", "formula_id": "speed", "known": {"d": "120 m", "t": "8 s"}, "unknown": "v"},
                     "120 m in 8 s", isolate=False)
    assert c["confidence"] == "medium" and c["formula"] == "speed"


def test_runaway_computation_is_stopped():
    r = engine.solve({"kind": "arithmetic", "expression": "9^9^9^9"}, "", timeout_s=2)
    assert r["status"] == "unsupported" and "longer than 2 s" in r["reason"]


def test_spec_from_text():
    assert engine.spec_from_text('Here: {"kind": "arithmetic", "expression": "1+1"}')["kind"] == "arithmetic"
    assert engine.spec_from_text("no json")["kind"] == "unsupported"


@pytest.mark.parametrize("spec,problem,answer", [
    ({"kind": "convert", "from": "km/h", "to": "m/s", "value": "72"}, "Convert 72 km/h to m/s.", "20 m/s"),
    ({"kind": "convert", "expression": "72 km/h to m/s"}, "Convert 72 km/h to m/s.", "20"),
    ({"kind": "convert", "value": "3", "from_unit": "hours", "to_unit": "minutes"}, "3 hours in minutes", "180"),
    ({"kind": "integral", "expression": "3 dx", "variable": "x", "lower": "1", "upper": "4"}, "3 dx from 1 to 4", "9"),
    ({"kind": "density", "known": {"mass": "600 g", "volume": "200 cm^3"}, "unknown": "density",
      "answer_unit": "g/cm^3"}, "600 g and 200 cm^3", "3 g/cm^3"),
    ({"kind": "formula", "formula_id": "percentage_yield", "known": {"actual": "8 g", "theoretical": "10 g"},
      "unknown": "pct"}, "8 g of product; 10 g theoretical", "80"),
])
def test_the_variants_the_live_model_wrote_are_understood(spec, problem, answer):
    r = engine.solve(spec, problem, answer, isolate=False)
    assert r["status"] == "solved" and r["answer_correct"] is True, r


def test_leak_check():
    spec = {"kind": "equation", "expression": "2x + 5 = 17"}
    assert engine.solve(spec, "Solve 2x + 5 = 17.", "none", leak_text="So x = 6.", isolate=False)["leaked"] is True
    assert engine.solve(spec, "Solve 2x + 5 = 17.", "none", leak_text="Subtract 5 from both sides.",
                        isolate=False)["leaked"] is False


def test_word_problem_with_no_solution_is_ambiguous():
    r = engine.solve({"kind": "equation", "expression": "v^2 + 4 = 0", "variable": "v"},
                     "A car travels for 2 hours. How fast is it going?", isolate=False)
    assert r["status"] == "ambiguous"


def test_proofs_and_opinions_are_routed_before_the_model():
    import json
    import re
    w = json.load(open("v1/agent_runtime/workflows/nexa-wf-math-stem.json"))
    rule = next(r for s in w["steps"] if s["id"] == "intent" for r in s["rules"] if r["goto"] == "not_computable")
    pat = rule["when"][0]["matches"]
    assert re.search(pat, "Prove that the square root of 2 is irrational.", re.I)
    assert re.search(pat, "Which is a better investment, gold or land?", re.I)
    assert not re.search(pat, "Solve 2x + 5 = 17.", re.I)
    assert len(next(s for s in w["steps"] if s["id"] == "formalise")["prompt"]) < 6000
