# NEXA-M4-007: root cause of the scientific errors in curriculum summaries

Requested by Mr. Chandana (5 Dec 2026, item 1): find whether the errors came from the authoritative curriculum, the digitised content, RAG retrieval, the AI-generated summaries or the model's interpretation, and address the underlying cause.

Traced on the DGX on 7 Dec 2026 with `python -m v1.tools.accuracy_trace` (report `accuracy-trace-20261207-0008.json`), then by reading the full digitised passages.

## Error 1: bases listed as acids

**The error (accuracy pack of 5 Dec):** a summary's table gave "Strong acid examples: HCl, H₂SO₄, NaOH, KOH" and "Weak acid examples: CH₃COOH, H₂CO₃, NH₃, HF".

| Stage | Finding |
|---|---|
| Authoritative curriculum | **Correct.** "Common Acids and Bases", slide 11, "Strong vs Weak: A Key Distinction", is a two-column Strong/Weak table about acids *and* bases ("All acid (or base) molecules split into ions"). Its example rows mix both: strong is HCl, H₂SO₄, NaOH, KOH; weak is CH₃COOH, H₂CO₃, NH₃, HF. |
| Digitised content | **Text faithful, layout lost.** The two columns were flattened into one line ("Strong Weak - Fully dissociates … - Examples: HCl, H₂SO₄, NaOH, KOH. - Only partially dissociates …"), so the "Strong/Weak" headers are detached from their cells. The next slide's table kept its structure ("Property \| Acids \| Bases"): this is a gap in extracting this slide layout. The chunk also spans slides 11 and 12. |
| Retrieval | **Correct.** The slide ranked 5th of 12 for the question, alongside passages that name NaOH and KOH as strong bases and NH₃ as the classic weak base. |
| AI summary / model interpretation | **The error was introduced here.** Asked about acids, the model copied the slide's mixed example rows into "Strong acid / Weak acid" columns. It is intermittent: once on 5 Dec, and in none of 3 answers on 7 Dec. |

## Error 2: the test-cross worked example

**The error:** a summary's "test cross (Tt × tt)" worked example showed a T,t × T,t Punnett square, with a TT cell and a 3:1 ratio. The correct result is 1 Tt : 1 tt (half tall, half short).

| Stage | Finding |
|---|---|
| Authoritative curriculum | **Correct.** "Punnett Squares and Monohybrid Crosses" (Lesson Notes, p.5; Teacher Note p.6): "If the tall plant is TT, all the offspring are tall. But if it is Tt, then about half the offspring are tall and half are short." The result is given **in words only, with no worked test-cross square**. The next item is "Worked Example – A Monohybrid Cross: Tt × Tt → 1 TT : 2 Tt : 1 tt → 3 tall : 1 short". |
| Digitised content | **Correct and complete.** The whole test-cross section is in one chunk. |
| Retrieval | **Correct.** That chunk ranked 2nd of 12. |
| AI summary / model interpretation | **The error was introduced here.** Asked for a test-cross Punnett square, the model found no worked one and used the adjacent Tt × Tt example, labelled as the test cross. It did so in 2 of 3 answers on 7 Dec. NEXA's own computed cross (Tt × tt → 1 Tt : 1 tt) was correct in every run. |

An early reading of the trace blamed the digitised content for this error. That was a fault in the tool's pattern, which counted "TT" anywhere near "test cross" as the error and so flagged correct sentences such as "reveals whether the tall parent is TT or Tt". The pattern is corrected, and the live case is now a test.

## Conclusion

The root cause of both errors is **the AI summarisation step**: the model summarising correct sources that are easy to misread (a list mixing acids and bases; a result given only in words, beside a different worked example). The authoritative curriculum, the digitisation of the text and retrieval were correct. Two contributing factors on the content side are the flattened table and the slide's mixed example list.

## What was tried, and the fix

**1. A changed instruction did not work (7 Dec, measured).** The Knowledge Service's answer instruction was given two rules: keep each source's own groupings, and never present one example as another. Re-tracing with 5 answers per question:

| Error | Before the change | After the change |
|---|---|---|
| Bases listed as acids | 0 of 5 (0 of 3 earlier) | **4 of 5** |
| Test-cross square | 4 of 5 (tool not yet reliable) | 4 of 5 (tool not yet reliable) |

The grouping rule made the acid/base error more frequent: the model kept the slide's mixed list "together", inside a table of acids. The test-cross counts were not reliable either: the tool compared table headers without regard to case, so a correct test-cross square (one parent t, t) could be counted as wrong. **Conclusion: the model's instruction is not a dependable control.** The same question gave 0 of 5 and then 4 of 5. The instruction is reverted to its earlier wording.

**2. The fix: science checks that do not depend on the model** (`v1/shared/science_checks.py`), applied by the Knowledge Service to every curriculum answer, so Tutor, Assessment & Feedback, Lesson Planning and Content & Media all receive checked answers:
- **acids and bases:** a known base listed as an acid (or the reverse), in a sentence list or in a table about acids (or bases). The term lists are expert rules, to be validated by the Chemistry teachers;
- **genetic crosses:** a Punnett square that does not match the cross it is drawn for, or a ratio stated for a cross that is not its result. Both are recomputed with NEXA's cross calculator (moved to `v1/shared/genetics.py`).

When a check finds an error, the model rewrites the answer once, told exactly what is wrong. If the error remains, or the model is unavailable, the sentence or table containing it is removed, and the answer says so ("NEXA's science check removed part of this answer…"). All 7 Dec live answers are test cases: the 4 wrong acid answers, the wrong test-cross squares, and the correct squares the old tool miscounted. `NEXA_SCIENCE_CHECKS=off` disables the checks.

The tracing tool now uses the same checks, and reports in how many answers the check intervened.

**3. Measured on the DGX (7 Dec, after deploying the checks; 5 answers per question):**

| Error | Final answers with the error | Science check intervened |
|---|---|---|
| Bases listed as acids | **0 of 5** (4 of 5 before) | 2 (both rewritten correctly) |
| Test-cross square | **0 of 5** (4 of 5 before) | 3 (1 rewritten, 2 with the wrong part removed and the reader told) |

The model still makes these errors in about half of its first drafts. The check stops them reaching the reader. The run also found one false alarm in a correct lesson-note sentence ("When base is added, H₂CO₃ neutralizes it"), read as an acid listed as a base. "is" no longer introduces a list, and "are" does so only when a known acid or base follows at once. The sentence is now a test case.

## Further actions

**Content (for the curriculum digitisation team):**
1. Two-column slide tables lose their structure in extraction ("Common Acids and Bases", slide 11). Improve the extraction, or re-digitise the slide with its table.
2. Suggest labelling slide 11's examples: "Strong acids: HCl, H₂SO₄; strong bases: NaOH, KOH; weak acids: CH₃COOH, H₂CO₃, HF; weak base: NH₃".

**Shared accuracy controls (item 2):** the science checks are the first shared control. Their rules grow, by subject, from teachers' verified corrections (item 4).

## Review of the 7 Dec accuracy pack (run 20261207-0822)

None of the 8 delivered diagrams had a scientific error; 7 were suitable as drawn. The strong/weak acid table did not name its rows "strong" and "weak", and the automatic check failed it correctly.

Of the 6 refusals:
- **3 were right:** a pH label "strong acid" at pH 5; a wave table without the examples asked for; definitions attached to the wrong genetic terms.
- **3 were wrong:**
  - the computed dihybrid cross: the completeness checker was not told that the Punnett square itself is drawn, so it reported it missing. Fixed: the checker is now told;
  - the nucleotide and wave-parts concept maps: a group heading had no source marker. The renderer draws flat concept maps only. Refusing is the safe outcome, so this is left as is for now.

**The AI summaries still contained errors the first science checks missed.** These summaries are also shown to teachers as "Curriculum sources" in Content & Media documents.

| Summary error | Why the check missed it | Fix |
|---|---|---|
| Test cross: a rewritten summary showed a T,t × T,t square with "50% Tt, 25% TT, 25% tt" | The rewrite used a plain-text grid in a code block, not a markdown table | The check now reads plain-text grids and their rule lines, and checks offspring percentages after a cross against NEXA's cross calculator |
| Dihybrid: "Rryy (round and yellow)", "rRyy (wrinkled and yellow)" | The check only compared crosses of the same gene | A new check: genotypes with the same dominant/recessive pattern must have the same phenotype, and different patterns different phenotypes |

Both live texts are now test cases, with the correct versions as controls.

## Review of the 8 Dec accuracy pack (run 20261207-2327): verify, don't chase

**Diagrams.** 10 of 14 were delivered, and none had a scientific error:
- the computed dihybrid cross (9 : 3 : 3 : 1) is now delivered;
- the wave comparison table names its rows;
- the acid table is correct but still does not name its rows "strong" and "weak".

The 4 refusals were right: pH labels at the wrong values; claims not in the passages; wrong or missing terms.

**AI summaries.** Three errors were in forms the checks did not know:
- a test-cross "genotypic ratio 1:1 (TT:Tt)", and a table with whole genotypes on its axes;
- a made-up dihybrid table ("Rw", "yR") and "genotypes RY, Ry, Rw, and yy";
- an F1/F2 summary saying the sources give no ratio (they give 3 : 1). This is misleading, not false science.

Catching each new form one by one does not end, so the checks now **fail closed for genetics**. NEXA shows only what it can verify:
- a Punnett-style table must match a cross named before it and recomputed by NEXA's calculator;
- a ratio labelled with genotypes must be that cross's result;
- a list of offspring "genotypes" must be genotypes.

Anything else is removed, and the answer says so. A correct square shown without the cross it belongs to is also removed, because NEXA cannot tell which cross it is for. This is a deliberate trade: completeness for accuracy. All three live texts are test cases, with correct controls.

## Review of the 8 Dec accuracy pack (run 20261208-0039)

9 of 14 diagrams were delivered, and none had a scientific error. Delivery varies between runs (8, 10 and 9 in the last three) because the AI designs each diagram afresh and a draft that fails a check is refused.

The review found **a fault in the science check itself: it removed correct science.** A correct "1 : 2 : 1" genotype ratio for Tt × Tt was removed from two answers, because the expected ratio was compared in sorted order (2 : 1 : 1). Ratios are now compared order-free. It also found one more summary error in a new form: a test cross given "1 (TT) : 2 (Tt) : 1 (tt)". Ratios written with each number labelled are now verified against the cross as well.

Re-checking the summaries of all three packs with the corrected checks:
- every summary error found by review is caught;
- no correct summary is changed.

Both live texts are test cases, the correct 1 : 2 : 1 among them.

## Review of the final 8 Dec accuracy pack (run 20261208-0637, release 3d2f78f)

10 of 14 diagrams were delivered (the most so far; the last four runs gave 8, 10, 9 and 10). **All 10 are scientifically correct** on manual review. The one the automatic check marked "WRONG", the strong and weak acids table, is correct: it says "fully dissociates" where the benchmark expects the word "ionise". 4 were refused, with nothing shown.

The fix for the 1 : 2 : 1 bug held: no correct ratio was removed. But the review found **five errors in AI summaries that the checks missed**, in three new forms:
- **the original acid/base error**, written so that the list did not name its subject: "A strong acid … Examples include HCl, H₂SO₄, and NaOH" (and NH₃ as a weak acid). The subject was in the sentence before;
- **offspring genotypes a cross cannot give**: "the possible genotypes of the offspring are TT, Tt and tt" for the test cross Tt × tt;
- **a two-number ratio labelled with three genotypes**: "3 : 1 (TT : Tt : tt)" (twice).

All three forms are now checked:
- an "Examples …" list takes its subject from the sentence before, when that sentence is about acids only or bases only;
- a list of offspring genotypes must be the offspring of the cross named before it (for "F2", the F1 self-cross);
- a ratio labelled with a different number of genotypes is removed.

Re-checking the five live packs found all five errors caught, and no new removals in the earlier packs. The live texts are test cases, alongside correct controls.

The summaries also hold errors that no deterministic check can catch, and teachers should judge them:
- a plant-height flow diagram whose F2 line speaks of "round and wrinkly seeds";
- a dihybrid "steps" list that gives the parents as homozygous, although the cross asked for is between heterozygotes;
- a misconception that "the scanner does not move the patient" (the curriculum defines pitch by the patient's movement);
- a worked example of a transverse wave travelling through air.

This is why the review pack labels the AI summary "not curriculum text", and why a teacher must sign off the genetics and acids items.
