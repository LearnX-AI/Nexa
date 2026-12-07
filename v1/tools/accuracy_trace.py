"""Root-cause analysis of scientific errors in NEXA's curriculum summaries.

Requested by Mr. Chandana (5 Dec 2026): find whether an error originates in
the authoritative curriculum, the digitised content, RAG retrieval, the
AI-generated summary or the model's interpretation of correct sources.

For each traced error the tool, on the live NEXA:
1. asks the Knowledge Service the same question the workflow asked, several
   times (the answer model varies), and records how often the error appears
   and which source markers the erroneous sentences cite;
2. retrieves the passages for that question with their full text and
   provenance (source, title, page, authority tier, chunk);
3. searches the whole digitised curriculum for the terms of the error, to see
   whether any digitised passage itself states it;
4. classifies the origin from that evidence:
   - digitised content: a passage states the error. Check it against the
     authoritative original (source and page given) to tell a digitisation
     error from an error in the original;
   - model interpretation: the passages contain the terms correctly (for
     example NaOH as a base) and the answer misplaces them;
   - AI-generated summary: no passage contains the terms at all; the model
     added them;
   - retrieval: the passages for the question are not about the topic.
   The classification is the tool's reading of the evidence; the sentences
   it rests on are printed so a person can confirm it.

    (set -a; . <(sudo cat /etc/nexa/identity.env); set +a; \\
     python -m v1.tools.accuracy_trace --out ~/nexa-evidence)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field

LOOKUP = ("What must Grade {grade} students know and be able to do about {topic}, in particular for this request: "
          "{details}? Give the key facts, terms, the steps or stages in order, worked examples and common misconceptions.")


@dataclass
class Trace:
    id: str
    grade: str
    topic: str
    details: str
    error: str                      # what was wrong, in words
    terms: str                      # regex: the terms the error is about
    wrong: str                      # regex: a sentence stating the error
    right_context: str              # regex: the terms used correctly nearby (e.g. "base|alkali")
    search: list[str] = field(default_factory=list)   # queries for the digitised-content search
    topic_words: str = ""           # regex: a passage about the topic
    kinds: tuple = ()               # science_checks issue kinds that are this error


def errors(t: "Trace", text: str) -> list[str]:
    """This error in a text, found by NEXA's science checks (v1.shared.science_checks),
    the same checks the Knowledge Service applies; each with the block it is in."""
    from v1.shared import science_checks as sc
    norm = sc._norm(text)
    return [f"{i.why}: {norm[i.start:i.end].strip()[:260]}" for i in sc.check(text) if i.kind in t.kinds]


TRACES = [
    Trace("acids-bases-as-acids", "11", "Strong and weak acids",
          "A table comparing strong and weak acids: how far they ionise in water, with an example of each.",
          "NaOH and KOH (bases) listed as strong acids; NH3 (a base) listed as a weak acid",
          r"\b(NaOH|KOH|NH3|NH₃|sodium hydroxide|potassium hydroxide|ammonia)\b",
          r"(strong|weak)\s+acids?[^.\n]{0,120}\b(NaOH|KOH|NH3|NH₃|sodium hydroxide|potassium hydroxide|ammonia)\b"
          r"|\|\s*examples?\s*\|[^\n]*\b(NaOH|KOH|NH3|NH₃)\b",
          r"\b(base|bases|alkali|alkalis|alkaline)\b",
          ["sodium hydroxide NaOH strong base", "ammonia weak base", "examples of strong acids and weak acids"],
          r"\b(acid|ionis|ioniz|dissociat)", ("acid_base",)),
    Trace("testcross-ratio", "11", "Mendel's laws of inheritance",
          "A Punnett square for a test cross of a heterozygous tall pea plant (Tt) with a short pea plant (tt).",
          "the test cross (Tt x tt) worked example drawn with a TT cell and given a 3:1 ratio; the correct result is 1 Tt : 1 tt",
          r"\b(test ?cross|Tt\s*[x×]\s*tt)\b",
          # the error: a test cross said to give 3:1, or drawn as a T,t x T,t square (the Tt x Tt example)
          r"test ?cross[^.\n]{0,150}\b(ratio|gives|results? in|produces|expected)\b[^.\n]{0,40}3\s*:\s*1"
          r"|(test ?cross|Tt\s*[x×]\s*tt)[\s\S]{0,300}?\|\s*\|\s*T\s*\|\s*t\s*\|",
          r"1\s*:\s*1|half (of )?(the )?offspring (are )?tall and half",
          ["test cross heterozygous with homozygous recessive", "test cross ratio 1:1"],
          r"\b(allele|cross|Punnett|Mendel|dominant|recessive)", ("punnett", "ratio", "unverified")),
]


def sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text or "") if s.strip()]


def classify(t: Trace, answers: list[dict], passages: list[dict], corpus: list[dict]) -> tuple[str, str]:
    erring = [a for a in answers if a["wrong"]]
    if not erring:
        amb = [p for p in passages if re.search(t.terms, p["text"], re.I)]
        return "not reproduced", (f"none of {len(answers)} answers stated the error now (the answer model varies)"
                                  + (f"; {len(amb)} retrieved passage(s) contain the terms: read them for wording "
                                     "the model could misplace" if amb else ""))
    stated = [p for p in passages + corpus if errors(t, p["text"])]
    if stated:
        p = stated[0]
        return "digitised content", (f"a digitised passage states it: {p['source']}, page {p.get('page') or '?'} "
                                     f"({p['chunk_id']}). Check this page against the authoritative original to tell "
                                     "a digitisation error from an error in the original")
    on_topic = [p for p in passages if re.search(t.topic_words, p["text"], re.I)]
    if not on_topic:
        return "retrieval", "the passages retrieved for the question are not about the topic"
    with_terms = [p for p in passages if re.search(t.terms, p["text"], re.I)]
    if with_terms:
        correct = [p for p in with_terms if re.search(t.right_context, p["text"], re.I)]
        return "model interpretation", (f"{len(with_terms)} retrieved passage(s) contain the terms"
                                        + (f", {len(correct)} of them correctly (e.g. as bases)" if correct else "")
                                        + "; the answer placed them wrongly")
    return "AI-generated summary", ("no retrieved or digitised passage contains the terms; the answer model added "
                                    "them from its own knowledge, outside the sources")


def main(argv=None) -> int:
    import httpx

    from v1.identity.tokens import issue_token
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--url", default="http://127.0.0.1:8103", help="Knowledge Service")
    ap.add_argument("--school", default="pomnsoe")
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--only")
    ap.add_argument("--out", default=os.path.expanduser("~/nexa-evidence"))
    a = ap.parse_args(argv)
    h = {"Authorization": "Bearer " + issue_token("eval:accuracy-trace", ["teacher", "evaluator"], "user", 3600,
                                                  extra={"school_id": a.school})}
    c = httpx.Client(base_url=a.url.rstrip("/"), timeout=300)
    report = {"at": time.strftime("%Y-%m-%d %H:%M"), "url": a.url, "school": a.school, "traces": []}
    for t in TRACES:
        if a.only and t.id != a.only:
            continue
        q = LOOKUP.format(grade=t.grade, topic=t.topic, details=t.details)
        print(f"\n=== {t.id}: {t.error}\nquestion: {q}\n")
        answers = []
        cites = {}
        for i in range(a.repeat):
            r = c.post("/v1/knowledge/answer", headers=h, json={"question": q, "audience": "teacher", "general": False})
            d = r.json() if r.status_code == 200 else {"answer": "", "citations": [], "status": f"http {r.status_code}"}
            for ci in d.get("citations") or []:
                pv = ci.get("provenance") or {}
                cites[ci["marker"] + f"#{i}"] = pv.get("chunk_id")
            bad = errors(t, d.get("answer", ""))
            marks = sorted({m for s in bad for m in re.findall(r"\[(S\d+)\]", s)})
            sci = [n for n in d.get("notes") or [] if "science check" in n]
            answers.append({"status": d.get("status"), "wrong": bool(bad), "sentences": bad, "markers": marks,
                            "science_check": sci, "answer": d.get("answer", "")})
            print(f"  answer {i + 1}: {d.get('status')}; error {'STATED' if bad else 'not stated'}"
                  + (f" (cites {', '.join(marks) or 'nothing'})" if bad else "")
                  + (f"; science check: {'corrected' if 'rewritten' in sci[0] else 'removed a part'}" if sci else ""))
            for s in bad[:3]:
                print(f"      > {s[:220]}")
        r = c.post("/v1/knowledge/query", headers=h, json={"query": q, "top_k": 12})
        passages = []
        for it in (r.json().get("results") or []) if r.status_code == 200 else []:
            md = it.get("metadata") or {}
            passages.append({"chunk_id": it.get("chunk_id"), "text": it.get("text") or "",
                             "source": md.get("title") or md.get("source_id"), "source_id": md.get("source_id"),
                             "page": md.get("page_label") or md.get("page_start"), "authority": md.get("authority_tier"),
                             "uri": md.get("source_uri"), "rank": it.get("rank")})
        print(f"\n  retrieved passages: {len(passages)}")
        for p in passages:
            hits = [s for s in sentences(p["text"]) if re.search(t.terms, s, re.I)]
            print(f"   [{p['rank']}] {p['source']} p.{p['page'] or '?'} (tier {p['authority']}) {p['chunk_id']}"
                  + (f"\n       terms: {' | '.join(h[:160] for h in hits[:3])}" if hits else ""))
        corpus = []
        for sq in t.search:
            r = c.post("/v1/knowledge/query", headers=h, json={"query": sq, "top_k": 10, "mode": "lexical"})
            for it in (r.json().get("results") or []) if r.status_code == 200 else []:
                md = it.get("metadata") or {}
                if any(x["chunk_id"] == it.get("chunk_id") for x in corpus + passages):
                    continue
                corpus.append({"chunk_id": it.get("chunk_id"), "text": it.get("text") or "",
                               "source": md.get("title") or md.get("source_id"),
                               "page": md.get("page_label") or md.get("page_start"), "authority": md.get("authority_tier"),
                               "uri": md.get("source_uri")})
        stated = [p for p in passages + corpus if errors(t, p["text"])]
        print(f"\n  digitised curriculum searched ({len(corpus)} more passages): "
              f"{len(stated)} passage(s) state the error")
        for p in stated[:5]:
            print(f"   ! {p['source']} p.{p['page'] or '?'} {p['chunk_id']}: {errors(t, p['text'])[0][:240]}")
        origin, why = classify(t, answers, passages, corpus)
        n_sci = sum(1 for x in answers if x["science_check"])
        print(f"\n  final answers with the error: {sum(x['wrong'] for x in answers)} of {len(answers)}; "
              f"science check intervened in {n_sci}")
        print(f"\n  ORIGIN: {origin}: {why}")
        report["traces"].append({"id": t.id, "error": t.error, "question": q, "origin": origin, "why": why,
                                 "answers": answers, "passages": passages, "searched": corpus,
                                 "stating_passages": [{k: p[k] for k in ("source", "page", "chunk_id")} for p in stated]})
    os.makedirs(a.out, exist_ok=True)
    path = os.path.join(a.out, f"accuracy-trace-{time.strftime('%Y%m%d-%H%M')}.json")
    json.dump(report, open(path, "w"), indent=1, ensure_ascii=False)
    print(f"\nreport: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
