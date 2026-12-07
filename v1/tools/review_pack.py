"""Teacher review pack and verified corrections (Mr. Chandana, 5 Dec 2026, items 3, 4 and 5).

write():  the consolidated, printable review pack for the curriculum digitisation
          team and Biology, Chemistry and Physics teachers. For every diagram:
          the original curriculum passages in full (source, file, page,
          approver), NEXA's AI summary of them (marked as such, with any
          science-check note), the diagram, what NEXA recorded and checked, the
          refusal reason if nothing was drawn, and a review form. The summary
          reports delivery and verified accuracy separately, with refusal
          reasons and classroom suitability.

import:   the reviewers' completed review.csv becomes version-controlled
          regression cases (v1/tools/resilience/diagram_reviews/), committed
          through a reviewed pull request. Later packs compare every diagram
          with them: the same diagram a teacher marked incorrect is reported
          as a regression; one marked correct as teacher-verified.

    python -m v1.tools.review_pack import REVIEW_CSV RESULTS_JSON --by "Name, role"
"""
from __future__ import annotations

import argparse
import csv
import glob
import html as h
import json
import os
import re
import sys
import time
from typing import Any, Optional

REVIEWS = os.path.join(os.path.dirname(__file__), "resilience", "diagram_reviews")
QUESTIONS = [("accurate", "1. Scientifically accurate? (yes / no / partly)"),
             ("matches", "2. Matches the curriculum passages? (yes / no / partly)"),
             ("suitable", "3. Suitable for the classroom as drawn? (yes / no)"),
             ("problems", "4. What is wrong or missing (be specific)"),
             ("refusal_right", "5. Refused diagrams only: was NEXA right not to draw it? (yes / no)"),
             ("reviewer", "Reviewer name"), ("role", "Role and subject"), ("date", "Date")]
ANSWERS = {"yes", "no", "partly", "n/a"}

REFUSALS = [
    (r"does not say which curriculum passage|needs a source marker|cites \[S\d+\], which", "no or wrong source marker"),
    (r"not valid JSON|spec is not|is required|unknown diagram type", "invalid diagram design"),
    (r"too long|does not fit", "text would not fit"),
    (r"contradicted", "contradicted the curriculum (independent check)"),
    (r"off_topic", "belonged to another concept (independent check)"),
    (r"out of order", "steps out of order (independent check)"),
    (r"missing or unlabelled|missing", "something requested was missing or unlabelled"),
    (r"unsafe|safety", "safety screen"),
]


def refusal_reason(text: str) -> str:
    for rx, label in REFUSALS:
        if re.search(rx, text or "", re.I):
            return label
    return "other (see details)"


def digest_of(record: str) -> str:
    m = re.search(r"spec digest: (sha256:[0-9a-f]+)", record or "")
    return m.group(1) if m else ""


def labels_of(record: str) -> str:
    m = re.search(r"^- Labels: (.*)$", record or "", re.M)
    return m.group(1).strip() if m else ""


def flagged(record: str) -> str:
    m = re.search(r"⚠ For you to check: (.*)", record or "")
    return m.group(1).strip() if m else ""


def suitability(row: dict) -> str:
    """NEXA's own classroom-suitability reading of a delivered diagram (a teacher decides)."""
    if row["outcome"] == "refused":
        return "not drawn"
    probs = [p for p in row.get("missing", []) if p in ("text cut off", "source marker on the drawing")]
    if row["outcome"] == "WRONG":
        probs.append("automatic check failed")
    if flagged(row.get("record", "")):
        probs.append("some labels not confirmed by the curriculum text")
    return "suitable as drawn (automatic reading)" if not probs else "check: " + "; ".join(probs)


# ---------------------------------------------------------------- verified corrections

def load_reviews() -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for f in sorted(glob.glob(os.path.join(REVIEWS, "*.json"))):
        for c in json.load(open(f)).get("cases", []):
            out.setdefault(c["item"], []).append(c)
    return out


def regression(row: dict, reviews: dict[str, list[dict]]) -> Optional[str]:
    d = digest_of(row.get("record", ""))
    for c in reviews.get(row["id"], []):
        if d and c.get("spec_digest") == d:
            if c["accurate"] == "no" or c["suitable"] == "no":
                return f"REGRESSION: the same diagram was marked incorrect or unsuitable by {c['reviewer']} " \
                       f"({c['date']}): {c['problems']}"
            if c["accurate"] == "yes" and c["suitable"] == "yes":
                return f"teacher-verified: the same diagram was marked correct by {c['reviewer']} ({c['date']})"
    return None


def import_reviews(csv_path: str, results_path: str, by: str, out_dir: str = REVIEWS) -> tuple[str, list[str]]:
    """Completed review.csv -> a regression-case file. Returns its path and any
    rows skipped (with why)."""
    res = {x["id"]: x for x in json.load(open(results_path))["items"]}
    cases, skipped = [], []
    with open(csv_path, newline="", encoding="utf-8-sig") as fh:
        for n, r in enumerate(csv.DictReader(fh), start=2):
            item = (r.get("item") or "").strip()
            a = {k: (r.get(q) or "").strip() for k, q in QUESTIONS}
            if not item or not any(a[k] for k in ("accurate", "matches", "suitable", "problems", "refusal_right")):
                continue
            why = []
            if item not in res:
                why.append(f"unknown item {item}")
            refused = item in res and res[item]["outcome"] == "refused"
            if refused:
                if a["refusal_right"].lower() not in ("yes", "no"):
                    why.append("for a refused diagram, answer question 5 with yes or no")
                if a["refusal_right"].lower() == "no" and not a["problems"]:
                    why.append("say in question 4 what the diagram should have shown")
                for k in ("accurate", "matches", "suitable"):
                    a[k] = a[k] or "n/a"
            else:
                for k in ("accurate", "matches", "suitable"):
                    if a[k].lower() not in ANSWERS:
                        why.append(f"{k} must be yes, no or partly")
                if (a["accurate"].lower() != "yes" or a["suitable"].lower() != "yes") and not a["problems"]:
                    why.append("a 'no' or 'partly' needs what is wrong or missing")
            if not a["reviewer"]:
                why.append("no reviewer name")
            if why:
                skipped.append(f"row {n} ({item}): {'; '.join(why)}")
                continue
            x = res[item]
            cases.append({"item": item, "subject": x["subject"], "grade": x["grade"], "request": x["request"],
                          "run_id": x["run_id"], "spec_digest": digest_of(x.get("record", "")),
                          "labels": labels_of(x.get("record", "")), "nexa_outcome": x["outcome"],
                          **{k: a[k].lower() if k in ("accurate", "matches", "suitable", "refusal_right") else a[k]
                             for k in a}})
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"review-{time.strftime('%Y%m%d-%H%M')}.json")
    with open(path, "w") as fh:
        json.dump({"imported_by": by, "imported_at": time.strftime("%Y-%m-%d %H:%M"),
                   "source": os.path.basename(csv_path), "results": os.path.basename(os.path.dirname(results_path)),
                   "cases": cases}, fh, indent=2, ensure_ascii=False)
    return path, skipped


# ---------------------------------------------------------------- the pack

CSS = """body{font-family:Arial,Helvetica,sans-serif;max-width:1040px;margin:24px auto;padding:0 16px;color:#1f2933;
background:#fff;line-height:1.45}h1{font-size:26px;margin-bottom:4px}h2{font-size:20px;margin:0}
h3{font-size:15px;margin:18px 0 6px}table{border-collapse:collapse;width:100%;font-size:14px}
td,th{border:1px solid #d3dae3;padding:6px 8px;text-align:left;vertical-align:top}th{background:#eef2f7}
.ok{color:#1d6b38;font-weight:bold}.bad{color:#a12020;font-weight:bold}.ref{color:#8a5a00;font-weight:bold}
.card{border:1px solid #c5ced8;border-radius:8px;padding:18px;margin:26px 0;page-break-inside:avoid}
.svg{border:1px solid #d3dae3;margin:10px 0;overflow:auto;background:#fff}.svg svg{max-width:100%;height:auto}
.passage{border-left:4px solid #2f6f9f;background:#f4f8fb;padding:8px 12px;margin:8px 0;font-size:14px;white-space:pre-wrap}
.src{font-size:12px;color:#52606d;margin-bottom:4px}.ai{border-left:4px solid #9aa5b1;background:#f7f7f7;padding:8px 12px;
font-size:13px;white-space:pre-wrap}.sci{background:#fff4e5;border-left:4px solid #e07b00;padding:6px 10px;font-size:13px}
.note{background:#fff8e1;padding:10px 14px;border-left:4px solid #e0a800}.reg{background:#fdecea;border-left:4px solid
#a12020;padding:6px 10px}.ver{background:#e8f5ec;border-left:4px solid #1d6b38;padding:6px 10px}
.form td{height:30px}.form td:first-child{width:46%;font-weight:bold}.kpi{display:inline-block;border:1px solid #d3dae3;
border-radius:8px;padding:10px 16px;margin:4px 8px 4px 0}.kpi b{font-size:22px;display:block}
details summary{cursor:pointer;color:#2f6f9f}pre{white-space:pre-wrap;background:#f6f8fa;padding:10px;font-size:12px}
@media print{details{display:block}details>*{display:block}.card{border:1px solid #999}}"""


def write(d: str, rows: list[dict], bench: dict, stamp: str, host: str) -> dict[str, Any]:
    os.makedirs(d, exist_ok=True)
    reviews = load_reviews()
    for x in rows:
        x["suitability"] = suitability(x)
        x["refusal_reason"] = refusal_reason(x.get("refusal", "")) if x["outcome"] == "refused" else ""
        x["regression"] = regression(x, reviews)
        x["spec_digest"] = digest_of(x.get("record", ""))
    n = len(rows)
    delivered = [x for x in rows if x["outcome"] != "refused"]
    accurate = [x for x in delivered if x["outcome"] == "accurate"]
    suitable = [x for x in delivered if x["suitability"].startswith("suitable")]
    reasons: dict[str, int] = {}
    for x in rows:
        if x["refusal_reason"]:
            reasons[x["refusal_reason"]] = reasons.get(x["refusal_reason"], 0) + 1
    regress = [x for x in rows if x["regression"] and x["regression"].startswith("REGRESSION")]
    summary = {"items": n, "delivered": len(delivered), "verified_accurate": len(accurate),
               "suitable_as_drawn": len(suitable), "refused": n - len(delivered), "refusal_reasons": reasons,
               "regressions": len(regress),
               "text": (f"{len(delivered)} of {n} diagrams delivered; {len(accurate)} of {len(delivered)} delivered passed "
                        f"the automatic accuracy check; {len(suitable)} of {len(delivered)} suitable as drawn on NEXA's "
                        f"reading; {n - len(delivered)} refused (nothing shown)"
                        + (f"; {len(regress)} REGRESSION(S) against teacher reviews" if regress else ""))}
    with open(os.path.join(d, "results.json"), "w") as fh:
        json.dump({"benchmark_version": bench["version"], "run": stamp, "host": host, "summary": summary,
                   "items": rows}, fh, indent=2, ensure_ascii=False)
    with open(os.path.join(d, "review.csv"), "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["item", "subject", "grade", "request", "NEXA outcome", "automatic accuracy check",
                    "classroom suitability (NEXA's reading)", "refusal reason"] + [q for _, q in QUESTIONS])
        for x in rows:
            auto = {"accurate": "passed", "refused": "not drawn"}.get(
                x["outcome"], "failed: " + "; ".join(x.get("missing", []) + x.get("wrong", [])))
            w.writerow([x["id"], x["subject"], x["grade"], x["request"], x["outcome"], auto, x["suitability"],
                        x["refusal_reason"]] + [""] * len(QUESTIONS))
    cls = {"accurate": "ok", "WRONG": "bad", "refused": "ref"}
    P = [f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>NEXA diagram review pack {stamp}</title>"
         f"<style>{CSS}</style></head><body>",
         "<h1>NEXA diagrams: review pack for teachers</h1>",
         f"<p>Run {h.escape(stamp)} on {h.escape(host)}; benchmark {h.escape(bench['version'])}; {n} requests in Biology, "
         "Chemistry and Physics.</p>",
         "<p class='note'><b>How to review.</b> For each diagram below, first read the <b>original curriculum "
         "passages</b> (the blue boxes: the text NEXA drew from, with its source and page). Then look at the diagram "
         "and answer the four questions in the form, on paper or in <b>review.csv</b>. The grey box is "
         "<b>NEXA's AI summary</b> of the passages: it is shown so you can see what the AI made of them, and is "
         "<b>not</b> curriculum text. Please judge the diagram against the curriculum and your subject knowledge. "
         "Diagrams were made in evaluation mode: AI-designed diagrams are switched off for teachers until "
         "validated; genetic crosses are calculated by NEXA.</p>",
         "<div>"
         f"<span class='kpi'><b>{len(delivered)} / {n}</b>delivered</span>"
         f"<span class='kpi'><b>{len(accurate)} / {len(delivered)}</b>passed the automatic accuracy check</span>"
         f"<span class='kpi'><b>{len(suitable)} / {len(delivered)}</b>suitable as drawn (NEXA's reading)</span>"
         f"<span class='kpi'><b>{n - len(delivered)}</b>refused, nothing shown</span></div>"]
    if reasons:
        P.append("<h3>Why diagrams were refused</h3><table><tr><th>Reason</th><th>Diagrams</th></tr>"
                 + "".join(f"<tr><td>{h.escape(k)}</td><td>{v}</td></tr>" for k, v in sorted(reasons.items(),
                                                                                       key=lambda kv: -kv[1]))
                 + "</table>")
    P.append("<h3>All diagrams</h3><table><tr><th>#</th><th>Subject / grade</th><th>Request</th><th>NEXA outcome</th>"
             "<th>Classroom suitability</th></tr>")
    for i, x in enumerate(rows, 1):
        P.append(f"<tr><td><a href='#{x['id']}'>{i}</a></td><td>{x['subject']} {x['grade']}</td>"
                 f"<td>{h.escape(x['request'])}</td><td class='{cls[x['outcome']]}'>{x['outcome']}"
                 f"{' (calculated)' if x.get('computed') else ''}"
                 f"{('<br>' + h.escape(x['refusal_reason'])) if x['refusal_reason'] else ''}</td>"
                 f"<td>{h.escape(x['suitability'])}</td></tr>")
    P.append("</table>")
    for i, x in enumerate(rows, 1):
        P.append(f"<div class='card' id='{x['id']}'><h2>{i}. {h.escape(x['topic'])}: Grade {x['grade']} "
                 f"{x['subject']}</h2><p><b>Teacher's request:</b> {h.escape(x['request'])}</p>"
                 f"<p><b>NEXA outcome:</b> <span class='{cls[x['outcome']]}'>{x['outcome']}</span>"
                 f"{' after one correction' if x.get('corrected') else ''}. <b>Classroom suitability:</b> "
                 f"{h.escape(x['suitability'])}</p>")
        if x["regression"]:
            P.append(f"<p class='{'reg' if x['regression'].startswith('REGRESSION') else 'ver'}'>"
                     f"{h.escape(x['regression'])}</p>")
        P.append("<h3>Original curriculum passages</h3>")
        if x.get("passages"):
            for p in x["passages"]:
                src = " · ".join(str(v) for v in (p.get("title"), p.get("file_name"),
                                                  f"page {p['page']}" if p.get("page") else None,
                                                  f"approved by {p['approved_by']}" if p.get("approved_by") else None,
                                                  f"[{p['marker']}]" if p.get("marker") else None) if v)
                P.append(f"<div class='src'>{h.escape(src)}</div><div class='passage'>{h.escape(p.get('text') or '')}"
                         "</div>")
        else:
            P.append("<p><i>The passages were not available for this run.</i></p>")
        if x["svg"]:
            P.append("<h3>The diagram</h3>" + f"<div class='svg'>{x['svg']}</div>")
        if x.get("refusal"):
            P.append(f"<h3>Why nothing was drawn</h3><p><b>{h.escape(x['refusal_reason'])}</b></p>"
                     f"<pre>{h.escape(x['refusal'][:1500])}</pre>")
        if x.get("record"):
            P.append(f"<details><summary>What NEXA recorded: each label and the passage it comes from</summary>"
                     f"<pre>{h.escape(x['record'])}</pre></details>")
        for k, o in x.get("checks", []):
            P.append(f"<details><summary>NEXA's independent check ({h.escape(k)})</summary><pre>{h.escape(o[:3000])}"
                     "</pre></details>")
        if x.get("summary"):
            P.append("<details><summary>NEXA's AI summary of the passages (not curriculum text)</summary>"
                     + (f"<p class='sci'>{h.escape(x['science'])}</p>" if x.get("science") else "")
                     + f"<div class='ai'>{h.escape(x['summary'][:5000])}</div></details>")
        qs = [q for k, q in QUESTIONS if (k in ("refusal_right", "problems", "reviewer", "role", "date"))
              == (x["outcome"] == "refused") or k in ("reviewer", "role", "date", "problems")]
        P.append("<h3>Your review</h3><table class='form'>"
                 + "".join(f"<tr><td>{h.escape(q)}</td><td></td></tr>" for q in qs) + "</table></div>")
    P.append("</body></html>")
    with open(os.path.join(d, "index.html"), "w") as fh:
        fh.write("".join(P))
    return summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Import teachers' verdicts as version-controlled regression cases.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("import")
    a.add_argument("csv")
    a.add_argument("results")
    a.add_argument("--by", required=True, help="who imported the reviews (name, role)")
    a.add_argument("--out", default=REVIEWS)
    x = ap.parse_args(argv)
    path, skipped = import_reviews(x.csv, x.results, x.by, x.out)
    cases = json.load(open(path))["cases"]
    print(f"{len(cases)} reviewed diagram(s) written to {path}")
    for s in skipped:
        print(f"  skipped {s}")
    drawn = [c for c in cases if c["accurate"] != "n/a"]
    bad = [c for c in drawn if c["accurate"] != "yes" or c["suitable"] != "yes"]
    wrong_refusals = [c for c in cases if c.get("refusal_right") == "no"]
    print(f"  drawn: {len(drawn) - len(bad)} marked correct and suitable, {len(bad)} with problems; "
          f"refused: {len(wrong_refusals)} that teachers say should have been drawn")
    print("Commit this file through a pull request: it becomes a regression case for every later pack.")
    return 1 if skipped else 0


if __name__ == "__main__":
    sys.exit(main())
