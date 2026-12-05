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
    assert not re.search(t.wrong, "In a test cross (Tt x tt) the expected ratio is 1 Tt : 1 tt.", re.I)
