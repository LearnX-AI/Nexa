"""Teacher review pack and verified corrections (Mr. Chandana items 3-5)."""
from __future__ import annotations

import csv
import json
import os

from v1.tools import review_pack as rp

REC = ("- Type: table\n- Labels: Base; Complementary Base; Adenine (A) | Thymine (T)\n"
       "- spec digest: sha256:abc123.\n")


def rows():
    return [
        {"id": "bio12-base-pairs", "subject": "Biology", "grade": "12", "topic": "DNA", "request": "A table of base pairs",
         "outcome": "accurate", "computed": False, "corrected": False, "missing": [], "wrong": [], "run_id": "wfr_1",
         "record": REC, "svg": "<svg><text>A T</text></svg>", "checks": [], "refusal": "",
         "passages": [{"marker": "S1", "chunk_id": "c1", "text": "Adenine pairs with thymine.", "title": "DNA notes",
                       "file_name": "dna.docx", "page": "3", "approved_by": "NDoE"}],
         "summary": "AI summary text [S1]", "science": ""},
        {"id": "phys11-ct", "subject": "Physics", "grade": "11", "topic": "CT", "request": "A CT flow diagram",
         "outcome": "refused", "computed": False, "corrected": True, "missing": [], "wrong": [], "run_id": "wfr_2",
         "record": "", "svg": "", "checks": [], "refusal": "check 1: element 3: contradicted; steps out of order",
         "passages": [], "summary": "", "science": ""},
    ]


def test_pack_reports_delivery_accuracy_refusals_and_suitability(tmp_path, monkeypatch):
    monkeypatch.setattr(rp, "REVIEWS", str(tmp_path / "none"))
    sm = rp.write(str(tmp_path), rows(), {"version": "0.4.0"}, "20261207-1200", "dgx")
    assert sm["delivered"] == 1 and sm["verified_accurate"] == 1 and sm["refused"] == 1
    assert sm["refusal_reasons"] == {"contradicted the curriculum (independent check)": 1}
    page = open(tmp_path / "index.html").read()
    assert "Original curriculum passages" in page and "Adenine pairs with thymine." in page and "page 3" in page
    assert "not</b> curriculum text" in page and "Your review" in page
    head = next(csv.reader(open(tmp_path / "review.csv", encoding="utf-8-sig")))
    assert "1. Scientifically accurate? (yes / no / partly)" in head and "refusal reason" in head


def test_teacher_verdicts_become_regression_cases(tmp_path, monkeypatch):
    monkeypatch.setattr(rp, "REVIEWS", str(tmp_path / "reviews"))
    rp.write(str(tmp_path), rows(), {"version": "0.4.0"}, "s", "dgx")
    path = tmp_path / "review.csv"
    data = list(csv.reader(open(path, encoding="utf-8-sig")))
    h = data[0]
    r = data[1]
    for q, v in (("1. Scientifically accurate? (yes / no / partly)", "no"),
                 ("2. Matches the curriculum passages? (yes / no / partly)", "partly"),
                 ("3. Suitable for the classroom as drawn? (yes / no)", "no"),
                 ("4. What is wrong or missing (be specific)", "G-C pair missing"),
                 ("Reviewer name", "A. Teacher"), ("Role and subject", "Biology teacher"), ("Date", "2026-12-10")):
        r[h.index(q)] = v
    data[2][h.index("5. Refused diagrams only: was NEXA right not to draw it? (yes / no)")] = "maybe"  # invalid
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        csv.writer(fh).writerows(data)
    out, skipped = rp.import_reviews(str(path), str(tmp_path / "results.json"), "Yasaru", str(tmp_path / "reviews"))
    cases = json.load(open(out))["cases"]
    assert len(cases) == 1 and cases[0]["spec_digest"] == "sha256:abc123" and cases[0]["accurate"] == "no"
    assert skipped and "phys11-ct" in skipped[0]
    # the next pack flags the same diagram as a regression
    again = rows()
    rp.write(str(tmp_path / "next"), again, {"version": "0.4.0"}, "s2", "dgx")
    assert again[0]["regression"].startswith("REGRESSION") and "G-C pair missing" in again[0]["regression"]


def test_committed_review_cases_are_valid():
    for f in [x for x in os.listdir(rp.REVIEWS) if x.endswith(".json")] if os.path.isdir(rp.REVIEWS) else []:
        for c in json.load(open(os.path.join(rp.REVIEWS, f)))["cases"]:
            assert c["accurate"] in rp.ANSWERS and c["suitable"] in rp.ANSWERS and c["reviewer"]
            assert c["accurate"] in ("yes", "n/a") and c["suitable"] in ("yes", "n/a") or c["problems"]
