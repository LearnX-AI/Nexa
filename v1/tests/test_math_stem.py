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
    assert b["confidence"] == "medium" and not b["numbers_from_problem"]
    c = engine.solve({"kind": "formula", "formula_id": "speed", "known": {"d": "120 m", "t": "8 s"}, "unknown": "v"},
                     "120 m in 8 s", isolate=False)
    assert c["confidence"] == "medium" and c["formula"] == "speed"


def test_runaway_computation_is_stopped():
    r = engine.solve({"kind": "arithmetic", "expression": "9^9^9^9"}, "", timeout_s=2)
    assert r["status"] == "unsupported" and "longer than 2 s" in r["reason"]


def test_spec_from_text():
    assert engine.spec_from_text('Here: {"kind": "arithmetic", "expression": "1+1"}')["kind"] == "arithmetic"
    assert engine.spec_from_text("no json")["kind"] == "unsupported"
