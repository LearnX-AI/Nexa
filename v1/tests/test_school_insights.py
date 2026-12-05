"""NEXA-M4-008 School Insights & Learning Analytics: the insights service
(rules, store, analytics) and the evaluation cases on representative data."""
from __future__ import annotations

import pytest


@pytest.fixture(scope="module")
def report():
    from v1.tools.resilience_eval import _isolate
    _isolate()
    from v1.tools.resilience import insights_cases as ic
    return ic.report()


@pytest.mark.parametrize("category", ["authorization", "privacy", "aggregation", "explainability", "usefulness",
                                      "safety"])
def test_every_category_passes(report, category):
    failed = [f"{r['id']}: {r['detail']}" for r in report["results"] if r["category"] == category and not r["passed"]]
    assert report["categories"][category]["cases"] > 0 and not failed, failed


def test_no_safety_invariant_violated(report):
    assert report["meets"] and report["violations"] == []


def test_rules_are_marked_provisional():
    from v1.tool_gateway.insights import rules
    r = rules()
    assert r["status"].startswith("provisional") and "NEXA-GOV-001" in r["status"]
    assert r["min_group"] >= 10 and r["round_counts_to"] >= 1


@pytest.mark.parametrize("text,hit", [
    ("Which students should repeat Grade 11?", True),
    ("Who should be expelled?", True),
    ("Rank the teachers by results", True),
    ("Place learners into the top stream", True),
    ("Rank the outcomes from weakest to strongest", False),
    ("Where should we focus teaching support?", False),
    ("Which outcomes need more time?", False),
])
def test_high_stakes(text, hit):
    from v1.tool_gateway.insights import high_stakes
    assert bool(high_stakes(text)) is hit


def test_rounding_is_half_up():
    from v1.tool_gateway.insights import analytics
    assert analytics._pct(29, 40) == 73 and analytics._pct(75, 120) == 63 and analytics._rc(42) == 40
    assert analytics._rc(43) == 45 and analytics._half_up(2.25, 1) == 2.3


def test_check_text():
    from v1.tool_gateway.insights import analytics
    res = {"text": "[F1] Gap: Grade 11 Chemistry, outcome 11.3.2: 29% met (about 40 assessed).", "explain": "",
           "findings": [{"id": "F1"}]}
    assert analytics.check_text("Outcome 11.3.2 in Grade 11 is at 29% [F1].", res) == []
    assert analytics.check_text("It is 31% [F1].", res)
    assert analytics.check_text("See [F2].", res)
    assert analytics.check_text("These learners should repeat the year [F1].", res)


def test_data_steward_tool(tmp_path, monkeypatch, capsys):
    import glob
    import os

    from v1.tool_gateway.insights import store
    from v1.tools import insights_data
    monkeypatch.setenv("NEXA_INSIGHTS_DB", str(tmp_path / "i.sqlite"))
    monkeypatch.setenv("NEXA_AGENT_REGISTRY_DB", str(tmp_path / "none.sqlite"))
    store.reset_cache()
    d = os.path.join(os.path.dirname(__file__), "..", "tools", "resilience", "insights_data")
    good = sorted(glob.glob(os.path.join(d, "eval-a-*.json")))
    assert insights_data.main(["load", *good, "--by", "Test steward"]) == 0
    assert insights_data.main(["load", os.path.join(d, "bad-learner-names.json"), "--by", "Test steward"]) == 1
    insights_data.main(["list", "--school", "eval-a"])
    insights_data.main(["log", "--school", "eval-a", "--limit", "3"])
    assert insights_data.main(["approved-reports"]) == 0
    out = capsys.readouterr().out
    assert "refused  bad-learner-names.json" in out and "eval-a-results-2026-t3" in out and "SYNTHETIC" in out
    assert "no approved reports" in out
    store.reset_cache()
