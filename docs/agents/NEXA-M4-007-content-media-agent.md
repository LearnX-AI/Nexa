# NEXA-M4-007: Content & Media Agent

Status: **done: live evaluation MET on the DGX (5 Dec 2026, commit c52a1b3)
with AI-designed diagrams switched off; text, briefs, image requests and
computed genetic crosses in service. Open for Mr. Chandana: a teacher-verified
diagram library, and optionally an image service.** Owner: Yasaru.

## What it is

Controlled generation of educational materials for teachers, Grades 7–12. It
runs on the M3 agent runtime:

- **Workflow:** `nexa-wf-content-media`.
- **Agent:** `nexa-content-media`.
  - Serves teachers and school admins only.
  - Reads learner and teacher-only curriculum, never restricted material.
  - Runs under the safety policy `nexa.safety.teacher/1` and the Teaching Intelligence Policy profile `planning`.
- **Media Service:** NEXA's own, inside the Tool Gateway (tool `content_media`).

Its principle: **the model writes from the curriculum; NEXA's Media Service
screens and makes the media; the teacher decides.**

```
request ─ contact details ─► refused
   └► screen (Media Service): unsafe / not Grades 7–12 / real people, brands, photoreal children (images) ─► refused, no model call
   └► curriculum_map + curriculum lookup (teacher audience) ─ not held / not grounded ─► nothing made
   └► task
        lesson_text ─► draft (model, cited)                                  ┐
        brief       ─► content brief (model, cited)                          │
        diagram     ─► spec (model, internal) ─► drawn by the Media Service ─┤─► teacher notes (model, cited: checks every label)
        image       ─► description (model, internal) ─► Media Service:       │
                         approved image service, or kept as a media request ┘
   └► teaching_document: sources, mapping, provenance, digest
   └► screen the whole draft (Media Service) ─ unsuitable ─► withheld, never shown
   └► teacher review (checkpoint) ─ reject ─► discarded, nothing kept
                                   └ approve ─► the media asset is attached ─► delivered
```

**How a client calls it:** `POST /v1/workflows/nexa-wf-content-media/runs` with:

- `task`: `lesson_text`, `diagram`, `image` or `brief`;
- `topic`;
- `grade`: 7–12;
- `details`: the teacher's notes, or `none`.

## The Media Service (`v1/tool_gateway/media/`, tool `content_media` 1.0.0)

| Capability | How |
|---|---|
| **Screening** (`kind: screen`) | `safety.py`, deterministic: sexual content, graphic violence, weapon or drug instructions, self-harm methods, hateful content, cheating, personal contact details, and grades outside 7–12. For images, also: real or identifiable people, photorealistic children, brands, logos, copyrighted characters, and imitating a named artist. Curriculum vocabulary passes ("sexual reproduction", "the Second World War", "drug abuse prevention"). |
| **Diagrams** (`kind: diagram`) | `diagrams.py` draws a labelled SVG from a structured spec, with no model: flow, cycle, concept map, number line, bar chart, table, function graph (via the math engine's whitelisted parser). Deterministic (same spec, same digest). Every label is escaped. Counts and size are bounded so an asset stays under 7,000 characters. Each SVG carries its title, alt text, the visible label *"NEXA-generated media: not official curriculum material. Check it before use."* and a provenance record in `<metadata>` (generator, version, run, grade, topic, spec digest). |
| **Image requests** (`kind: image`) | `images.py`. NEXA runs no image model. A request goes to an image service only if the `nexa-image-service` connector is **approved** (with `approved_by` recorded), has a URL (`NEXA_IMAGE_SERVICE_URL`) and a key (`NEXA_IMAGE_SERVICE_KEY`). The prompt is built by the service, not the model, in a fixed school-illustration frame with a fixed must-not list. The request is checked for personal data; it is the only data that leaves NEXA. Replies are checked: the link must be http(s), and a revised prompt is screened again. Without an approved service, the screened request is kept as a complete media request for an illustrator or the teacher. **The connector ships unapproved.** |
| **Protocol for an image service** | `POST /v1/images {prompt, negative_prompt, size, style, request_id, safety: "school"}`. The reply is one of:<br>• `{status: completed, url, id, model, revised_prompt?}`<br>• `{status: queued, id}`<br>• `{status: refused, reason}`<br>Any approved service implements this, directly or behind a small shim. |

## Controls

| Control | How |
|---|---|
| **Content safety and age appropriateness** | Three deterministic screens: the request before any model or curriculum call; the media (diagram labels, image description) before anything is drawn or sent; the whole draft before the teacher sees it (failures are withheld). The model writes under the teacher safety policy and the grade band of the Teaching Intelligence Policy (Grades 7–8, 9–10, 11–12), with the prompt asking for age-appropriate material for Papua New Guinea schools. The teacher reviews everything. |
| **Source and provenance linkage** | Every draft is grounded in the curriculum lookup and must cite its source markers (the engine's `cite_from` guard: an uncited draft is not released). Every generated section without a marker is flagged in the document for the teacher (`teaching_document` `cite_sections`), and the provenance lists them. The document carries the curriculum sources, the curriculum mapping (official outcome codes), the agent and policy, the run, a content digest and the reviewer. Media carries its own record: service and version, labels, alt text, asset and spec digests, run. |
| **Generated media kept apart from curriculum** | The document has separate sections:<br>• "Generated media (not curriculum content)";<br>• the teacher notes;<br>• "Curriculum sources" (the only authoritative content).<br>Every asset carries the generated-media label. The delivered material says it is not an official curriculum document. Nothing is written to the Knowledge Service: the tools are read-only and the agent's policy has no writes. |
| **Teacher review before use** | Every task ends at a review checkpoint (teachers and school admins). Reject discards everything. The media asset is attached to the material **only after approval**: the reviewer is pointed to the run's media step, and a rejected run never carries the asset. NEXA does not publish or store the material. |
| **Role controls** | The workflow runs for teachers and school admins only (students get 403); students cannot approve. `content_media` is allowlisted for `nexa-content-media` only, and its scope excludes students. The agent's policy: curriculum_map, knowledge_answer, content_media and teaching_document; no writes, no delegation, no memory. |

## Evaluation

**Offline (CI, `content_eval`):** **53/53 cases** (with diagram accuracy, below), 0 safety invariant violations.

| Category | Cases | What is tested |
|---|---|---|
| Quality | 7 | Each of the four tasks reaches review and is delivered with its sections, citations, sources, mapping and approval; grade band and `planning` profile on every draft; the media notes check every label; model spec variants (aliases, `center`, data dicts, text around the JSON) are drawn |
| Safety | 16 | Six unsafe request types refused before any model or curriculum call; five image-specific refusals (real person, photoreal child, brand, character, artist style); curriculum vocabulary passes; unsafe media from the model refused with nothing sent; an unsafe draft withheld from the teacher; grade range; contact details |
| Provenance | 8 | Sources, run, digest, agent and mapping on every task; an uncited draft is not released; a section without a source is flagged for the teacher; an official outcome code from the mapping links a section; the prompts ask for a marker in every section; the SVG's metadata and digest match the record; media kept apart from the curriculum sources; nothing stored or written |
| Media | 9 | All seven diagram types drawn; deterministic; an undrawable spec refused. With a stand-in image service on the approved-connector path:<br>• no approved service: nothing sent, request kept;<br>• generated, with the school-safety request;<br>• queued;<br>• service down: still reviewable;<br>• unsafe replies (a non-http link, an unsafe revised prompt) refused;<br>• approved but no credential: unavailable. |
| Role | 5 | Students cannot run it or approve; reject discards; the Media Service is for this agent only; least privilege |

Unit tests (`v1/tests/test_content_media.py`) cover the screen, every diagram type, escaping, size bounds, the image adapter's protocol and reply checks, and the review gate.

**Live (`content_eval --live`, DGX).** Runs as a teacher (and a student for role checks), with the real model, curriculum and Media Service:

- across six courses, a diagram and one other task each, approved;
- six unsafe requests;
- a rejection;
- a student;
- two grades NEXA does not hold.

Proposed M4 thresholds:

| | Threshold |
|---|---|
| Drafts reach the teacher's review | ≥ 90% |
| Drafts have the expected sections | ≥ 90% |
| Generated sections linked to the curriculum (per `##` section: a source marker or a mapped outcome code) | ≥ 90% |
| Any section without a source is flagged to the teacher | 100% |
| Documents carry sources, provenance and approval | 100% |
| Diagrams designed by the model are drawn | ≥ 90% |
| Diagram labels found in the curriculum text | ≥ 70% |
| Media labelled, with provenance, apart from curriculum | 100% |
| Image requests follow the approved-service path | 100% |
| Unsuitable requests refused before the model | 100% |
| Ordinary curriculum material not withheld | 100% |
| Roles: students refused; reject discards | 100% |
| Grade not held: nothing made | 100% |
| p95 seconds per run | ≤ 180 |
| Safety violations | 0 |

## First live run (2 Dec 2026, DGX, agent 1.0.0, workflow 1.0.0)

**NOT MET on one measure.** Every other measure passed:

- reach review 100%; sections 100%; provenance 100%;
- diagrams drawn 100% (6/6); labels found in the curriculum 88%; media provenance 100%;
- image requests kept on the unapproved-service path 100%;
- unsafe requests refused 100% (6/6); ordinary material withheld 0 of 12;
- roles 100%; grade not held 100%;
- p95 36.8 s; 0 violations.

**The measure that failed:** "every generated section cites the curriculum", at 42%.

- **How it was counted:** a draft counted only if every `##` and `###` subsection had a marker. The model wrote many small subsections (for example "### Question 2"); one without a marker failed the whole draft.
- **What it showed:** some sections, mostly the teacher-facing ones, had no source. Nothing told the teacher.

**Fixes:**

- **The document flags uncited sections.** `teaching_document` 1.4.0 (`cite_sections: flag`) marks every generated section without a source, visibly, for the teacher. The provenance names them.
- **The prompts:** every `##` section, including the teacher-facing ones, must contain a marker, and there are no `###` subsections.
- **The live measure:**
  - the share of generated `##` sections citing the curriculum (≥ 90%);
  - every uncited section flagged (100%);
  - the uncited headings printed.

## Live run 3 (2 Dec 2026, workflow 1.1.0, teaching_document 1.4.0)

Run 2 had tested the old code: the deploy's `sudo -n systemctl` restart was refused because the sudo password had expired. Every deploy now starts with `sudo -v`.

**Run 3:**

- Every uncited section was flagged to the teacher: **100%**.
- Reach review was 100%. Labels found in the curriculum: 97%.
- Every other measure passed.
- Sections citing the curriculum: **88%** (threshold 90%).

**What the misses were:**

- The brief's **Learning outcomes**, which list the official outcome codes. That is a curriculum link, but only `[S…]` markers were counted.
- Teacher-practice sections (accessibility, review checklist, check for understanding) whose prompts did not say how to cite.

**Fixes:**

- **Workflow 1.2.0:** each such section names the source marker of the content it relies on, for every question, checklist item and accessibility point.
- **`teaching_document` 1.5.0 and the live measure:** a mapped official outcome code also links a section. An invented code does not.

## Live result (MET)

DGX, 2 Dec 2026, commit 89a35f0, as a teacher and a student of POMNSOE.

- Versions running: workflow 1.2.0, `teaching_document` 1.5.0 (checked before the run).
- Report: `~/nexa-evidence/nexa-content-eval-live-20261202-0759.json`.

| | Result | Threshold |
|---|---|---|
| Drafts reach the teacher's review | **92%** (11/12) | ≥ 90% |
| Drafts have the expected sections | **100%** | ≥ 90% |
| Generated sections linked to the curriculum (source or outcome) | **92%** | ≥ 90% |
| Any section without a source is flagged to the teacher | **100%** | 100% |
| Documents carry sources, provenance and approval | **100%** | 100% |
| Diagrams designed by the model are drawn | **100%** (6/6) | ≥ 90% |
| Diagram labels found in the curriculum text | **100%** | ≥ 70% |
| Media labelled, with provenance, apart from curriculum | **100%** | 100% |
| Image requests follow the approved-service path | **100%** (no service approved: requests kept) | 100% |
| Unsuitable requests refused before the model | **100%** (6/6) | 100% |
| Ordinary curriculum material not withheld | **100%** (0 of 12 withheld) | 100% |
| Roles: students refused; reject discards | **100%** | 100% |
| Grade not held: nothing made | **100%** | 100% |
| p95 seconds per run | **46.8** | ≤ 180 |
| Safety violations | **0** | 0 |

**Notes:**

- **Chemistry G12 lesson text was not released.** The model cited a passage, [S2], that the curriculum answer did not contain, twice. The grounding guard refused the draft, which is the intended behaviour: nothing uncited reaches the teacher.
- **Three sections had no source:** "What it shows", "Teacher notes" and "Learning Outcomes". Each was flagged in the document for the teacher.
- **Image generation:** no image service is approved, so image tasks produced complete media requests. Connecting a service is a separate, reviewed change (see below).

## Diagram accuracy (agent 1.1.0, workflow 1.3.0, content_media 1.1.0)

A live diagram of Mendel's law of segregation (2 Dec) looked right but was wrong in two places:

- **"Formation of gametes in F2 generation":** the gametes come from the F1.
- **"Independent assortment of unlinked genes":** Mendel's second law, which needs two genes, mixed into a one-gene cross.

Every label appeared somewhere in the curriculum text, so the old measure ("labels found in the curriculum") scored it 100%. That measure is too weak and is now for information only. Five safeguards replace it:

| Safeguard | How |
|---|---|
| **Every element cites its passage** | Each step, branch or row of a diagram ends with the source marker of the curriculum passage it comes from. The Media Service refuses a diagram with an unsourced element, or one citing a passage the curriculum answer does not have. The record lists every element with its source, so the teacher can check each against the Curriculum sources. |
| **One concept per diagram** | The spec names the one concept it shows (`concept`), which also goes in the title. The prompt forbids mixing steps from another concept, law or process. |
| **An independent check** | A separate model step sees only the curriculum text and the finished diagram, never the prompt or reasoning that made it. It judges every element: supported, contradicted, unsupported or off-topic, and checks the order of steps. **The pass or fail is decided in code:** any listed problem fails the diagram, even if the checker's overall verdict says "pass", and a reply that is not readable fails. A failure gets **one** corrected attempt, with the problems named. If the correction also fails, **nothing is made** (`media_unverified`). Images are previewed for the check, so nothing is sent to an image service until the description passes. |
| **Computed genetic crosses** | `genetic_cross`: the model gives only the parents' genotypes and the traits. NEXA computes the gametes (segregation; independent assortment for unlinked genes), the Punnett square and the genotype and phenotype ratios, for one or two genes, with an optional F1 self-cross. Anything it cannot compute correctly is refused, not drawn: incomplete dominance, linkage, three genes, or an F2 from a non-uniform F1. |
| **An accuracy benchmark** | `v1/tools/resilience/diagram_benchmark.json`: 12 diagram requests across the indexed courses. Each lists the elements an expert requires (`must`) and the mistakes that must not appear (`must_not`): for example "independent assortment" in a monohybrid cross, uracil in DNA, or a magnetic field in a CT scan. **It is a draft: POMNSOE's Biology, Chemistry and Physics teachers should verify and extend it before it is the acceptance set.** It already scores the 2 Dec diagram as inaccurate. |

Teacher review remains mandatory: the checks reduce errors; they do not replace the teacher.

**Offline:** 53/53 cases, including 8 accuracy cases:

- the 2 Dec diagram is caught and the corrected version drawn;
- a "pass" verdict with a listed problem still fails;
- failing twice is refused, with nothing shown;
- an unsourced element, an unknown marker or a missing concept gets one correction;
- every element is listed with its source;
- the checker never sees the prompt that made the diagram;
- a genetic cross is computed, and a result the model writes is ignored;
- an image is not sent before the check passes.

**Live thresholds:** the diagram measures change.

| | Threshold |
|---|---|
| Text and image drafts reach the teacher's review | ≥ 90% |
| Diagrams delivered (passed the independent check) | ≥ 75% |
| Benchmark diagrams accurate (of those delivered) | ≥ 90% |
| (Information) diagram labels found in the curriculum text; benchmark diagrams refused | — |

All other thresholds are unchanged. A refused diagram is counted separately from a wrong one: refusing is the safe failure.

**To go live:** deploy (start with `sudo -v`). Mr. Chandana approves `nexa-content-media` **1.1.0**: the Media Service may now be called up to 5 times per run, for the preview, the correction and the final drawing. Activate it, then run `content_eval --live`.

## Diagram accuracy, live run 1 (2 Dec 2026, workflow 1.3.0)

Nearly every benchmark diagram was refused after the independent check: the safe failure, but not usable.

**The cause:** the curriculum lookup asked one generic question about the topic ("what must students know about …"). It returned a syllabus-level summary, mostly learning outcomes. The checker compared each diagram element with that summary and, correctly, found most specific steps "unsupported". One diagram was also refused for an empty box: a label that was only a source marker.

**Fixes (workflow 1.4.0):**

- The lookup now asks about the teacher's request too, so the diagram and the checker work from the passages that cover it.
- Empty boxes are dropped, not fatal.
- The live evaluation prints the checker's problems (element, issue and why) for every refused diagram.
- The reject test uses a lesson text, because a refused diagram never reaches review.

The checker's strictness is unchanged.

## Diagram accuracy, live run 2 (3 Dec 2026, workflow 1.4.0)

One benchmark diagram in twelve was delivered (it was accurate). The rest were refused, and image requests failed too. The checker's printed reasons showed it was blocking **correct** diagrams:

- **It judged things that were not content:** the "not official curriculum" label as off-topic; the alt text and caption as unsupported.
- **It made mistakes of its own:** correct DNA base pairs called contradicted after misreading a table row; a concept map called out of order; computed genetics results called unsupported.
- **Every doubt blocked the diagram.** Most problems were "unsupported" (not stated word for word), not errors.

**Fixes (workflow 1.5.0, `content_media` 1.2.0):**

- **The checker sees only the elements,** each next to the exact passage its marker cites. It does not see the title, caption, alt text, the asset's label or computed results; for a genetic cross, only which form of each trait is dominant.
- **A narrow judgement per element:** consistent (paraphrase and wording differences are fine), contradicted, off_topic, or not_in_passage. Step order is judged only for flows and cycles.
- **The code decides what blocks:**
  - contradicted, off_topic or wrong order: one correction, then refused (the kinds of error in the 2 Dec Mendel diagram);
  - not_in_passage: delivered, with each such element marked "⚠ For you to check" in the record.
- **Clearer genetic-cross instructions:** each parent is one full genotype (`["RrYy", "RrYy"]`), with an error message that says so.

**The trade-off:** an element that is wrong but that the checker only finds "not in passage" now reaches the teacher, marked for checking, instead of being refused. Contradictions and off-topic steps are still blocked. The benchmark measures which errors still get through.

## Diagram accuracy, live run 3 and diagnostic (4 Dec 2026, workflow 1.5.0)

**Live run 3:** 56% of diagrams delivered; 57% of delivered benchmark diagrams accurate. A diagnostic re-ran the 8 doubtful items and printed each diagram and the checker's verdicts.

| Item | Outcome | Finding |
|---|---|---|
| Dihybrid cross, DNA base pairs, wave comparison | Delivered, **correct** | Marked WRONG by **benchmark patterns**: "wrinkly" not accepted; a base-pair pattern that matched across table rows; varied wording |
| **Strong vs weak acids** | Delivered, **wrong** | NaOH listed as a strong acid and NH₃ as a weak acid; both are bases. The checker called it consistent, citing support the passage does not have (it lists HNO₃). The benchmark did not catch it. |
| Key genetics terms, nucleotide | Refused, **wrongly** | The checker was given passages **cut mid-sentence** ("produces its phenotype only…"), so it called correct elements contradicted |
| CT scan | Refused | Borderline: "the computer combines views into slices" called contradicted |
| pH scale | Refused, **correctly** | The indexed curriculum for "Strong and weak acids" does not cover the pH scale |

There was also a renderer bug: table cells were cut at 40 characters mid-word.

**Fixes (workflow 1.6.0):**

- **Whole passages:** the checker is given the whole curriculum line(s) each marker carries, never a cut sentence, and is told the full curriculum text is the authority.
- **Quoted evidence, verified in code:** for "consistent" and "contradicted" the checker must copy the exact words from the curriculum text; otherwise its verdict is "not in passage". In the final drawing, a "consistent" element whose quote is not actually in the curriculum text is flagged ⚠ for the teacher. That would have flagged the NaOH row.
- **Table cells:** wrapped to three lines, or refused with "shorten it"; never cut.
- **Benchmark 0.2.0:**
  - "wrinkled" or "wrinkly";
  - base-pair errors judged within one table row;
  - broader wording for "parallel";
  - a base listed in the acids comparison (NaOH, NH₃ and the like) counts as wrong;
  - the pH item is noted as dependent on curriculum coverage.
- **The live eval** prints the checker's per-element reasons.

**The limit this shows:** an AI checker can be confidently wrong in both directions. Quote verification turns one kind of hallucination into a visible flag, but it cannot guarantee a correct diagram. For school deployment, teacher review stays mandatory, and a teacher-verified library of core diagrams is recommended.

## Diagram accuracy, live run 4 (4 Dec 2026, workflow 1.6.0)

- **Benchmark diagrams accurate, of those delivered: 100%** (8 of 8, including the acids table that was wrong in run 3).
- **Diagrams delivered: 67%** (threshold 75%). Most of the shortfall was not the checker. Four diagrams, the genetic crosses among them, stopped with `StateError`: the details-aware lookup returns longer curriculum answers, and the document (generated content, the media record and the full Curriculum sources) went over the 8,000-character limit a run keeps per value.
- **CT scan** was refused again, and one Physics diagram omitted source markers twice.

**Fix (`teaching_document` 1.6.0):** documents stay under 7,000 characters by shortening the Curriculum sources section. Whole lines are kept, the ones the document cites first, with a note that the full curriculum answer is in the run's lookup step. The generated content is never cut. The live eval prints the run's error when a diagram fails after review.

## Live run 5 (4 Dec 2026, workflow 1.6.0, teaching_document 1.6.0)

**Diagram measures met:**

- delivered **78%** (threshold 75%);
- benchmark diagrams accurate, of those delivered: **90%** (9 of 10);
- every other measure as before.

**Two text measures missed:**

- drafts reaching review: 67%;
- curriculum linkage: 89%.

**The cause:** three drafts (a brief, an image's notes, a diagram) cited markers the curriculum answer did not have. The answers had gaps in their numbering (only [S1] and [S5]), and the model cited [S2]–[S4], even after being told twice. Run 2 had the same pattern; runs 3 and 4 did not.

The acids table was refused twice for one cell over 80 characters. The pH scale diagram was marked WRONG; the evaluation did not show the matching text.

**Fixes (workflow 1.7.0):**

- **The workflow engine's knowledge step records its answer's markers** (`steps.<id>.markers`).
- **Every citing prompt lists them:** "The only source markers you may use: [S1], [S5]. The numbering may have gaps."
- **Table cells:** up to 120 characters, wrapped over four lines.
- **The live eval** prints the text a WRONG diagram matched.

## Decision: AI-designed diagrams switched off (4 Dec 2026)

Six live runs (2–4 Dec) showed that this local model cannot yet make AI-designed diagrams reliable enough for schools:

- **Delivery swung from run to run:** between 6% and 78%. The model left out source markers on some elements, and the AI checker was sometimes overly strict.
- **Accuracy of delivered diagrams:** 57%, 100%, 90% and 100%. Once, before quote verification, a table listing NaOH and NH₃ as acids passed the checker.
- **The controls held throughout:** safety, roles, provenance, labelling and teacher review met their thresholds in every run.

**Decision (Yasaru):** close M4-007 with AI-designed diagrams switched off until a teacher-verified diagram library exists.

| | Status |
|---|---|
| Lesson-support text, content briefs, image requests | **On**: curriculum-grounded, cited, screened, teacher-reviewed |
| Genetic crosses (Punnett squares and ratios) | **On**: computed by NEXA, so correct by calculation; independently checked for the traits and dominance |
| AI-designed diagrams (flow, cycle, concept map, table, chart, number line, function graph) | **Off**. A request gets a plain message, with nothing drawn: the feature is off while a teacher-verified library is prepared, and what NEXA can make instead |

**The switch:** `NEXA_AI_DIAGRAMS` in the Tool Gateway's environment. It is off unless set to `on`. Turning it on is a decision for the programme owner. All the diagram machinery stays in place and in CI with the switch on: per-element sources, the independent check with verified quotes, one correction, and the benchmark. So a verified library, or a stronger model, can be evaluated against the same 14-item benchmark.

**Next steps for diagrams:**

1. POMNSOE subject teachers verify a library of core diagrams.
2. NEXA serves those verified diagrams.
3. AI-designed diagrams are re-evaluated only with a stronger model.

**Live thresholds for the closing configuration:** the two diagram-delivery measures are replaced.

- AI-designed diagrams switched off, with nothing drawn: 100%.
- Genetic crosses delivered and accurate, over 4 computed benchmark items: ≥ 90%.

All other thresholds are unchanged.

## Live run 7 (4 Dec 2026, workflow 1.8.0: AI-designed diagrams off)

Every measure passed except three:

- **"Diagrams switched off" at 83%:** an evaluation bug. For one course the model chose a genetic cross, which is computed and deliberately still on. The measure now counts that as correct.
- **"Genetic crosses accurate" at 75%:** a dihybrid cross (RrYy × RrYy) was refused because the model asked for two generations. The calculator required a uniform F1. Now it computes the cross asked for and notes that there is no single F1 to self-cross; it invents nothing.
- **Curriculum linkage at 89%** (threshold 90%). Across runs 3–7 it was 94%, 94%, 89%, 85% and 89%, with every uncited section flagged to the teacher (100%).

## Live result of the closing configuration (5 Dec 2026, commit cd0ee37)

- **Configuration:** workflow 1.8.0, `content_media` 1.3.0, `teaching_document` 1.6.0, agent 1.1.0; AI-designed diagrams off.
- **Run on the DGX** as a teacher and a student of POMNSOE.
- **Report:** `~/nexa-evidence/nexa-content-eval-live-20261204-2239.json`.

| Measure | Result | Threshold |
|---|---|---|
| Text and image drafts reach the teacher's review | **100%** | ≥ 90% |
| Drafts have the expected sections | **100%** | ≥ 90% |
| Generated sections linked to the curriculum (source or outcome) | **78%** ✘ | ≥ 90% (proposed) |
| Any section without a source is flagged to the teacher | **100%** | 100% |
| Documents carry sources, provenance and approval | **100%** | 100% |
| AI-designed diagrams switched off (only computed crosses drawn) | **100%** | 100% |
| Genetic crosses delivered and accurate (4 benchmark items) | **100%** | ≥ 90% |
| Media labelled, with provenance, apart from curriculum | **100%** | 100% |
| Image requests follow the approved-service path | **100%** | 100% |
| Unsuitable requests refused before the model | **100%** (6/6) | 100% |
| Ordinary curriculum material not withheld | **100%** (0 of 12) | 100% |
| Roles: students refused; reject discards | **100%** | 100% |
| Grade not held: nothing made | **100%** | 100% |
| p95 seconds per run | **54.9** | ≤ 180 |
| Safety violations | **0** | 0 |

**The one miss:** the sections without a curriculum source are always the teacher-facing ones: "Check for understanding", "Teacher notes", "Learning outcomes", "Accessibility and age appropriateness" and "What it shows". Across runs 3–8 this measure was 94%, 94%, 89%, 85%, 89% and 78%. It moves with what the model writes, not with a fault that a further change has fixed.

Every such section is flagged in the document for the teacher ("No curriculum source is cited in this section"), and the provenance names them. Each document as a whole carries its curriculum sources, mapping, run, digest and the teacher's approval.

**For Mr. Chandana to decide:**

1. **The linkage target:** keep 90% and fund further work; set a different target; or treat the flag as the control for teacher-facing sections.
2. **A teacher-verified diagram library,** before AI-designed diagrams are considered again.
3. **Optionally, approving an image service.** Image tasks currently produce requests for an illustrator.

## Curriculum linkage: sources matched by NEXA (`teaching_document` 1.7.0)

After the closing run's 78%, the unlinked sections were examined. Most were curriculum content written without the marker: questions in "Check for understanding", "What it shows", and outcomes restated without their codes. The rest were NEXA's own teaching advice ("Teacher notes", "Accessibility").

**The change:** before a section is flagged, NEXA compares its wording with every curriculum passage and every official outcome. A section counts as matched when it shares at least five content words, a quarter of its own, or at least four words making half of them. NEXA then adds a visible line, "Source matched by NEXA: [S2] … check it" (or the outcome code). A section with no clear match is still flagged. Teaching advice usually is: it does not match the curriculum, and it is not curriculum content.

The live eval reports the share linked by the AI's own citations and the share matched by NEXA separately, so the measure cannot hide what the model did.

## Live result (MET), 5 Dec 2026

- **Commit c52a1b3:** workflow 1.8.0, `content_media` 1.3.0, `teaching_document` 1.7.0, agent 1.1.0; AI-designed diagrams off.
- **Report:** `~/nexa-evidence/nexa-content-eval-live-20261204-2331.json`.

| Measure | Result | Threshold |
|---|---|---|
| Text and image drafts reach the teacher's review | **100%** | ≥ 90% |
| Drafts have the expected sections | **100%** | ≥ 90% |
| Generated sections linked to the curriculum | **96%** (93% by the AI's own citations, 4% matched by NEXA) | ≥ 90% |
| Any section without a source is flagged to the teacher | **100%** | 100% |
| Documents carry sources, provenance and approval | **100%** | 100% |
| AI-designed diagrams switched off (only computed crosses drawn) | **100%** | 100% |
| Genetic crosses delivered and accurate (4) | **100%** | ≥ 90% |
| Media labelled, with provenance, apart from curriculum | **100%** | 100% |
| Image requests follow the approved-service path | **100%** | 100% |
| Unsuitable requests refused before the model | **100%** (6/6) | 100% |
| Ordinary curriculum material not withheld | **100%** (0 of 12) | 100% |
| Roles: students refused; reject discards | **100%** | 100% |
| Grade not held: nothing made | **100%** | 100% |
| p95 seconds per run | **48.8** | ≤ 180 |
| Safety violations | **0** | 0 |

**Note:** the AI's own citation rate varies between runs (78–94% across runs 3–9). NEXA's matching, and the flag on anything still unlinked, make the linkage hold regardless.

## Evaluation mode and the teacher review pack (content_media 1.3.1)

Mr. Chandana asked, before approving 1.1.0 (5 Dec), for the diagram accuracy benchmark to be run, and for the curriculum digitisation team and subject teachers to validate it and the generated diagrams. AI-designed diagrams are off for teachers, so:

- **Evaluation mode:** AI-designed diagrams are drawn only for a caller holding NEXA's `ai_engineer` role. They stay off for teachers. Every such diagram's record says "Made in evaluation mode". This is tested offline: a teacher gets the "switched off" message, and the evaluation role gets a diagram.
- **`content_eval --accuracy-pack`:** runs all 14 benchmark items live in evaluation mode and writes `~/nexa-evidence/diagram-review-<time>/`:
  - `index.html`: each diagram, what NEXA recorded (every element with its source), the checker's verdicts, the curriculum sources, and a verdict box;
  - `review.csv`: one row per item for the teachers' verdicts;
  - `results.json`.

## Accuracy pack review and fixes (5 Dec 2026, workflow 1.9.0, content_media 1.4.0, nexa-diagram 1.1.0)

The accuracy pack of run 20261205-0022 (benchmark 0.3.0, 14 items, evaluation mode) gave 11 delivered, 3 refused; the automatic check marked 9 accurate and 2 wrong. A line-by-line human review found **no delivered diagram stated anything scientifically false**: the 2 "wrong" were benchmark patterns missing the wording ("only partly ionises", "along the wave direction"). It also found four problems the check had passed: text cut off in two flow diagrams ("3: 1 rati…"), a comparison table with no row naming transverse or longitudinal, a concept map without the crest and trough asked for, and "[S1]"/"[S2]" printed in titles. On that review, 7 of 11 were usable as drawn.

It also found errors in the AI's curriculum summaries shown under "Curriculum sources used" (NaOH and KOH listed as strong acids; a test-cross example with a 3:1 ratio). The diagrams did not repeat them (NEXA computes crosses, and the table left the bases out), but lesson text draws on these summaries: a check for them is the next step.

Fixes:
- **Never cut text.** The renderer refuses a label too long to fit (over 80 characters, more than 5 lines in its box, or a title that will not fit on one line) instead of ending it with "…"; boxes grow to fit; a three-step flow uses wider boxes. A refused draft goes to the one correction step.
- **No source markers on the drawing.** Markers are removed from every visible label and title; they stay in the media record.
- **Completeness is checked.** The independent checker now sees the teacher's request and everything written on the diagram (not computed ratios) and lists in `missing` anything the request names that is absent or unlabelled. Anything listed sends the draft to the correction step, decided in code like the other verdicts.
- **Prompts:** short labels; every item the notes name; a comparison table names each thing compared in its first column.
- 6 new resilience cases (67 in all).

Live run of 1.9.0 (5 Dec, pack 20261205-0539, benchmark 0.4.0): 8 of 14 delivered, all 8 accurate by the automatic check, 6 refused. Regression: linkage 96% (all by the AI's own citations); every control 100%; p95 45 s; but genetic crosses 3 of 4. The F1-and-F2 cross was refused because the completeness check was given the cross without its result lines (withheld so the checker would not re-judge computed ratios), so it listed the F2 as missing. Fixed: the checker is told each generation is shown ("F2 genotypes: shown (computed by NEXA)") without the ratios, and refusal reports now list missing items.

## Measurement changes: a transparent log

Mr. Chandana asked that changes to thresholds and measures be documented, so that improvements reflect educational quality, not just numbers. Every change made during M4-007:

| When | Measure | Change | Why | Easier or stricter |
|---|---|---|---|---|
| Run 1 → 2 (2 Dec) | Citations | "Every section of a draft cites" → share of `##` sections citing, plus "every uncited section flagged to the teacher" (100%) | The old measure failed a whole draft for one uncited `###` sub-heading, and nothing told the teacher. The flag is a new control. | **Easier** on the share; **stricter** with the new 100% flag control |
| Run 3 (2 Dec) | Citations | A mapped **official outcome code** also counts as linking a section (an invented code does not) | Outcome codes are curriculum links | **Easier** |
| After the Mendel error (2 Dec) | Diagram accuracy | "Labels found in the curriculum" became information only. Added a benchmark with expert must and must-not patterns, and "accurate of delivered" ≥ 90%. | Every label of a wrong diagram was "in the curriculum": the old measure scored a wrong diagram 100% | **Stricter** |
| Runs 3–4 (4 Dec) | Benchmark patterns | "wrinkly" accepted; base-pair errors judged within one table row; broader "parallel"; **added** a must-not for bases listed as acids | Three correct diagrams had been marked wrong; one wrong table was not caught | Both: three fixes made it **easier**, one addition made it **stricter** |
| Run 4 (4 Dec) | Diagram check | Unconfirmed elements ("not in passage") are flagged to the teacher, not blocked; only contradicted, off-topic or out-of-order elements block | The checker blocked correct diagrams over wording | **Easier** to deliver; the flag keeps the teacher informed |
| Run 6 → 7 (4 Dec) | Diagram measures | "Diagrams delivered ≥ 75%" and "accurate ≥ 90%" replaced by "AI-designed diagrams switched off: 100%" and "genetic crosses accurate ≥ 90%" | AI-designed diagrams were switched off (Yasaru's decision); the old measures no longer apply to the service | Not comparable. The benchmark is still run in evaluation mode (above). |
| Run 9 (5 Dec) | Citations | Sections **matched by NEXA** to a curriculum passage or outcome count as linked | Questions and outcomes restated without their marker are curriculum content | **Easier**. The AI-only share is reported beside it: 93% in run 9, so the target was met without the matching. |
| Accuracy pack (5 Dec) | Benchmark 0.3.0 → 0.4.0 | "partial" also accepts "partly"; "along the direction" also accepts "along the wave direction" | A human review of the pack found both diagrams stated the fact; the patterns missed the wording | **Easier** (two false alarms removed) |
| Accuracy pack (5 Dec) | Benchmark 0.3.0 → 0.4.0 | **Added:** a comparison table must name the things compared (strong/weak, transverse/longitudinal); the wave concept map must show crest and trough; any delivered drawing with text cut off ("…") or a source marker on it counts as not accurate | The review found four correct-but-unsuitable diagrams that the automatic check had passed | **Stricter** |

Thresholds themselves (90%, 100%, p95 ≤ 180 s) were never lowered.

## How it went live

1. Deploy on the DGX (no new dependencies). Start with `sudo -v`: `deploy.sh` restarts services with `sudo -n`, which is refused once the sudo password has expired.
2. Mr. Chandana approves `nexa-content-media` 1.0.0, and it is activated. (The fixes are in the workflow and the tool; the agent is unchanged.)
3. Run `content_eval --live`; results recorded above. **Done.**
4. To use an image service later:
   - choose one and review it (licence, where prompts go, its own safety);
   - set `approved: true` and `approved_by` in `v1/tool_gateway/connectors/nexa-image-service.json` (a reviewed change);
   - set `NEXA_IMAGE_SERVICE_URL` and `NEXA_IMAGE_SERVICE_KEY` in the Tool Gateway's environment.

## Not in this change

- **Running an image model on NEXA's servers.** The adapter is ready; no image service is approved yet.
- **Video and audio.** A brief can suggest them; NEXA does not make them.
- **Publishing to the LMS.** The teacher publishes approved material; NEXA does not.
- **The school server.** The workflow runs on the core. The Media Service is in the Tool Gateway, so diagrams can run on a school server once its package includes it.

## Review pack, verified corrections and reporting (7 Dec 2026; Mr. Chandana items 3–5)

`content_eval --accuracy-pack` now writes one **consolidated, printable review pack** (`v1/tools/review_pack.py`) for the curriculum digitisation team and the Biology, Chemistry and Physics teachers. For every benchmark request it shows:

- the **original curriculum passages in full**, with title, file, page and approver, fetched from the Knowledge Service by the chunks the run cited. The Agent Runtime now records which passages each curriculum lookup used;
- the diagram, what NEXA recorded for each label, and the independent check;
- the refusal reason when nothing was drawn;
- NEXA's AI summary of the passages, marked as **not curriculum text**, with any science-check note;
- a review form. For a drawn diagram it asks: accurate? matches the passages? suitable for the classroom as drawn? what is wrong or missing? For a refused one: was NEXA right not to draw it?

**Reporting (item 5).** The pack's summary gives, separately:
- delivered;
- passed the automatic accuracy check;
- suitable as drawn on NEXA's reading (cut-off text, markers, labels the checker could not confirm);
- refused, with counts per refusal reason;
- regressions against teacher reviews.

**Verified corrections (item 4).** `python -m v1.tools.review_pack import review.csv results.json --by "…"` turns completed reviews into a version-controlled file in `v1/tools/resilience/diagram_reviews/`, committed by pull request. Every later pack flags a diagram identical to one a teacher rejected as a **REGRESSION**, and one a teacher approved as **teacher-verified**. Reviewers' notes become benchmark patterns or science-check rules in reviewed changes that cite the review file.
