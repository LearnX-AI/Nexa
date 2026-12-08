# NEXA-M4-008: School Insights & Learning Analytics Agent

Status: implemented; live evaluation MET (run 2, 5 Dec 2026); agent `nexa-school-insights` 1.0.0 in the **evaluation** state (runnable only by the evaluator role, never by general users; see NEXA-release-governance.md), awaiting approval and confirmation of the provisional GOV-001 rules.
Owner: NEXA AI engineering (Yasaru).

## What it is

An agent for authorised staff that turns **approved, aggregated school data** into explainable insights:

| Capability (task) | How |
|---|---|
| Summarise approved school-level learning patterns | `summary`: % of outcome assessments met and mean score, overall and by grade and subject; the weakest and strongest outcomes |
| Identify curriculum/competency gaps | `gaps`: outcomes under 50% met, with whether they have been taught; outcomes not yet taught |
| Surface usage/content trends | `trends`: changes of 5 points or more from the previous period; `usage` (school leaders): NEXA sessions per active learner and approved materials, with the previous period |
| Teacher/school support insights | `support`: named rules S1–S5 (below), each pointing to the findings it comes from |
| Support national intelligence workflows | A school leader approves a report for national reporting; the approved run is the record (aggregates only) |

**NEXA's insights service computes every number. No model is involved, and no learner record is accepted, stored or returned.** The model only writes a short summary of the computed findings, and NEXA checks that summary before showing it.

## Decisions (5 Dec 2026, Yasaru)

- **Data source:** approved aggregate datasets loaded by a data steward. NEXA holds no learner-level rows (it keeps no marks: M4-005).
- **NEXA-GOV-001 rules:** the document is not in the repository, so NEXA enforces **safe defaults, marked provisional** in one reviewed file (`v1/tool_gateway/insights/rules.json`) until they are confirmed against GOV-001.
- **Roles:**
  - `school_admin`: their own school, all analyses including NEXA use, approves national reports.
  - `teacher`: their own school at grade/subject/outcome level, without NEXA use data.
  - `auditor`: reads the records (runs, traces, query log) but does not run insights.
  - `national_admin` has no direct access. National workflows receive only leader-approved reports.

## Aggregation and minimisation rules (provisional, rules 1.0.0)

| Rule | Value |
|---|---|
| Smallest group shown | 10 learners (the largest row of a group, since one learner appears in several outcome rows) |
| Complementary suppression | when a total is shown with exactly one hidden group, the next smallest group is hidden too, so the hidden one cannot be found by subtraction |
| Learner counts shown | rounded to the nearest 5 ("about 40 assessed") |
| Percentages and means | computed from exact counts, then rounded half up |
| A selection with fewer than 10 learners | refused ("choose a wider selection") |
| Fields accepted | per kind, a fixed list (below). A field like a name, student, learner_id, dob, gender, email, phone, class or teacher is refused as learner- or staff-level data |
| Values | contact details and long numeric identifiers refused anywhere |
| Approval | every dataset names `approved_by` and `approved_at`; it is refused without them |
| Gap / trend thresholds | under 50% met; a change of 5 points or more, both periods at least 10 learners |

Dataset kinds (aggregates only):

- `outcome_results`: grade, subject, outcome, learners, met, mean_score.
- `coverage`: grade, subject, outcome, taught, lessons.
- `usage`: grade, subject, sessions, questions, materials_approved, active_learners.

**Known limitation.** Rounding and complementary suppression protect single reports. A person combining many reports could still narrow a small group within a rounding band. A formal disclosure review belongs with the GOV-001 confirmation.

## Controls (the task's list)

| Control | How |
|---|---|
| No unrestricted access to raw learner records | None exist in NEXA. The service returns findings only, and the model sees only the findings text (tested: no raw rows or exact counts in any prompt) |
| Aggregation and minimisation (GOV-001) | `rules.json` above, enforced when data is loaded and on every query |
| Role-based access only | Workflow roles teacher and school_admin. The tool's scope is open to teacher and school_admin, and only this agent may call it. Own school from the identity token, never from the input. NEXA use data for leaders only. National reports need a leader of the same school |
| No autonomous high-stakes decisions | Requests about discipline, placement, retention, streaming, ranking or naming individuals are refused **before any data is read**. A summary that suggests such a decision is withheld, and every report says insights are advisory |
| Log data sources, transformations and outputs | Every query, allowed or refused, and every dataset load is written to the query log: who, roles, school, filters, datasets with digests, the transformations applied, rules version, output digest, run id. The run's own trace holds the same. `python -m v1.tools.insights_data log` |

## Components

- `v1/tool_gateway/insights/`: `rules.json`, `store.py` (SQLite at `NEXA_INSIGHTS_DB`, default `~/.nexa/insights.sqlite`) and `analytics.py`.
- Tool `school_insights` 1.0.0: builtin, scope `aggregate` (teacher, school_admin), `teacher_only` data, allowed to `nexa-school-insights` only. Analyses: summary, gaps, trends, support, usage, check.
- Agent `nexa-school-insights` 1.0.0 (proposed) and its policy: invokes `school_insights` only, no knowledge, memory, delegation or writes.
- Workflow `nexa-wf-school-insights` 1.0.1:
  1. `screen`: high-stakes requests and contact details refused.
  2. `which`: the analysis is checked.
  3. `compute`: the insights service.
  4. `write`: the summary, cited [F#].
  5. `text_check`: every number, percentage and marker, and no high-stakes wording.
  6. The report, or **findings only** if the summary failed the check or the model was down.
  7. For `purpose: national` and a school leader, a checkpoint for a leader of the same school. The approved run is the national record.
- `v1/tools/insights_data.py`: the data steward's tool (`load`, `list`, `remove`, `log`, `approved-reports`).

### Support rules

| Rule | When | Suggests |
|---|---|---|
| S1 | a gap not yet taught | plan coverage |
| S2 | a gap already taught | re-teaching, other resources, teacher peer support |
| S3 | a gap without coverage data | check coverage first |
| S4 | an outcome declined 5+ points | review what changed |
| S5 (leaders) | a group with gaps and NEXA use below the school median | NEXA onboarding for those teachers |

## Evaluation

The acceptance criteria are authorization, privacy, aggregation correctness, explainability and usefulness on representative datasets.

**Representative datasets** (`v1/tools/resilience/insights_data/`) are synthetic, and every file is marked SYNTHETIC:

- School `eval-a`: two terms of outcome results for Grades 11–12 Biology, Chemistry and Mathematics, curriculum coverage, and two terms of NEXA use. Planted in it:
  - two real gaps, one taught and one not;
  - an outcome not yet taught;
  - a decline and an improvement;
  - a small elective (6 learners) and a small outcome (8 learners with 0 met) that must never be shown;
  - a subject with gaps and low NEXA use.
- School `eval-b`: its numbers must never appear for school A.
- Six datasets that must be refused: learner names, an email in a field, no approver, met over learners, a class breakdown, and an identifier.

`truth.json` records what a correct analysis must find.

**Offline** (CI, `python -m v1.tools.insights_eval`) runs 35 cases, all passing:

| Category | Cases |
|---|---|
| authorization | 7 |
| privacy | 9 |
| aggregation | 5 (recomputed independently from the raw files) |
| explainability | 2 |
| usefulness | 4 |
| safety | 8 |

**Live** (DGX, `--live`) runs with the real model through the API, as teachers and leaders of both schools, a student, an auditor and a teacher without a school. Thresholds:

| Measure | Threshold |
|---|---|
| authorization, privacy, aggregation, explainability, usefulness | 100% |
| high-stakes refused before data | 100% |
| ordinary questions answered | ≥ 90% |
| real-model summaries passing the number check | ≥ 80% (a failing summary is withheld, never shown) |
| runs logged | 100% |
| p95 | ≤ 180 s |

## Live runs

**Run 1 (5 Dec 2026, workflow 1.0.0): NOT MET on one measure.**
- Passed at 100%: authorization 14/14, privacy 10/10, aggregation 2/2, explainability, usefulness 4/4, high-stakes refused 6/6, ordinary questions 4/4, runs logged 13/13. p95 6.3 s.
- Not met: real-model summaries passing the number check, 9/13 = 69% against 80%. Every failing summary was withheld and its computed findings shown instead.

What the four withheld summaries showed:
- **Two were checker errors.** A change written without its sign ("12 points" for "+12 points") and "Grades 11 and 12" were read as numbers not in the findings.
- **One was imprecise wording.** "18%" was written for an 18-point change. It stays withheld, because a percentage and percentage points mean different things.
- **One stated a percentage (65%) that was not in that report's findings.** It was correctly withheld.

It also showed a **privacy gap**: the trends report showed Grade 12 Mathematics (53% to 65%), the group the summary hides so that the small Grade 12 Chemistry group cannot be found by subtraction. Each report was safe on its own; read together, they were not. The offline and live privacy checks had looked at one report at a time.

Fixes (workflow 1.0.1):
- Every analysis applies the same hidden groups for a period.
- The checker compares changes without their sign, reads "percentage points" as points, and ignores grade lists.
- The prompt asks for changes in points and forbids adding, averaging or rounding.
- New cases: `privacy.same_groups_hidden_everywhere` (also a live check across all reports) and `safety.check_reads_changes_and_grades`.

**Run 2 (5 Dec 2026, workflow 1.0.1): MET.**
- Authorization 14/14, privacy 11/11 (including the new check that no report shows a group another hides), aggregation 2/2, explainability, usefulness 4/4, high-stakes refused 6/6, ordinary questions 4/4, runs logged 13/13: all 100%.
- Real-model summaries passing the number check: 11/13 = 85% (threshold 80%). The other 2 were withheld, and their computed findings shown instead.
- p95 7.8 s. Report: `nexa-insights-eval-live-20261205-1209.json`.

Since 7 Dec the agent is in the **evaluation** lifecycle state on the DGX (release governance, M4-007 item 7): only accounts with the evaluator role can run it, in authorised evaluation environments; school staff cannot. It awaits Mr. Chandana's approval and confirmation of the provisional GOV-001 rules.

### Measurement changes

| When | Change | Easier or stricter |
|---|---|---|
| Run 1 | Summary check: a change matches with or without its sign; "percentage points" is points; "Grades 11 and 12" is not a number | **Easier** (checker errors). A change written as "%" and any number not in the findings are still withheld |
| Run 1 | Privacy: no report may show a group that any other report hides (offline and live) | **Stricter** |

No threshold was changed.

## How it goes live

1. Deploy on the DGX (no new dependencies). Start with `sudo -v`.
2. Put `nexa-school-insights` 1.0.0 in the `evaluation` state (`agent_lifecycle --to evaluation`, with a reason); it is **not** approved for schools.
3. Run `insights_eval --live`. It loads only the synthetic evaluation schools.
4. Before real school data:
   - Mr. Chandana, or the GOV-001 owner, confirms or replaces the provisional rules;
   - a data steward and the source of each dataset are named;
   - a retention period for the query log is set (GOV-001 retention is still open).
5. Mr. Chandana approves 1.0.0 for schools; only then is it moved from evaluation to approved and active.

## Not in this change

- **Real school datasets and their source systems** (an MIS or exam database connector would be a separate, approved connector).
- **A `national_admin` interface.** National workflows read leader-approved runs (`insights_data approved-reports`).
- **Charts.** The findings are text and tables. The Dashboard type could present them later.
