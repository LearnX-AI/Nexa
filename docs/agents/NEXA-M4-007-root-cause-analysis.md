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

## Actions

**At the root (the summary step):**
1. **Done (this change):** the Knowledge Service's answer instruction, for students and teachers alike, now says: keep each source's own groupings and labels; never present one example as another; when the sources have no worked example, say so instead of constructing one. Its effect is measured by re-running the trace (both errors) and the RAG evaluation gate on deploy.
2. Genetics: NEXA's computed cross replaces AI-written worked examples for crosses. It is already used for diagrams and is correct by calculation.
3. A verification check on summaries (part of the shared accuracy controls, item 2): each classification ("X is a strong acid") and each worked example must match the passage it cites; one that does not is flagged to the teacher.

**Content (for the curriculum digitisation team):**

4. Two-column slide tables lose their structure in extraction ("Common Acids and Bases", slide 11). Improve the extraction, or re-digitise the slide with its table.
5. Suggest labelling slide 11's examples: "Strong acids: HCl, H₂SO₄; strong bases: NaOH, KOH; weak acids: CH₃COOH, H₂CO₃, HF; weak base: NH₃".

**Continuous improvement (item 4):**

6. Both cases become version-controlled regression cases: the question, the passages and the errors that must not appear.
