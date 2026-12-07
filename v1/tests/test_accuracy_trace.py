"""Root-cause classification of curriculum-summary errors (5 Dec 2026)."""
from v1.tools.accuracy_trace import TRACES, classify

ACIDS = TRACES[0]


def ans(text):
    from v1.tools.accuracy_trace import errors
    return {"wrong": bool(errors(ACIDS, text)), "answer": text}


def p(text, cid="c1"):
    return {"chunk_id": cid, "text": text, "source": "Chemistry Grade 11", "page": 12}


WRONG = "| | Strong acid | Weak acid |\n| --- | --- | --- |\n| Examples | HCl, H2SO4, NaOH, KOH | CH3COOH, NH3 |\n"


def test_error_in_a_passage_is_digitised_content():
    o, _ = classify(ACIDS, [ans(WRONG)], [p("Strong acids such as HCl and NaOH ionise fully.")], [])
    assert o == "digitised content"


def test_live_answers_of_7_dec():
    from v1.tools.accuracy_trace import TRACES, errors
    acids, cross = TRACES
    assert errors(acids, "| | Strong Acid | Weak Acid |\n| --- | --- | --- |\n| Examples | HCl, H₂SO₄, NaOH, KOH | "
                         "CH₃COOH, H₂CO₃, NH₃, HF |\n")
    assert errors(acids, "Examples of strong acids include HCl, H₂SO₄, and NaOH, while examples of weak acids "
                         "include CH₃COOH, H₂CO₃, and NH₃.")
    ok_square = ("A test cross of a tall plant (Tt) with a short pea plant (tt), the Punnett square would be:\n\n| | t | T |\n"
                 "| --- | --- | --- |\n| **t** | tt | Tt |\n| **t** | tt | Tt |\n")
    assert not errors(cross, ok_square)
    assert errors(cross, "A test cross between (Tt) and (tt):\n\n| | T | t |\n| --- | --- | --- |\n"
                         "| **T** | TT | Tt |\n| **t** | Tt | tt |\n")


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


def test_testcross_live_case_is_interpretation():
    t = TRACES[1]
    src = ("The Test Cross. A test cross solves this by crossing the unknown tall plant with a homozygous recessive "
           "(short, tt) plant. If the tall plant is TT, all the offspring are tall. But if it is Tt, then about half the "
           "offspring are tall and half are short. Worked Example - A Monohybrid Cross. Tt x Tt -> 3 tall: 1 short")
    wrong = {"wrong": True, "answer": "A test cross of Tt and tt"}
    o, why = classify(t, [wrong], [{"chunk_id": "c", "text": src, "source": "Lesson Notes", "page": 5}], [])
    assert o == "model interpretation" and "correctly" in why
