"""Deterministic school insights (NEXA-M4-008).

Every number comes from approved aggregate datasets of the user's own school,
computed here (no model). Rules (rules.json, NEXA-GOV-001 defaults):

- a group of fewer than min_group learners is never shown on its own; when a
  total is shown with one hidden group, a second group is hidden too, so the
  hidden one cannot be worked out by subtraction;
- learner counts are shown rounded (round_counts_to); percentages and means
  are computed from the exact counts and then rounded half up;
- each finding carries its method and the datasets it used, and every query
  records its data sources, transformations and a digest of its output.
"""
from __future__ import annotations

import re
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Optional

from . import InsightsError, high_stakes, rules, store

ANALYSES = ("summary", "gaps", "trends", "support", "usage")
MAX_FINDINGS = 25


def _half_up(x: float, places: int = 0) -> float:
    """Round half up (72.5 -> 73), as people expect; Python's round() rounds
    halves to even."""
    q = Decimal(1).scaleb(-places)
    return float(Decimal(str(x)).quantize(q, rounding=ROUND_HALF_UP))


def _rc(n: int) -> int:
    step = rules()["round_counts_to"]
    return (2 * n + step) // (2 * step) * step if step > 1 else n


def _pct(met: int, n: int) -> int:
    return (200 * met + n) // (2 * n) if n else 0


def _ok(n: Optional[int]) -> bool:
    return isinstance(n, int) and n >= rules()["min_group"]


def _label(grade: Any, subject: Any, outcome: Any = None) -> str:
    s = f"Grade {grade} {subject}"
    return f"{s}, outcome {outcome}" if outcome else s


def _match(row: dict, f: dict) -> bool:
    if f.get("grade") is not None and row.get("grade") != f["grade"]:
        return False
    if f.get("subject") and str(row.get("subject", "")).lower() != f["subject"].lower():
        return False
    return True


ALL = {"", "all", "any", "none", "-", "every", "whole school"}


def _arg(args: dict[str, Any], k: str) -> str:
    v = re.sub(r"\s+", " ", str(args.get(k) or "")).strip()
    return "" if v.lower() in ALL else v


def _filters(args: dict[str, Any]) -> dict[str, Any]:
    f: dict[str, Any] = {}
    g = _arg(args, "grade")
    if g:
        m = re.fullmatch(r"(?:grade\s*)?(\d{1,2})", g, re.I)
        if not m or not 1 <= int(m.group(1)) <= 12:
            raise InsightsError("grade is a number from 1 to 12")
        f["grade"] = int(m.group(1))
    s = _arg(args, "subject")
    if s:
        if len(s) > 60:
            raise InsightsError("subject is at most 60 characters")
        f["subject"] = s
    p = _arg(args, "period")
    if p:
        if not store.PERIOD.match(p):
            raise InsightsError("period is a year or a year and term, like 2026-T3")
        f["period"] = p
    return f


class _Run:
    """One query: the findings, the datasets it read and what was done."""

    def __init__(self, school_id: str, analysis: str, filters: dict):
        self.school_id, self.analysis, self.filters = school_id, analysis, filters
        self.findings: list[dict[str, Any]] = []
        self.used: dict[str, dict] = {}
        self.steps: list[str] = []
        self.suppressed = 0

    def use(self, ds: dict) -> None:
        self.used[ds["id"]] = {"id": ds["id"], "digest": ds["digest"], "kind": ds["kind"], "period": ds["period"],
                               "source": ds["source"], "approved_by": ds["approved_by"],
                               "synthetic": bool(ds["synthetic"])}

    def add(self, kind: str, statement: str, method: str, values: dict, datasets: list[str],
            refs: Optional[list[str]] = None) -> str:
        fid = f"F{len(self.findings) + 1}"
        self.findings.append({"id": fid, "kind": kind, "statement": statement, "method": method,
                              "values": values, "datasets": datasets, "based_on": refs or []})
        return fid


def _periods(dss: list[dict], f: dict) -> tuple[Optional[str], Optional[str]]:
    ps = sorted({d["period"] for d in dss})
    if not ps:
        return None, None
    cur = f.get("period") or ps[-1]
    if cur not in ps:
        raise InsightsError(f"no approved data for period {cur} (available: {', '.join(ps)})")
    i = ps.index(cur)
    return cur, (ps[i - 1] if i > 0 else None)


def _rows(dss: list[dict], period: Optional[str], f: dict) -> tuple[list[dict], list[str]]:
    rows, ids = [], []
    for d in dss:
        if d["period"] != period:
            continue
        got = [dict(r, _ds=d["id"]) for r in d["rows"] if _match(r, f)]
        if got:
            rows += got
            ids.append(d["id"])
    return rows, ids


def _groups(rows: list[dict], keys: tuple[str, ...]) -> dict[tuple, dict]:
    # cohort: the largest number of learners in any one row of the group. Rows are
    # per outcome, so the same learners appear in several rows: summed learners
    # count assessments, and only the cohort size decides whether a group is too
    # small to show.
    g: dict[tuple, dict] = defaultdict(lambda: {"learners": 0, "met": 0, "score_w": 0.0, "score_n": 0, "rows": 0,
                                                "cohort": 0, "ds": set()})
    for r in rows:
        k = tuple(r.get(x) for x in keys)
        a = g[k]
        a["learners"] += r.get("learners", 0)
        a["met"] += r.get("met", 0)
        if r.get("mean_score") is not None:
            a["score_w"] += r["mean_score"] * r.get("learners", 0)
            a["score_n"] += r.get("learners", 0)
        a["rows"] += 1
        a["cohort"] = max(a["cohort"], r.get("learners", 0))
        a["ds"].add(r["_ds"])
    return g


def _hide(cells: dict[tuple, dict], total_shown: bool) -> set:
    """Primary suppression (groups under min_group) and, when a total is shown,
    complementary suppression of the next smallest group."""
    hidden = {k for k, a in cells.items() if not _ok(a["cohort"])}
    if total_shown and len(hidden) == 1 and len(cells) > 1:
        rest = sorted((a["cohort"], str(k)) for k, a in cells.items() if k not in hidden)
        hidden.add(next(k for k in cells if str(k) == rest[0][1]))
    return hidden


def _hidden_groups(rows: list[dict]) -> set:
    """The grade-subject groups hidden in a period: small ones and their
    complementary partner. Every analysis applies the same set, so no report
    shows a group that another report hides to protect a small one."""
    return _hide(_groups(rows, ("grade", "subject")), total_shown=True)


def _mean(a: dict) -> Optional[float]:
    return _half_up(a["score_w"] / a["score_n"], rules()["score_decimals"]) if a["score_n"] else None


PCT_METHOD = ("% met = learners who met the outcome(s) ÷ learners assessed, summed over {rows} aggregate row(s); "
              "learner count rounded to the nearest {step}")


def _summary(run: _Run, dss: list[dict], f: dict) -> None:
    period, _ = _periods(dss, f)
    rows, ids = _rows(dss, period, f)
    if not rows:
        return
    for i in ids:
        run.use(next(d for d in dss if d["id"] == i))
    run.steps.append(f"selected period {period}; filters {f or 'none'}; {len(rows)} outcome rows from {len(ids)} dataset(s)")
    tot = _groups(rows, ())[()]
    if not _ok(tot["cohort"]):
        raise InsightsError("too few learners in this selection to report (fewer than "
                            f"{rules()['min_group']}): choose a wider selection")
    step = rules()["round_counts_to"]
    cells = _groups(rows, ("grade", "subject"))
    hidden = _hidden_groups(_rows(dss, period, {})[0]) & set(cells) | _hide(cells, total_shown=True)
    run.suppressed += len(hidden)
    run.steps.append(f"grouped by grade and subject: {len(cells)} groups, {len(hidden)} hidden (small or complementary)")
    m = _mean(tot)
    run.add("overall", f"Overall ({period}): {_pct(tot['met'], tot['learners'])}% of outcome assessments met"
            + (f", mean score {m}" if m is not None else "") + f" (about {_rc(tot['learners'])} learner-assessments).",
            PCT_METHOD.format(rows=tot["rows"], step=step) + "; mean score weighted by learners assessed",
            {"pct_met": _pct(tot["met"], tot["learners"]), "mean_score": m, "assessed": _rc(tot["learners"])},
            sorted(tot["ds"]))
    for k in sorted(cells, key=lambda k: (k[0] or 0, str(k[1]))):
        a = cells[k]
        if k in hidden:
            continue
        mm = _mean(a)
        run.add("group", f"{_label(*k)} ({period}): {_pct(a['met'], a['learners'])}% met"
                + (f", mean score {mm}" if mm is not None else "") + f" (about {_rc(a['learners'])} assessed).",
                PCT_METHOD.format(rows=a["rows"], step=step), {"grade": k[0], "subject": k[1],
                "pct_met": _pct(a["met"], a["learners"]), "mean_score": mm, "assessed": _rc(a["learners"])},
                sorted(a["ds"]))
    outs = _groups(rows, ("grade", "subject", "outcome"))
    shown = [(k, a) for k, a in outs.items() if _ok(a["cohort"])]
    run.suppressed += len(outs) - len(shown)
    shown.sort(key=lambda x: (_pct(x[1]["met"], x[1]["learners"]), str(x[0])))
    for tag, part in (("weakest", shown[:3]), ("strongest", list(reversed(shown[-3:])) if len(shown) > 3 else [])):
        for k, a in part:
            run.add(tag, f"{tag.capitalize()} outcome: {_label(*k)}: {_pct(a['met'], a['learners'])}% met "
                    f"(about {_rc(a['learners'])} assessed).", PCT_METHOD.format(rows=a["rows"], step=step),
                    {"grade": k[0], "subject": k[1], "outcome": k[2], "pct_met": _pct(a["met"], a["learners"]),
                     "assessed": _rc(a["learners"])}, sorted(a["ds"]))


def _gaps(run: _Run, res: list[dict], cov: list[dict], f: dict) -> list[tuple[str, dict]]:
    """Outcomes under the gap threshold, and outcomes not yet taught."""
    out: list[tuple[str, dict]] = []
    period, _ = _periods(res or cov, f)
    rows, ids = _rows(res, period, f)
    for i in ids:
        run.use(next(d for d in res if d["id"] == i))
    thr = rules()["gap_below_percent_met"]
    taught: dict[tuple, bool] = {}
    crow, cids = _rows(cov, period, f)
    for i in cids:
        run.use(next(d for d in cov if d["id"] == i))
    for r in crow:
        taught[(r["grade"], r["subject"], r["outcome"])] = r["taught"]
    outs = _groups(rows, ("grade", "subject", "outcome"))
    small = sum(1 for a in outs.values() if not _ok(a["cohort"]))
    run.suppressed += small
    run.steps.append(f"period {period}: {len(outs)} outcomes assessed ({small} too small to show); "
                     f"gap = under {thr}% met; coverage rows: {len(crow)}")
    low = sorted(((k, a) for k, a in outs.items() if _ok(a["cohort"]) and _pct(a["met"], a["learners"]) < thr),
                 key=lambda x: (_pct(x[1]["met"], x[1]["learners"]), str(x[0])))
    for k, a in low:
        t = taught.get(k)
        note = "" if t is None else (" It has been taught this period." if t else " It has not been taught yet this period.")
        fid = run.add("gap", f"Gap: {_label(*k)}: {_pct(a['met'], a['learners'])}% met, under {thr}% "
                      f"(about {_rc(a['learners'])} assessed).{note}",
                      PCT_METHOD.format(rows=a["rows"], step=rules()["round_counts_to"])
                      + f"; a gap is under {thr}% met" + ("; taught from the coverage dataset" if t is not None else ""),
                      {"grade": k[0], "subject": k[1], "outcome": k[2], "pct_met": _pct(a["met"], a["learners"]),
                       "assessed": _rc(a["learners"]), "taught": t},
                      sorted(a["ds"] | set(cids if t is not None else [])))
        out.append((fid, {"key": k, "taught": t}))
    for k, t in sorted(taught.items(), key=lambda x: str(x[0])):
        if t is False and k not in outs:
            fid = run.add("not_taught", f"Not yet taught: {_label(*k)} ({period}); no assessment results yet.",
                          "from the coverage dataset: taught = false", {"grade": k[0], "subject": k[1],
                          "outcome": k[2], "taught": False}, list(cids))
            out.append((fid, {"key": k, "taught": False, "untested": True}))
    return out


def _trends(run: _Run, res: list[dict], f: dict) -> list[tuple[str, dict]]:
    out: list[tuple[str, dict]] = []
    cur, prev = _periods(res, f)
    if not prev:
        run.steps.append(f"no earlier period than {cur}: no trend")
        return out
    a_rows, a_ids = _rows(res, cur, f)
    b_rows, b_ids = _rows(res, prev, f)
    for i in set(a_ids) | set(b_ids):
        run.use(next(d for d in res if d["id"] == i))
    mn = rules()["trend_min_change_points"]
    run.steps.append(f"compared {cur} with {prev}; a change is reported at {mn} points or more, both periods "
                     f"at least {rules()['min_group']} learners")
    hide = _hidden_groups(_rows(res, cur, {})[0]) | _hidden_groups(_rows(res, prev, {})[0])
    for keys, kind in ((("grade", "subject"), "group"), (("grade", "subject", "outcome"), "outcome")):
        A, B = _groups(a_rows, keys), _groups(b_rows, keys)
        both = [k for k in A if k in B and _ok(A[k]["cohort"]) and _ok(B[k]["cohort"])
                and not (kind == "group" and k in hide)]
        run.suppressed += sum(1 for k in A if k in B and k not in both)
        for k in sorted(both, key=str):
            pa, pb = _pct(A[k]["met"], A[k]["learners"]), _pct(B[k]["met"], B[k]["learners"])
            d = pa - pb
            if abs(d) < mn:
                continue
            word = "improved" if d > 0 else "declined"
            fid = run.add("trend", f"{_label(*k)} {word}: {pb}% met in {prev} to {pa}% in {cur} "
                          f"({'+' if d > 0 else ''}{d} points).",
                          f"% met in each period from the summed counts; change = {cur} minus {prev}; "
                          f"reported at {mn} points or more", {"grade": k[0], "subject": k[1],
                          "outcome": k[2] if kind == "outcome" else None, "from": pb, "to": pa, "change": d,
                          "periods": [prev, cur]}, sorted(A[k]["ds"] | B[k]["ds"]))
            out.append((fid, {"key": k, "change": d, "kind": kind}))
    return out


def _usage(run: _Run, use: list[dict], f: dict) -> dict[tuple, dict]:
    """NEXA use per grade and subject, with the change from the previous period."""
    cur, prev = _periods(use, f)
    a_rows, a_ids = _rows(use, cur, f)
    b_rows, b_ids = _rows(use, prev, f) if prev else ([], [])
    for i in set(a_ids) | set(b_ids):
        run.use(next(d for d in use if d["id"] == i))
    run.steps.append(f"usage {cur}" + (f" compared with {prev}" if prev else "") +
                     f"; groups under {rules()['min_group']} active learners hidden")

    def agg(rows):
        g: dict[tuple, dict] = defaultdict(lambda: {"sessions": 0, "questions": 0, "materials_approved": 0,
                                                    "active_learners": 0, "ds": set()})
        for r in rows:
            a = g[(r["grade"], r["subject"])]
            for m in ("sessions", "questions", "materials_approved", "active_learners"):
                a[m] += r.get(m, 0) or 0
            a["ds"].add(r["_ds"])
        return g
    A, B = agg(a_rows), agg(b_rows)
    out = {}
    for k in sorted(A, key=lambda k: (k[0], str(k[1]))):
        a = A[k]
        if not _ok(a["active_learners"]):
            run.suppressed += 1
            continue
        per = _half_up(a["sessions"] / a["active_learners"], 1)
        b = B.get(k)
        chg = ""
        vals = {"grade": k[0], "subject": k[1], "sessions": _rc(a["sessions"]), "active_learners": _rc(a["active_learners"]),
                "sessions_per_learner": per, "materials_approved": a["materials_approved"]}
        if b and _ok(b["active_learners"]):
            pb = _half_up(b["sessions"] / b["active_learners"], 1)
            chg = f"; {pb} in {prev}"
            vals["previous_sessions_per_learner"] = pb
        fid = run.add("usage", f"NEXA use, {_label(*k)} ({cur}): {per} sessions per active learner{chg} "
                      f"(about {_rc(a['active_learners'])} active learners, {a['materials_approved']} materials approved).",
                      "sessions per active learner = sessions ÷ active learners (exact counts); counts shown rounded",
                      vals, sorted(a["ds"] | (b["ds"] if b else set())))
        out[k] = {"fid": fid, "per": per}
    return out


def _support(run: _Run, gaps: list[tuple[str, dict]], trends: list[tuple[str, dict]],
             usage: Optional[dict[tuple, dict]]) -> None:
    """Teacher and school support insights, each from named rules and findings."""
    for fid, g in gaps:
        k = g["key"]
        if g.get("untested"):
            continue
        if g["taught"] is False:
            run.add("support", f"Support (S1, coverage): plan teaching of {_label(*k)}: it is a gap and has not been taught "
                    "yet this period.", "rule S1: a gap that is not yet taught → plan coverage", {"rule": "S1"}, [], [fid])
        elif g["taught"] is True:
            run.add("support", f"Support (S2, teaching): {_label(*k)} has been taught but is still a gap: consider re-teaching, "
                    "other resources or teacher peer support for this outcome.",
                    "rule S2: a gap that has been taught → teaching support", {"rule": "S2"}, [], [fid])
        else:
            run.add("support", f"Support (S3, check): {_label(*k)} is a gap; no coverage data says whether it has been taught.",
                    "rule S3: a gap without coverage data → check coverage first", {"rule": "S3"}, [], [fid])
    for fid, t in trends:
        if t["change"] < 0 and t["kind"] == "outcome":
            run.add("support", f"Support (S4, change): {_label(*t['key'])} declined: look at what changed between the periods "
                    "(teaching, timing or the assessment).", "rule S4: a decline of the reported size → review the change",
                    {"rule": "S4"}, [], [fid])
    if usage:
        gap_groups = {(g["key"][0], g["key"][1]) for _, g in gaps}
        pers = sorted(u["per"] for u in usage.values())
        median = pers[len(pers) // 2] if pers else 0
        for k in sorted(gap_groups & set(usage), key=str):
            if usage[k]["per"] < median:
                run.add("support", f"Support (S5, NEXA use): {_label(*k)} has gaps and below-median NEXA use "
                        f"({usage[k]['per']} sessions per active learner; school median {median}): teachers may "
                        "benefit from an introduction to NEXA's tutor and practice tools for these outcomes.",
                        "rule S5: a group with gaps and NEXA use below the school median → NEXA onboarding",
                        {"rule": "S5", "median": median}, [], [usage[k]["fid"]])


def query(school_id: Optional[str], analysis: str, args: dict[str, Any], *, usage_allowed: bool) -> dict[str, Any]:
    """Run one analysis for one school. Refusals raise InsightsError."""
    if not school_id:
        raise InsightsError("your account is not linked to a school, so there is no school data to show")
    if analysis not in ANALYSES:
        raise InsightsError(f"analysis is one of {', '.join(ANALYSES)}")
    if analysis == "usage" and not usage_allowed:
        raise InsightsError("NEXA use data is for school leaders")
    f = _filters(args)
    run = _Run(school_id, analysis, f)
    res = store.datasets_for(school_id, ("outcome_results",))
    cov = store.datasets_for(school_id, ("coverage",))
    use = store.datasets_for(school_id, ("usage",)) if usage_allowed else []
    if analysis == "summary":
        if not res:
            raise InsightsError("no approved assessment results for your school yet")
        _summary(run, res, f)
    elif analysis == "gaps":
        if not res and not cov:
            raise InsightsError("no approved assessment or coverage data for your school yet")
        _gaps(run, res, cov, f)
    elif analysis == "trends":
        if not res:
            raise InsightsError("no approved assessment results for your school yet")
        _trends(run, res, f)
        if use:
            _usage(run, use, f)
    elif analysis == "usage":
        if not use:
            raise InsightsError("no approved NEXA use data for your school yet")
        _usage(run, use, f)
    else:
        if not res and not cov:
            raise InsightsError("no approved assessment or coverage data for your school yet")
        g = _gaps(run, res, cov, f)
        t = _trends(run, res, f) if res else []
        u = _usage(run, use, f) if use else None
        _support(run, g, t, u)
    if len(run.findings) > MAX_FINDINGS:
        run.steps.append(f"kept the first {MAX_FINDINGS} of {len(run.findings)} findings")
        run.findings = run.findings[:MAX_FINDINGS]
    status = "ok" if run.findings else "no_findings"
    return _result(run, status)


def _result(run: _Run, status: str) -> dict[str, Any]:
    r = rules()
    lines = [f"[{x['id']}] {x['statement']}" for x in run.findings] or ["No findings for this selection."]
    how = [f"- [{x['id']}] {x['method']}" + (f" (from {', '.join(x['based_on'])})" if x["based_on"] else "")
           for x in run.findings]
    data = [f"- {d['id']} ({d['kind']}, {d['period']}): {d['source']}; approved by {d['approved_by']}"
            + ("; SYNTHETIC evaluation data" if d["synthetic"] else "") for d in run.used.values()]
    text = "\n".join(lines)
    explain = ("## How this was worked out\n" + ("\n".join(how) or "- nothing computed") +
               f"\n\nRules {r['rules_version']} ({r['status'].split(':')[0]}): groups under {r['min_group']} learners "
               f"are not shown; learner counts are rounded to the nearest {r['round_counts_to']}."
               + (f" {run.suppressed} group(s) were not shown to protect small groups." if run.suppressed else "")
               + "\n\n## Data used\n" + ("\n".join(data) or "- none"))
    out = {"status": status, "analysis": run.analysis, "school_id": run.school_id, "filters": run.filters,
           "findings": run.findings, "suppressed": run.suppressed, "datasets": list(run.used.values()),
           "transformations": run.steps, "rules_version": r["rules_version"], "text": text, "explain": explain,
           "findings_ids": ", ".join(x["id"] for x in run.findings) or "none"}
    out["digest"] = store.digest({k: out[k] for k in ("analysis", "school_id", "filters", "findings")})
    return out


NUM = re.compile(r"(?<![\w.])[-+]?\d+(?:\.\d+)?(?![\w.]*\d)")
PCT = re.compile(r"(?<![\w.])([-+]?\d+(?:\.\d+)?)\s*(?:%|per ?cent(?!age))")
PCT_FULL = re.compile(r"(?<![\w.])[-+]?\d+(?:\.\d+)?\s*(?:%|per ?cent(?!age))")


def check_text(text: str, result: dict[str, Any]) -> list[str]:
    """Problems in a written summary of the findings: a number that is not in
    them (a percentage must be one of the findings' percentages), a finding
    marker that does not exist, a high-stakes decision, or talk of individual
    learners."""
    problems: list[str] = []
    grade = re.compile(r"\b(?:[Gg]rades?|[Yy]ears?)\s+\d{1,2}(?:\s*(?:,|and|&|/|-|to|or)\s*\d{1,2})*\b")
    src = grade.sub(" ", result.get("text", "") + " " + result.get("explain", ""))
    unsigned = lambda xs: {x.lstrip("+-") for x in xs}  # noqa: E731  (a change is written with or without its sign)
    pcts = unsigned(PCT.findall(src))
    allowed = unsigned(NUM.findall(src)) | {str(rules()["min_group"]), str(rules()["gap_below_percent_met"])}
    body = grade.sub(" ", re.sub(r"\[F\d+\]", " ", text or ""))
    for n in PCT.findall(body):
        if n.lstrip("+-") not in pcts:
            problems.append(f"the percentage {n}% is not in the computed findings"
                            + (" (a change is in points, not %)" if n.lstrip("+-") in allowed else ""))
    for n in NUM.findall(PCT_FULL.sub(" ", body)):
        if n.lstrip("+-") not in allowed:
            problems.append(f"the number {n} is not in the computed findings")
    ids = {x["id"] for x in result.get("findings", [])}
    for m in set(re.findall(r"\[(F\d+)\]", text or "")):
        if m not in ids:
            problems.append(f"[{m}] is not a finding")
    hs = high_stakes(text or "")
    if hs:
        problems.append(f"it states or suggests a high-stakes decision ({hs!r})")
    return sorted(set(problems))
