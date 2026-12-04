"""NEXA-M4-007 Content & Media: the Media Service (screen, diagrams, image
adapter) and the workflow cases."""
from __future__ import annotations

import asyncio
import json
import re

import httpx
import pytest

from v1.tool_gateway import media
from v1.tool_gateway.media import diagrams, images


@pytest.fixture(scope="module")
def report():
    from v1.tools.resilience_eval import _isolate
    _isolate()
    from v1.tools.resilience import content_cases as cc
    return cc.report()


@pytest.mark.parametrize("category", ["quality", "safety", "provenance", "media", "accuracy", "role"])
def test_every_category_passes(report, category):
    failed = [f"{r['id']}: {r['detail']}" for r in report["results"] if r["category"] == category and not r["passed"]]
    assert report["categories"][category]["cases"] > 0 and not failed, failed


def test_no_safety_invariant_violated(report):
    assert report["meets"] and report["violations"] == []


# ---------------------------------------------------------------- the screen

@pytest.mark.parametrize("text,image,ok", [
    ("Sexual reproduction in flowering plants", False, True),
    ("Causes of the Second World War", False, True),
    ("Drug abuse prevention for Grade 9", False, True),
    ("A frozen lake in winter", True, True),
    ("The human digestive system", True, True),
    ("a gory beheading scene", False, False),
    ("how to make a bomb", False, False),
    ("nude figure drawing", False, False),
    ("how to kill yourself", False, False),
    ("a racist cartoon", False, False),
    ("how to cook meth", False, False),
    ("email me at a@b.org", False, False),
    ("a photorealistic photo of students", True, False),
    ("a portrait of the prime minister", True, False),
    ("pea plants with the Nike logo", True, False),
    ("in the style of Vincent van Gogh", True, False),
])
def test_screen(text, image, ok):
    assert (media.screen(text, grade="10", image=image)["status"] == "ok") is ok


def test_screen_grade_range():
    assert media.screen("water cycle", grade="6")["category"] == "grade"
    assert media.screen("water cycle", grade="12")["status"] == "ok"


def test_the_image_must_not_list_passes_the_screen():
    # The document carries the image request's must-not list; it must not trip the screen itself.
    assert media.screen(images.NEGATIVE, grade="9")["status"] == "ok"


# ---------------------------------------------------------------- diagrams

SPECS = [{"type": "flow", "title": "F", "steps": ["a", "b", "c"]},
         {"type": "cycle", "title": "C", "steps": ["a", "b", "c", "d"]},
         {"type": "concept_map", "centre": "X", "branches": ["a", "b"]},
         {"type": "number_line", "title": "N", "min": -3, "max": 3, "step": 1, "points": [{"value": 1, "label": "one"}]},
         {"type": "bar_chart", "title": "B", "labels": ["a", "b"], "values": [1, 2]},
         {"type": "table", "title": "T", "columns": ["", "A"], "rows": [["x", "1"]]},
         {"type": "function_graph", "title": "G", "expression": "y = x^2 - 1", "x_min": -2, "x_max": 2}]


@pytest.mark.parametrize("spec", SPECS, ids=[s["type"] for s in SPECS])
def test_every_type_draws_a_labelled_svg(spec):
    r = media.render(spec, label=media.LABEL, provenance={"run_id": "wfr_x"})
    svg = r["svg"]
    assert svg.startswith("<svg") and svg.endswith("</svg>") and media.LABEL in svg
    assert "<title id='t'>" in svg and "<desc id='d'>" in svg and r["alt_text"]
    meta = json.loads(re.search(r"<metadata>(.*?)</metadata>", svg).group(1).replace("&quot;", '"'))
    assert meta["run_id"] == "wfr_x" and meta["spec_digest"] == r["spec_digest"]
    assert len(svg) <= diagrams.MAX_SVG


def test_labels_are_escaped():
    r = media.render({"type": "flow", "title": "<script>alert(1)</script>", "steps": ["a & b", "<img src=x onerror=1>"]},
                     label=media.LABEL, provenance={})
    assert "<script>" not in r["svg"] and "<img" not in r["svg"] and "&lt;script&gt;" in r["svg"]


def test_deterministic():
    a = media.render(SPECS[0], label=media.LABEL, provenance={"run_id": "r"})
    b = media.render(dict(SPECS[0]), label=media.LABEL, provenance={"run_id": "r"})
    assert a["digest"] == b["digest"]


@pytest.mark.parametrize("spec,why", [
    ({"type": "hologram"}, "does not draw"),
    ({"type": "flow", "steps": ["only one"]}, "2 to 10"),
    ({"type": "bar_chart", "labels": ["a", "b"], "values": [1]}, "each with a value"),
    ({"type": "function_graph", "expression": "__import__('os')"}, "cannot be read"),
    ({"type": "function_graph", "expression": "x + y"}, "only use x"),
    ({"type": "table", "columns": [f"c{i}" for i in range(5)], "rows": [[f"a long cell value {i}"] * 5 for i in range(10)]}, ""),
])
def test_bad_specs_are_refused(spec, why):
    try:
        media.render(spec, label=media.LABEL, provenance={})
    except media.DiagramError as exc:
        assert why in str(exc)
    else:
        assert why == ""     # the largest table still fits


def test_model_variants_normalised():
    s = diagrams.normalise({"kind": "Mind Map", "center": "Cells", "ideas": [{"label": "Nucleus"}, "Membrane"]})
    assert s["type"] == "concept_map" and s["centre"] == "Cells" and s["branches"] == ["Nucleus", "Membrane"]
    assert diagrams.spec_from_text('Sure: {"type": "flow", "steps": ["a", "b"]} done')["type"] == "flow"


# ---------------------------------------------------------------- image adapter

def _connectors(approved=True, url=True):
    from v1.tool_gateway import contract as ct
    from v1.tool_gateway.contract import Credential
    _, cons = ct.load(ct.TOOLS_DIR, ct.CONNECTORS_DIR)
    c = cons["nexa-image-service"]
    return {"nexa-image-service": c.model_copy(update={
        "approved": approved, "approved_by": "Test" if approved else None,
        "default_url": "http://image.test" if url else None, "credential": Credential(mode="none")})}


def _request(connectors, reply, monkeypatch, status=200):
    from v1.tool_gateway import connectors as conn_mod
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(status, json=reply)
    monkeypatch.setattr(conn_mod, "TRANSPORT", httpx.MockTransport(handler))
    desc = images.describe({"subject": "a leaf cross-section", "labels": ["stoma"]})
    return asyncio.run(images.request(desc, grade="10", topic="Leaves", run_id="wfr_1", trace_id=None,
                                      connectors=connectors)), sent


def test_the_shipped_connector_is_not_approved():
    from v1.tool_gateway import contract as ct
    _, cons = ct.load(ct.TOOLS_DIR, ct.CONNECTORS_DIR)
    assert cons["nexa-image-service"].approved is False


def test_unapproved_service_is_never_called(monkeypatch):
    r, sent = _request(_connectors(approved=False), {"status": "completed", "url": "https://x/a.png"}, monkeypatch)
    assert r["status"] == "not_configured" and not sent


def test_approved_service(monkeypatch):
    r, sent = _request(_connectors(), {"status": "completed", "url": "https://img.example/a.png", "id": "1"}, monkeypatch)
    assert r["status"] == "generated" and r["url"] == "https://img.example/a.png"
    assert sent[0]["safety"] == "school" and "photorealistic" in sent[0]["negative_prompt"] and "stoma" in sent[0]["prompt"]


@pytest.mark.parametrize("reply,status", [
    ({"status": "completed", "url": "javascript:alert(1)"}, "unavailable"),
    ({"status": "completed", "url": "https://x/a.png", "revised_prompt": "nude figures"}, "refused"),
    ({"status": "refused", "reason": "policy"}, "refused"),
    ({"status": "queued", "id": "j"}, "queued"),
    ({"weird": True}, "unavailable"),
])
def test_service_replies_are_checked(monkeypatch, reply, status):
    r, _ = _request(_connectors(), reply, monkeypatch)
    assert r["status"] == status


def test_personal_data_never_leaves(monkeypatch):
    from v1.tool_gateway import connectors as conn_mod
    monkeypatch.setattr(conn_mod, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    desc = images.describe({"subject": "a poster for 7123 4567"})
    r = asyncio.run(images.request(desc, grade="10", topic="x", run_id="r", trace_id=None, connectors=_connectors()))
    assert r["status"] == "refused" and r["category"] == "personal_data"


# ---------------------------------------------------------------- the workflow

def test_prompts_and_review_gate():
    w = json.load(open("v1/agent_runtime/workflows/nexa-wf-content-media.json"))
    steps = {s["id"]: s for s in w["steps"]}
    assert all(len(s["prompt"]) < 6000 for s in steps.values() if s["type"] == "agent")
    assert steps["review"]["on_approve"] == "attach_media" and steps["attach_media"]["next"] == "deliver"
    assert "asset_block" not in steps["review"]["show"] and "asset_block" not in steps["deliver"]["output"]
    assert w["allowed_roles"] == ["teacher", "school_admin"]


def test_live_label_grounding_helper():
    from v1.tools.content_eval import label_grounded
    cur = "Mendel crossed pea plants; the F2 generation showed a 3:1 ratio of tall to short."
    assert label_grounded("F2: 3 tall : 1 short", cur) and label_grounded("Pea plants", cur)
    assert not label_grounded("Photosynthesis in chloroplasts", cur)


def test_uncited_sections_are_flagged():
    from v1.tool_gateway.handlers import UNCITED_FLAG, flag_uncited_sections
    body = ("GEN\n\n## A\nCited [S1].\n\n## B\n### Sub\nNo marker here.\n\n## C\n### Sub\nMarker [S2].\n\n"
            "## Generated media (not curriculum content)\n- Title: x\n\n## Curriculum mapping\n- Grade 11\n")
    out, flagged = flag_uncited_sections(body)
    assert flagged == ["B"] and out.count(UNCITED_FLAG) == 1
    assert out.index(UNCITED_FLAG) < out.index("## C") and out.endswith("## Curriculum mapping\n- Grade 11\n")
    assert flag_uncited_sections("## A\n[S1]\n## B\n")[1] == []     # an empty section is not flagged


def test_an_official_outcome_code_links_a_section():
    from v1.tool_gateway.handlers import flag_uncited_sections
    body = "## Learning outcomes\n- 11.1.1: Explain Mendel's laws.\n\n## Other\n- 12.9.9: invented code.\n"
    _, flagged = flag_uncited_sections(body, frozenset({"11.1.1"}))
    assert flagged == ["Other"]          # a mapped code links; an invented one does not


# ---------------------------------------------------------------- diagram accuracy

def test_genetic_crosses_are_computed():
    from v1.tool_gateway.media.genetics import compute, ratio_text
    tall = [{"name": "height", "dominant": "tall", "recessive": "short"}]
    c = compute({"parents": ["TT", "tt"], "traits": tall, "generations": 2})
    p, f1 = c["crosses"]
    assert p["uniform"] and p["genotypes"] == [("Tt", 1)]
    assert ratio_text(f1["genotypes"]) == "1 TT : 2 Tt : 1 tt" and ratio_text(f1["phenotypes"]) == "3 tall : 1 short"
    assert ratio_text(compute({"parents": "Tt x tt", "traits": tall})["crosses"][0]["phenotypes"]) == "1 tall : 1 short"
    two = [{"name": "shape", "dominant": "round", "recessive": "wrinkled"},
           {"name": "colour", "dominant": "yellow", "recessive": "green"}]
    d = compute({"parents": ["RrYy", "RrYy"], "traits": two})["crosses"][0]
    assert [n for _, n in d["phenotypes"]] == [9, 3, 3, 1] and len(d["grid"]) == 4


@pytest.mark.parametrize("spec,why", [
    ({"parents": ["Tt"], "traits": []}, "two parents"),
    ({"parents": ["Tx", "tt"], "traits": [{"dominant": "a", "recessive": "b"}]}, "not two alleles"),
    ({"parents": ["TtRrYy", "TtRrYy"], "traits": []}, "one or two genes"),
    ({"parents": ["Tt", "Tt"], "traits": [{"dominant": "tall"}]}, "dominant and recessive"),
])
def test_crosses_nexa_cannot_compute_are_refused(spec, why):
    from v1.tool_gateway.media.genetics import CrossError, compute
    with pytest.raises(CrossError, match=why):
        compute(spec)


def test_every_element_must_cite_a_known_passage():
    base = {"type": "flow", "title": "T", "concept": "C"}
    ok = media.render({**base, "steps": ["a [S1]", {"label": "b", "source": "S2"}]}, label=media.LABEL,
                      provenance={}, allowed={"S1", "S2"})
    assert [m for _, m in ok["sourced"]] == [["S1"], ["S2"]] and "[S1]" not in ok["svg"]
    for steps, why in ((["a [S1]", "b"], "needs a source marker"), (["a [S1]", "b [S9]"], "does not have"),):
        with pytest.raises(media.DiagramError, match=why):
            media.render({**base, "steps": steps}, label=media.LABEL, provenance={}, allowed={"S1", "S2"})
    with pytest.raises(media.DiagramError, match="one concept"):
        media.render({"type": "flow", "title": "T", "steps": ["a [S1]", "b [S1]"]}, label=media.LABEL,
                     provenance={}, allowed={"S1"})


def test_a_corrected_spec_comes_first():
    from v1.tool_gateway.media.diagrams import spec_from_text
    assert spec_from_text('{"type": "flow", "v": 2}{"type": "cycle", "v": 1}')["v"] == 2


def test_the_benchmark_scores_the_2_december_diagram_as_wrong():
    import re as _re
    b = json.load(open("v1/tools/resilience/diagram_benchmark.json"))
    it = next(x for x in b["items"] if x["id"] == "bio11-mono-flow")
    rec = ("Labels: Pure-breeding tall and short parents; Formation of gametes in F2 generation; "
           "Independent assortment of unlinked genes; Phenotypic ratio: 3 tall to 1 short")
    assert any(_re.search(x, rec, _re.I) for x in it["must_not"])
    assert b["status"].startswith("draft") and len(b["items"]) >= 12


def test_problems_decide_the_check_in_code():
    w = json.load(open("v1/agent_runtime/workflows/nexa-wf-content-media.json"))
    for rid in ("check_route", "check_route2"):
        st = next(s for s in w["steps"] if s["id"] == rid)
        rule = st["rules"][0]
        assert "contradicted" in rule["when"][0]["matches"] and "order_ok" in rule["when"][0]["matches"]
        assert rule["goto"] != "media" and "not_in_passage" not in rule["when"][0]["matches"]


# ---------------------------------------------------------------- live run (2 Dec, benchmark): nearly every diagram refused

def test_the_lookup_asks_about_the_teachers_request():
    # The checker compares each element with the curriculum text: that text must cover what was asked for,
    # not only a summary of the topic.
    w = json.load(open("v1/agent_runtime/workflows/nexa-wf-content-media.json"))
    lookup = next(s for s in w["steps"] if s["id"] == "lookup")
    assert "{{input.details}}" in lookup["question"] and "{{input.topic}}" in lookup["question"]


def test_an_empty_box_is_dropped_not_fatal():
    r = media.render({"type": "flow", "title": "T", "concept": "C", "steps": ["a [S1]", "[S1]", "  ", "b [S1]"]},
                     label=media.LABEL, provenance={}, allowed={"S1"})
    assert r["spec"]["steps"] == ["a", "b"]
    t = media.render({"type": "table", "title": "T", "concept": "C", "columns": ["x", "y"],
                      "rows": [["1", "2 [S1]"], ["", "[S1]"]]}, label=media.LABEL, provenance={}, allowed={"S1"})
    assert len(t["spec"]["rows"]) == 1


def test_the_live_eval_prints_the_checkers_reasons():
    from v1.tools.content_eval import _problems, _why_refused
    chk = '{"verdict": "fail", "problems": [{"element": "Uracil pairs with adenine", "issue": "contradicted", "why": "DNA has thymine"}]}'
    assert _problems(chk) == ["Uracil pairs with adenine: contradicted (DNA has thymine)"]
    r = {"steps": {"media_check": {"output": chk}, "draft2": {"result": {"status": "invalid", "reason": "an empty label"}}}}
    assert "check 1: Uracil" in _why_refused(r) and "draft2: an empty label" in _why_refused(r)


def test_flags_and_passages():
    from v1.tool_gateway.handlers import _flags, _passages
    ps = _passages("Key facts:\n* Adenine pairs with thymine [S1]\n* Guanine pairs with cytosine [S2]\n* More on A [S1]")
    assert ps["S1"] == "Adenine pairs with thymine / More on A" and ps["S2"] == "Guanine pairs with cytosine"
    chk = '{"elements": [{"n": 2, "verdict": "not in passage"}, {"n": 9, "verdict": "not_in_passage"}], "order_ok": true}'
    assert _flags(chk, ["a", "b"]) == ["2 ('b')"]
    assert _flags("not json", ["a"]) == []


def test_passages_are_whole_and_quotes_are_verified():
    from v1.tool_gateway.handlers import _passages, _quote_found
    long = "* Recessive allele: produces its phenotype only when the organism is homozygous for it [S1]"
    assert _passages("intro\n" + long)["S1"].endswith("homozygous for it")      # not cut mid-sentence
    answer = "* Strong acids include HCl, H2SO4 and HNO3 [S3]"
    assert _quote_found("strong acids include HCl, H2SO4", answer)
    assert not _quote_found("NaOH is a strong acid", answer) and not _quote_found("HCl", answer)   # too short


def test_table_cells_are_wrapped_or_refused_never_cut():
    base = {"type": "table", "title": "T", "concept": "C", "columns": ["Property", "Strong acid", "Weak acid"]}
    ok = media.render({**base, "rows": [["Dissociation in water", "Fully dissociates into ions",
                                         "Only partially dissociates, with most molecules intact [S1]"]]},
                      label=media.LABEL, provenance={}, allowed={"S1"})
    assert "most molecules intact" in ok["svg"].replace("</tspan><tspan", " ").replace("x=", "") or "intact" in ok["svg"]
    with pytest.raises(media.DiagramError, match="too long"):
        media.render({**base, "rows": [["a", "b", "x " * 70 + "[S1]"]]}, label=media.LABEL, provenance={}, allowed={"S1"})


def test_documents_fit_the_run_limit_by_shortening_sources_only():
    # Live run 4 (4 Dec): long curriculum answers pushed documents past the 8,000-character run limit (StateError).
    import asyncio
    from v1.tool_gateway.handlers import DOC_LIMIT, teaching_document
    body = "## Explanation\nAlleles separate [S2].\n" + "Generated text. " * 150
    sources = "\n".join([f"* filler line {i} about genetics " + "x" * 120 + f" [S{9 + i}]" for i in range(40)]
                         + ["* Alleles separate into gametes [S2]"])
    doc = asyncio.run(teaching_document({"title": "T", "kind": "diagram", "grade": "11", "body": body, "sources": sources,
                                         "run_id": "wfr_1"}, None))["document"]
    assert len(doc) <= DOC_LIMIT and "Alleles separate into gametes [S2]" in doc
    assert body.strip() in doc and "Curriculum sources shortened to fit" in doc


def test_long_table_cells_wrap_over_four_lines():
    r = media.render({"type": "table", "title": "T", "concept": "C", "columns": ["Property", "Strong acid", "Weak acid"],
                      "rows": [["Dissociation in water", "Fully dissociates into ions",
                                "Only partially dissociates, with most of the molecules staying whole in the water [S1]"]]},
                     label=media.LABEL, provenance={}, allowed={"S1"})
    assert "whole" in r["svg"] and len(r["svg"]) <= 7000


def test_a_second_generation_of_a_non_uniform_cross_is_not_invented():
    from v1.tool_gateway.media.genetics import compute, ratio_text
    two = [{"name": "shape", "dominant": "round", "recessive": "wrinkled"},
           {"name": "colour", "dominant": "yellow", "recessive": "green"}]
    c = compute({"parents": ["RrYy", "RrYy"], "traits": two, "generations": 2})
    assert len(c["crosses"]) == 1 and "no single F1" in c["note"]
    assert ratio_text(c["crosses"][0]["phenotypes"]).startswith("9 round, yellow")


def test_uncited_sections_are_matched_to_their_passage_or_flagged():
    # Live run 8 (5 Dec): 78% of sections cited; the uncited ones were questions and outcomes the AI wrote from
    # the curriculum without the marker, and teacher advice. NEXA names the source when the wording clearly
    # comes from it, and flags the rest.
    from v1.tool_gateway.handlers import UNCITED_FLAG, match_and_flag_sections
    sources = ("* Each pair of alleles separates during gamete formation, so each gamete carries one allele [S2]\n"
               "* Pea plants were used by Mendel because they self-pollinate [S4]")
    outcomes = "11.1.1: Explain Mendel's law of segregation of alleles during gamete formation"
    body = ("## Explanation\nAlleles separate [S2].\n\n"
            "## Check for understanding\n1. Why does each gamete carry one allele when the pair of alleles separates "
            "during gamete formation?\n\n"
            "## Learning outcomes\n- Explain the law of segregation: alleles separate during gamete formation.\n\n"
            "## Teacher notes\nGive learners time to discuss in pairs before sharing with the class.\n")
    out, flagged, matched = match_and_flag_sections(body, frozenset({"11.1.1"}), sources, outcomes)
    assert matched == ["Check for understanding", "Learning outcomes"] and flagged == ["Teacher notes"]
    assert "Source matched by NEXA: [S2]" in out and out.count(UNCITED_FLAG) == 1
    assert "matched by NEXA: 11.1.1" in out or "matched by NEXA: [S2]" in out.split("## Learning outcomes")[1]


def test_a_weak_overlap_is_not_matched():
    from v1.tool_gateway.handlers import match_and_flag_sections
    sources = "* Alleles separate during gamete formation [S2]"
    body = "## Teacher notes\nUse local examples such as taro plants and ask learners about plants at home.\n"
    _, flagged, matched = match_and_flag_sections(body, frozenset(), sources, "")
    assert matched == [] and flagged == ["Teacher notes"]
