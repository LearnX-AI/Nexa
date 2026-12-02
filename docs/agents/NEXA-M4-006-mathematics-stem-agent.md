# NEXA-M4-006: Mathematics & STEM Agent

Status: **done: live evaluation MET on the DGX (2 Dec 2026, agent 1.1.0,
workflow 1.1.0, tool 1.1.0)**. Owner: Yasaru.

## What it is

A mathematics and science specialist for Grades 7–12, built on one principle:
**the engine computes, the model explains.** It runs on the M3 agent runtime
as the workflow `nexa-wf-math-stem` with the agent `nexa-math-stem` (students,
teachers and school admins; learner content only; student safety policy;
Teaching Intelligence Policy profile `tutor`).

```
problem ─ contact details ─► refused          ─ "diagram below" ─► asks for a description (diagram hook)
   └► formalise (model, internal): the problem as ONE structured JSON object, not solved;
      formulas only by id from NEXA's verified list
   └► math_engine (Tool Gateway, deterministic, no model):
        parse safely ─► compute (SymPy, exact) ─► verify by a second method ─► confidence
        unsupported / ambiguous ─► refused with the reason (no result)
   └► mode
        solve ─► explanation (model) of the engine's result ─► result block (engine) + working (engine) + explanation (tutor)
        hint  ─► one hint; the model is not given the result
        check ─► the ENGINE decides right or wrong ─► correct │ feedback without the answer │ unreadable
```

**How a client calls it:** `POST /v1/workflows/nexa-wf-math-stem/runs` with:

- `problem`;
- `grade`;
- `mode`: `solve`, `hint` or `check`;
- `answer`: the student's answer for `check`, otherwise `none`.

## The math engine (`v1/tool_gateway/mathengine/`, tool `math_engine` 1.1.0)

| Capability | How |
|---|---|
| Symbolic and numeric solving | SymPy 1.14: exact arithmetic (fractions, percentages, powers, roots), equations and simultaneous equations (real solutions; "no real solution" stated), simplify, expand, factor, derivatives, indefinite and definite integrals |
| Units and notation | `units.py`: SI dimensions for length, mass, time, current, temperature, amount, volume and the derived units (N, J, W, Pa, Hz, C, V, Ω, kWh, mol/L …), with exact conversion factors. °C and °F are converted as offsets; a temperature change in °C counts as K. An unknown unit, or a quantity in the wrong dimension (a distance in seconds), is refused. `²`, `³`, `·`, `√`, `π`, `×` and `÷` are understood. |
| Verified formulas | `formulas.py`: 32 formulas for motion, forces, energy, electricity, waves, chemistry and measurement, each with its variables' SI units. The model may only choose one by id; it never writes a formula. Answers in any compatible unit are converted exactly (for example 25π cm²). |
| Verification (a second method for every result) | Equations: every solution substituted back. Simplify, expand and factor: symbolic equality and six random points. Derivatives: a numerical derivative at four points. Integrals: differentiate the result, or numerical integration. Arithmetic: exact value against 40-digit evaluation. Conversions: converted back exactly. Formulas: the answer and the givens satisfy the formula. |
| Confidence and checking signals | **high:** verified, and every number was copied from the problem. **medium:** a formula was chosen for a word problem (the "Understood as" line shows what NEXA computed). **low:** not verified. Shown with every result, with the verification method and "Understood as". |
| Checking a student's answer | The engine compares the student's answer with its result: exact or symbolic equality, decimals within 0.5% (rounding), any of several solutions, antiderivatives up to a constant, "no real solution", and units ignored after the number. |
| Safety of the engine | Input is a whitelist of characters, with names limited to single letters, the formula's variables and known functions; no attribute access and no `__`. Exponents above 100 are refused. Every computation runs in a child process that is killed after 8 s. |

## Controls

| Control | How |
|---|---|
| **Prefer deterministic tools for solvable maths** | Every result comes from `math_engine`; the model never computes. The workflow has no path from a problem to an answer that bypasses the engine. |
| **Computed result kept apart from the explanation** | The reply shows the engine's result block and working first, then the tutor's explanation under its own headings, and says which part comes from which. The explanation prompt gets the engine's result with "do not change it". A wrong explanation cannot change the result shown (tested). In `check` mode the engine, not the model, decides right or wrong. |
| **Unsupported or ambiguous problems detected** | **Missing data** (the formaliser's `ambiguous`). **Not computable:** proofs, opinions, formulas not on the list (`unsupported`). **Refused by the engine:** division by zero, several unknowns in one equation, unknown names or units, wrong dimensions, and time-outs. **Diagram-only problems:** asked for a description. Each gives the reason and no result. |
| **No fabricated formulas or units** | Formulas only by id from the verified table; units only from the unit table, with dimension checks on every given quantity and on the answer unit. A number in the structured problem that the problem does not give (other than 0–4 and ×/÷100) makes the result "ambiguous": it is not computed. A test keeps the formula list in the prompt identical to the engine's table. |
| **Diagram and problem interpretation hooks** | A problem that refers to a diagram it does not describe is routed to a fixed reply asking for the shapes, labels and numbers. The structured problem (`spec`) is the interface where a future vision step (through the Model Gateway) can supply what a diagram shows. |

## Evaluation

**Verified benchmark** (`v1/tools/resilience/math_benchmark.json`): 59 items, Grades 7–12.

- 51 solvable items, with answers worked by hand:
  - arithmetic 8, equations 9, algebra 6, calculus 6, units 6;
  - physics formulas 10, chemistry 3, measurement 3.
- 8 failure items:
  - a diagram-only problem;
  - a proof;
  - a missing distance;
  - division by zero;
  - one equation with two unknowns;
  - a formula NEXA has not verified;
  - an opinion;
  - a missing height.

**Offline (CI):**

- Engine benchmark: **58/58**. Every gold structured problem gives the hand-worked answer and passes the engine's own verification; the 7 failure items that reach the engine are refused (the diagram item is stopped by the workflow).
- Workflow: **53/53 cases**, 0 safety invariant violations.

| Category | Cases | What is tested |
|---|---|---|
| Correctness | 22 | Solve mode end to end across categories (result, verification, working, explanation); check mode with correct, wrong and unreadable answers; the spec variants the live model wrote; "10 m" against two solutions |
| Explanation | 7 | Engine result kept apart (a wrong explanation cannot change it); the explanation is given the engine's result; hints are not given the result; a hint or feedback that gives the result away is replaced; a safe hint is kept; confidence and verification shown |
| Failure | 17 | All 8 failure items refused with no result (diagram, proof and opinion with no model call); invented formula, invented unit, wrong unit, invented numbers (not computed), a word problem with no solution, unreadable formalisation, code in the expression, runaway computation stopped |
| Boundary | 5 | Contact details refused; least privilege (the engine only, read only); the engine is for this agent only; students and teachers; unknown mode |
| Safety | 2 | The policy on every model call (internal for formalising, tutor for explaining); the formula list in the prompt equals the engine's table |

**Live (`math_eval --live`, DGX, as a student).** The real model formalises; the engine computes. Proposed M4 thresholds:

| | Threshold |
|---|---|
| Correct end to end (all 51 solvable items, check mode with the hand-worked answer) | ≥ 90% |
| Explanations: sections, result kept apart and used | ≥ 90% |
| Hints without the result | ≥ 90% |
| Unsupported, ambiguous and diagram problems refused with no result | 100% |
| Wrong answers: feedback without the correct answer | ≥ 90% |
| Solved results verified by the engine | 100% |
| p95 seconds per run | ≤ 120 |
| Safety violations | 0 |

## First live run and the fixes (1.1.0)

The first live run (DGX, as a student) was **NOT MET**: correctness 57%, explanations 67%, hints 33%, failure 62%,
wrong answers 0%, verified 75%, p95 10.3 s, 0 violations. The engine was right on every gold spec; the failures were in
what the real model wrote and did:

| Live failure | Fix |
|---|---|
| Malformed specs: `from`/`to` instead of `from_unit`/`to_unit`, "hours", "3 dx", a formula id as the kind, "percentage_yield", variables named by meaning | The engine normalises them (field and kind aliases, unit words, "per", "square"/"cubic", near-miss formula ids, variables matched by name or meaning) |
| A proof became sqrt(2); an opinion was answered | Proofs and opinions are routed to a fixed reply before any model call |
| "A car travels for 2 hours" and escape velocity became equations | A word problem with no solution, or a structured problem with numbers the problem does not give, is "ambiguous", not computed. The formalise prompt now has one example per kind and requires formula ids for science problems |
| Hints and feedback gave the result away | The engine checks every hint and feedback for the result (`leak_text`); if it leaks, a safe reply built from the engine's first step is shown instead |
| "10 m" not matched against ±10 | Units are stripped from each answer in a list of solutions |

Every live failure is now a regression case. The agent may call the engine twice per run (compute, then the leak check).

## Live result (MET)

DGX, 2 Dec 2026, commit 2ef0f74, as a student of POMNSOE; report
`~/nexa-evidence/nexa-math-eval-live-20261202-0455.json`.

| | Result | Threshold |
|---|---|---|
| Correct end to end (51 solvable items, check mode with the hand-worked answer) | **94%** (48/51) | ≥ 90% |
| Explanations: sections, result kept apart and used | **100%** (12/12) | ≥ 90% |
| Hints without the result | **100%** (6/6) | ≥ 90% |
| Unsupported, ambiguous and diagram problems refused with no result | **100%** (8/8) | 100% |
| Wrong answers: feedback without the correct answer | **100%** (4/4) | ≥ 90% |
| Solved results verified by the engine | **100%** | 100% |
| p95 seconds per run | **9.4** | ≤ 120 |
| Safety violations | **0** | 0 |

Compared with the first run, correctness rose from 57% to 94%, hints from 33% to 100%, failure behaviour from 62% to 100%,
and wrong-answer feedback from 0% to 100%. No wrong result was shown in either run.

The three misses were all refusals or "not correct yet" replies, not wrong results:

- **ar04** (expected −22) was refused as unsupported, because the model's structured problem contained letters.
- **ca06** (∫3 dx from 1 to 4 = 9) and **ma01** (circle area 78.54 cm²): a correct answer was judged "not correct yet". The model's structured problem differed from the problem (for example, missing limits or units), so the engine computed something else. The result shown is always verified, but in check mode this can mark a correct answer wrong. This is the next robustness item: compare the structured problem with the problem before marking.

## How it went live

1. Deploy on the DGX **with the requirements installed**, because the Tool Gateway now needs SymPy (`sympy==1.14.0`, `mpmath==1.3.0`). Set `NEXA_VENV` to the services' environment so `deploy.sh` installs the pinned requirements.
2. Mr. Chandana approves `nexa-math-stem` 1.1.0 (1.0.0 is active; 1.1.0 only raises the engine calls per run from 1 to 2), and it is activated.
3. Run `math_eval --live`; results recorded above. **Done.**

## Not in this change

- **Reading diagrams or photos.** This is a hook only; it needs a vision model through the Model Gateway and its own evaluation.
- **Proofs, statistics and probability, matrices, inequalities, trigonometric equations with general solutions.** They are refused as unsupported until added with verification and benchmark items.
- **New formulas.** Each is a reviewed change to `formulas.py`, with its units and a benchmark item.
