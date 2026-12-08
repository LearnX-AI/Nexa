"""Science checks on generated curriculum answers (NEXA-M4-007 root cause, 7 Dec 2026).

The live answers below are from the DGX trace of 7 Dec: the same question gave
a base listed as an acid in 4 of 5 answers, and test crosses drawn as Tt x Tt."""
from __future__ import annotations

import asyncio

import pytest

from v1.shared import science_checks as sc

ACID_TABLE = ("## Table Comparing Strong and Weak Acids\n\n| | Strong Acid | Weak Acid |\n| --- | --- | --- |\n"
              "| Ionisation | Fully | Partly |\n| Examples | HCl, H₂SO₄, NaOH, KOH | CH₃COOH, H₂CO₃, NH₃, HF |\n")
BAD_TESTCROSS = ("A test cross between a heterozygous tall pea plant (Tt) and a short pea plant (tt):\n\n| | T | t |\n"
                 "| --- | --- | --- |\n| **T** | TT | Tt |\n| **t** | Tt | tt |\n")


@pytest.mark.parametrize("text,kinds", [
    (ACID_TABLE, {"acid_base"}),
    ("* Examples of strong acids include HCl, H₂SO₄, and NaOH, while examples of weak acids include CH₃COOH, "
     "H₂CO₃, and NH₃.", {"acid_base"}),
    ("Strong bases such as NaOH and HCl dissociate fully.", {"acid_base"}),
    ("Strong acids are HCl, H₂SO₄ and NaOH.", {"acid_base"}),
    (BAD_TESTCROSS, {"punnett"}),
    ("A test cross (Tt x tt) gives a 3:1 ratio of tall to short.", {"ratio"}),
    ("RrYy × RrYy gives a 3:1 ratio.", {"ratio"}),
])
def test_errors_found(text, kinds):
    assert {i.kind for i in sc.check(text)} == kinds


@pytest.mark.parametrize("text", [
    "Strong acids such as HCl and H₂SO₄ ionise fully [S1]. Strong bases include NaOH and KOH [S2].",
    "HCl + NaOH → NaCl + H₂O is a neutralisation.",
    "Examples of strong acids include HCl and NaOH (a base) for comparison.",
    "| | Strong | Weak |\n| --- | --- | --- |\n| Acids | HCl, H₂SO₄ | CH₃COOH |\n| Bases | NaOH, KOH | NH₃ |\n",
    ("A test cross between (Tt) and (tt):\n\n| | t | t |\n| --- | --- | --- |\n| **T** | Tt | Tt |\n"
     "| **t** | tt | tt |\n"),
    ("for a test cross of a tall plant (Tt) with a short pea plant (tt), the Punnett square would be:\n\n| | t | T |\n| --- | --- | --- |\n"
     "| **t** | tt | Tt |\n| **t** | tt | Tt |\n"),
    "A test cross (Tt x tt) gives a 1:1 ratio. For Tt × Tt the ratio is 3:1.",
    ("Cross two heterozygous plants (Tt × Tt):\n\n| | T | t |\n| --- | --- | --- |\n| T | TT | Tt |\n"
     "| t | Tt | tt |\n\nThis gives 3 tall : 1 short."),
    "RrYy × RrYy gives a 9:3:3:1 ratio.",
    "In a monohybrid cross the ratio is 3:1.",
    "When base is added, H₂CO₃ neutralizes it.",            # live false alarm, 7 Dec (Lesson Note p.9)
    "Acids are substances that release H⁺ ions, while a base such as NaOH releases OH⁻.",
])
def test_correct_text_passes(text):
    assert sc.check(text) == []


def test_remove_takes_out_only_the_wrong_block():
    text = "Strong acids ionise fully [S1].\n\n" + ACID_TABLE + "\nWeak acids only partly ionise [S1]."
    out = sc.remove(text, sc.check(text))
    assert "NaOH" not in out and "Strong acids ionise fully" in out and "Weak acids only partly" in out


# ---------------------------------------------------------------- in the Knowledge Service

USED = [{"marker": "S1", "authoritative": True,
         "item": {"chunk_id": "c1", "metadata": {}, "text": "Strong acids such as HCl ionise fully. Weak acids such "
                  "as ethanoic acid only partly ionise. NaOH and KOH are strong bases."}}]
MSGS = [{"role": "system", "content": "x"}, {"role": "user", "content": "y"}]


def run_science(monkeypatch, replies):
    from v1.knowledge import grounding
    calls = []

    async def fake_chat(messages, trace_id=None):
        calls.append(messages)
        r = replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r, "nexa-chat-precise"
    monkeypatch.setattr(grounding, "chat", fake_chat)
    raw = "Strong acids include HCl and NaOH [S1].\n\nWeak acids only partly ionise [S1]."
    text, integ, support = grounding.validate(raw, USED)
    out = asyncio.run(grounding._science(text, raw, "m", MSGS, USED, integ, support, None))
    return out, calls


def test_a_science_error_gets_one_rewrite(monkeypatch):
    (text, _, _, note, integ, _), calls = run_science(
        monkeypatch, ["Strong acids include HCl [S1]. NaOH is a strong base [S1].\n\nWeak acids only partly ionise [S1]."])
    assert "rewritten" in note and "NaOH is a strong base" in text and integ.valid_markers
    assert len(calls) == 1 and "NaOH is a base, listed as an acid" in calls[0][-1]["content"]


def test_an_error_that_survives_the_rewrite_is_removed_and_said(monkeypatch):
    (text, _, _, note, _, _), _ = run_science(monkeypatch, ["Strong acids include HCl and KOH [S1]."])
    assert "removed part" in note and "NaOH" not in text and "Weak acids only partly ionise" in text


def test_model_down_on_rewrite_still_removes(monkeypatch):
    (text, _, _, note, _, _), _ = run_science(monkeypatch, [RuntimeError("down")])
    assert "removed part" in note and "NaOH" not in text


def test_the_instruction_is_back_to_before_7_dec():
    from v1.knowledge import grounding
    assert "groupings" not in grounding.SYSTEM_PROMPT and grounding.SYSTEM_PROMPT.endswith("INSUFFICIENT_EVIDENCE")


# Live 7 Dec accuracy pack: errors the first version of the checks missed.
LIVE_TC = """**Test Cross:**

For a test cross of a heterozygous tall pea plant (Tt) with a short pea plant (tt), the Punnett square would show:

```
 | T | t
---------
T| TT | Tt
t| Tt | tt
```

The expected ratios are:
* 50% Tt (heterozygous)
* 25% TT (homozygous dominant)
* 25% tt (homozygous recessive)
"""
LIVE_DI = """Let's say we have two pea plants that are heterozygous for seed shape (Rr) and seed colour (Yy).

| | R | r |
| --- | --- | --- |
| **Y** | RY | Ry |
| **y** | Ry | ry |

The possible phenotypes are:

* RRYY (round and yellow)
* RRYy (round and yellow)
* RryY (round and yellow)
* Rryy (round and yellow)
* rRyy (wrinkled and yellow)
* rRyY (wrinkled and yellow)
* rryY (wrinkled and yellow)
* rryy (wrinkled and yellow)
"""
OK_TC = """A test cross of Tt with tt:

```
 | t | t
---------
T| Tt | Tt
t| tt | tt
```
50% Tt (tall) and 50% tt (short)."""
OK_DI = "* RRYY (round and yellow)\n* RrYy (round and yellow)\n* Rryy (round and green)\n* rrYy (wrinkled and yellow)\n* rryy (wrinkled and green)"
OK_MONO = "Tt × Tt gives 25% TT, 50% Tt and 25% tt. TT (tall), Tt (tall), tt (short)."


def test_plain_text_grid_and_percentages():
    kinds = {i.kind for i in sc.check(LIVE_TC)}
    assert kinds == {"punnett", "ratio"}


def test_genotype_phenotype_disagreement():
    # the phenotype list disagrees with itself; the gamete table above it cannot be verified either
    assert {i.kind for i in sc.check(LIVE_DI)} == {"phenotype", "unverified"}


def test_correct_grids_percentages_and_phenotypes_pass():
    assert sc.check(OK_TC) == [] and sc.check(OK_DI) == [] and sc.check(OK_MONO) == []


def test_removing_the_wrong_test_cross_keeps_the_rest():
    text = "A test cross reveals a hidden genotype [S1].\n\n" + LIVE_TC
    out = sc.remove(text, sc.check(text))
    assert "25% TT" not in out and "T| TT" not in out and "reveals a hidden genotype" in out


# Live 7 Dec (run 20261207-2327): forms the checks did not know. NEXA now shows only genetics it can
# verify: a Punnett-style table must match a cross it can recompute; a genotype-labelled ratio must
# be that cross's result; a list of "genotypes" must be genotypes.
LIVE_TC2 = ("For a test cross between a heterozygous tall pea plant (Tt) and a short pea plant (tt), we can use the "
            "following Punnett square:\nThe expected genotypic ratio is 1:1 (TT:Tt) and phenotypic ratio is also 1:1 "
            "(tall:short).\n\nGeneral information (not from your curriculum materials):\n| | tt | Tt |\n| --- | --- | --- |\n"
            "| **Tt** | Tt | TT |\n| **tt** | tt | Tt |\n")
LIVE_DI2 = ("Suppose we want to create a dihybrid cross between two pea plants that are heterozygous for seed shape "
            "and seed colour. The Punnett square would look like this:\n| | Yellow | Green |\n| --- | --- | --- |\n"
            "| Round | RY | Rw |\n| Wrinkly | yR | yy |\nThe possible genotypes of the offspring are: RY, Ry, Rw, and yy.")


def test_only_verifiable_genetics_is_shown():
    assert {i.kind for i in sc.check(LIVE_TC2)} == {"punnett", "unverified"} and len(sc.check(LIVE_TC2)) == 2
    assert {i.kind for i in sc.check(LIVE_DI2)} == {"unverified"} and len(sc.check(LIVE_DI2)) == 2
    out = sc.remove(LIVE_DI2, sc.check(LIVE_DI2))
    assert "Rw" not in out and "dihybrid cross" in out


def test_a_square_without_a_named_cross_is_not_shown():
    # fail closed: NEXA cannot tell which cross it is for
    assert {i.kind for i in sc.check("| | t | T |\n| --- | --- | --- |\n| t | tt | Tt |\n| t | tt | Tt |\n")} == {"unverified"}


@pytest.mark.parametrize("text", [
    "For Tt × tt the genotypic ratio is 1:1 (Tt:tt).",
    "The possible genotypes of the offspring are: TT, Tt and tt.",
    ("Cross Tt × Tt:\n\n| | T | t |\n| --- | --- | --- |\n| T | TT | Tt |\n| t | Tt | tt |\n"),
])
def test_verifiable_genetics_stays(text):
    assert sc.check(text) == []


# Live 8 Dec (run 20261208-0039): a correct 1:2:1 was removed (the expected ratio was compared in
# sorted order), and "1 (TT):2 (Tt):1 (tt)" for a test cross was a form the checks did not read.
@pytest.mark.parametrize("text", [
    "Tt × Tt gives a 1:2:1 ratio of TT, Tt and tt.",
    "For Tt × Tt the genotypic ratio is 1 (TT):2 (Tt):1 (tt).",
    "For Tt × Tt the result is 1 TT : 2 Tt : 1 tt.",
])
def test_correct_one_two_one_is_kept(text):
    assert sc.check(text) == []


def test_test_cross_given_the_monohybrid_ratio_is_removed():
    text = ("1. Determine the genotype of each parent (Tt and tt).\n\n**Worked Examples:**\n"
            "The expected genotypic ratio is 1 (TT):2 (Tt):1 (tt), and the phenotypic ratio is 3:1 in favor of tallness.")
    issues = sc.check(text)
    assert issues and "1 (TT):2 (Tt):1 (tt)" not in sc.remove(text, issues)


# Live 8 Dec (run 20261208-0637): three forms the checks did not read.
@pytest.mark.parametrize("text,why", [
    # the original acid/base error, with the subject in the sentence before the list
    ("* A strong acid is one that dissociates fully in water, meaning every acid molecule splits into ions. "
     "Examples include HCl, H₂SO₄, and NaOH.", "NaOH is a base"),
    ("* A weak acid is one that only partially dissociates in water, with most molecules staying together as the "
     "parent compound. Examples include CH₃COOH, H₂CO₃, and NH₃.", "NH3 is a base"),
    # offspring genotypes a test cross cannot give
    ("For a test cross of a heterozygous tall pea plant (Tt) with a short pea plant (tt), we use a Punnett square.\n\n"
     "In this example, the possible genotypes of the offspring are TT (homozygous dominant), Tt (heterozygous), "
     "and tt (homozygous recessive).", "TT cannot come from Tt × tt"),
    # a two-number ratio labelled with three genotypes
    ("For Tt x Tt:\nThe possible genotypes of the offspring are: TT, Tt, and tt.\nThe phenotypic ratio is 3:1 (TT:Tt:tt).",
     "labelled with 3 genotypes"),
    ("Self-crossing Tt x Tt gives TT, Tt and tt.\nThe resulting F2 generation will have a 3:1 ratio of phenotypes "
     "(TT, Tt, and tt).", "labelled with 3 genotypes"),
])
def test_pack_six_errors_are_caught(text, why):
    issues = sc.check(text)
    assert any(why in i.why for i in issues), issues
    assert len(sc.remove(text, issues)) < len(text)


@pytest.mark.parametrize("text", [
    "Strong acids dissociate fully in water. Examples include HCl, H₂SO₄ and HNO₃.",
    "Strong bases dissociate fully in water. Examples include NaOH and KOH.",
    "Strong and weak acids and bases differ in dissociation. Examples include HCl and NaOH.",
    "For Tt × Tt, the possible genotypes of the offspring are TT, Tt and tt.",
    "For a test cross Tt × tt, the possible genotypes of the offspring are Tt (tall) and tt (short).",
    "Cross TT × tt to give the F1. The F2 genotypes are TT, Tt and tt.",
    "For Tt × Tt the phenotypic ratio is 3:1 (tall:short) and the genotypic ratio 1:2:1 (TT:Tt:tt).",
])
def test_pack_six_controls_pass(text):
    assert sc.check(text) == []
