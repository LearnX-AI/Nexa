"""v0 lesson plans: no Materials section, and the stage times add up to the length asked for.

Hutjena demo check, 17 Dec 2026: a Grade 11 Physics plan listed a Materials section the teacher did not
want, and its stages (5 + 15 + 10 + 10 + 5 = 45) did not fit the lesson length."""
import os
import re

SRC = open(os.path.join(os.path.dirname(__file__), "..", "..", "main.py"), encoding="utf-8").read()
NS = {"re": re}
exec(SRC[SRC.index("_STAGE_TIME_RE = "):SRC.index("def normalize_lesson_plan_format")], NS)
fit = NS["fit_lesson_timings"]

FLOW = """### Introduction / Engagement (5 minutes)
- Show a video of water waves.
### Direct Instruction / Explanation (15 minutes)
- Explain transverse and longitudinal waves.
### Guided Practice (10 minutes)
- Pairs answer questions.
### Independent Practice (10 minutes)
- Calculate f = 1/T.
### Closure / Consolidation (5 minutes)
- Review the key ideas."""


def times(body):
    return [int(x) for x in re.findall(r"\((\d+) minutes\)", body)]


def test_stage_times_are_fitted_to_the_lesson_length():
    out = fit(FLOW, 40)
    assert sum(times(out)) == 40 and len(times(out)) == 5
    assert "Show a video of water waves." in out and out.count("###") == 5
    assert sum(times(fit(FLOW, 60))) == 60


def test_a_plan_that_already_fits_is_unchanged():
    assert fit(FLOW, 45) == FLOW


def test_times_under_the_heading_ranges_and_tables():
    body = ("### Warm-up\nTime: 5-10 minutes\n- Quiz\n### Teach\nTime: 20 min\n- Explain\n"
            "### Practice\nTime: 20 min\n- Work")
    out = fit(body, 40)
    got = [int(x) for x in re.findall(r"Time: (\d+)", out)]
    assert sum(got) == 40 and "5-10" not in out
    table = ("| Stage | Time | Teacher |\n|---|---:|---|\n| Warm-up | 5 min | Ask |\n"
             "| Teach | 20 min | Explain |\n| Practice | 20 min | Guide |")
    got = [int(x) for x in re.findall(r"\| (\d+) min \|", fit(table, 40))]
    assert sum(got) == 40


def test_no_length_or_no_times_leaves_it_alone():
    assert fit(FLOW, None) == FLOW
    assert fit("### A\n- x\n### B\n- y", 40) == "### A\n- x\n### B\n- y"


def test_no_materials_section():
    start = SRC.index("def normalize_lesson_plan_format")
    body = SRC[start:SRC.index("GENERATION_DISCLAIMER = (")]
    assert "## Materials" not in body
    assert "## Materials" not in SRC
