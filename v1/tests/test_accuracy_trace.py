"""Root-cause classification of curriculum-summary errors (5 Dec 2026)."""
from v1.tools.accuracy_trace import TRACES, classify

ACIDS = TRACES[0]


def ans(text):
    import re
    return {"wrong": bool(re.search(ACIDS.wrong, text, re.I)), "answer": text}


def p(text, cid="c1"):
    return {"chunk_id": cid, "text": text, "source": "Chemistry Grade 11", "page": 12}


WRONG = "| Examples | HCl, H2SO4, NaOH, KOH | CH3COOH, NH3 |"


def test_error_in_a_passage_is_digitised_content():
    o, _ = classify(ACIDS, [ans(WRONG)], [p("Strong acids such as HCl and NaOH ionise fully.")], [])
    assert o == "digitised content"


def test_terms_used_correctly_in_sources_is_interpretation():
    o, why = classify(ACIDS, [ans(WRONG)], [p("Strong acids ionise fully in water. Sodium hydroxide (NaOH) is a "
                                              "strong base, an alkali.")], [])
    assert o == "model interpretation" and "correctly" in why


def test_terms_nowhere_is_the_ai_summary():
    o, _ = classify(ACIDS, [ans(WRONG)], [p("Strong acids such as HCl ionise fully in water.")], [])
    assert o == "AI-generated summary"


def test_off_topic_passages_is_retrieval():
    o, _ = classify(ACIDS, [ans(WRONG)], [p("Rivers of Papua New Guinea flow north.")], [])
    assert o == "retrieval"


def test_not_reproduced():
    o, _ = classify(ACIDS, [ans("Strong acids such as HCl ionise fully [S1].")], [], [])
    assert o == "not reproduced"


def test_testcross_pattern():
    import re
    t = TRACES[1]
    assert re.search(t.wrong, "In a test cross (Tt x tt) the expected ratio is 3:1.", re.I)
    assert re.search(t.wrong, "A test cross between Tt and tt:\n\n| | T | t |\n| --- | --- | --- |\n| **T** | TT |", re.I)
    assert not re.search(t.wrong, "In a test cross (Tt x tt) the expected ratio is 1 Tt : 1 tt.", re.I)
    # The live 7 Dec false alarm: correct curriculum text named the content as the origin.
    src = ("A test cross solves this by crossing the unknown tall plant with a homozygous recessive (short, tt) plant. "
           "If the tall plant is TT, all the offspring are tall. Figure 3: A test cross reveals whether the tall parent "
           "is TT or Tt. Worked Example - A Monohybrid Cross. Tt x Tt -> 1 TT: 2 Tt: 1 tt -> 3 tall: 1 short")
    assert not re.search(t.wrong, src, re.I)


def test_testcross_live_case_is_interpretation():
    t = TRACES[1]
    src = ("The Test Cross. A test cross solves this by crossing the unknown tall plant with a homozygous recessive "
           "(short, tt) plant. If the tall plant is TT, all the offspring are tall. But if it is Tt, then about half the "
           "offspring are tall and half are short. Worked Example - A Monohybrid Cross. Tt x Tt -> 3 tall: 1 short")
    wrong = {"wrong": True, "answer": "A test cross of Tt and tt:\n\n| | T | t |"}
    o, why = classify(t, [wrong], [{"chunk_id": "c", "text": src, "source": "Lesson Notes", "page": 5}], [])
    assert o == "model interpretation" and "correctly" in why
