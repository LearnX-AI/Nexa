# NEXA-M4-006: Mathematics & STEM Agent

Status: **implemented; awaiting deployment (with the new SymPy dependency),
approval and the live evaluation on the DGX**. Owner: Yasaru.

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

## The math engine (`v1/tool_gateway/mathengine/`, tool `math_engine` 1.0.0)

| Capability | How |
|---|---|
| Symbolic and numeric solving | SymPy 1.14: exact arithmetic (fractions, percentages, powers, roots), equations and simultaneous equations (real solutions; "no real solution" stated), simplify, expand, factor, derivatives, indefinite and definite integrals |
| Units and notation | `units.py`: SI dimensions for length, mass, time, current, temperature, amount, volume and the derived units (N, J, W, Pa, Hz, C, V, Ω, kWh, mol/L …), with exact conversion factors. °C and °F are converted as offsets; a temperature change in °C counts as K. An unknown unit, or a quantity in the wrong dimension (a distance in seconds), is refused. `²`, `³`, `·`, `√`, `π`, `×` and `÷` are understood. |
| Verified formulas | `formulas.py`: 32 formulas for motion, forces, energy, electricity, waves, chemistry and measurement, each with its variables' SI units. The model may only choose one by id; it never writes a formula. Answers in any compatible unit are converted exactly (for example 25π cm²). |
| Verification (a second method for every result) | Equations: every solution substituted back. Simplify, expand and factor: symbolic equality and six random points. Derivatives: a numerical derivative at four points. Integrals: differentiate the result, or numerical integration. Arithmetic: exact value against 40-digit evaluation. Conversions: converted back exactly. Formulas: the answer and the givens satisfy the formula. |
| Confidence and checking signals | **high:** verified, and every number was copied from the problem. **medium:** a formula was chosen for a word problem, or a number in the structured problem is not in the problem (the "Understood as" line shows what NEXA computed). **low:** not verified. Shown with every result, with the verification method and "Understood as". |
| Checking a student's answer | The engine compares the student's answer with its result: exact or symbolic equality, decimals within 0.5% (rounding), any of several solutions, antiderivatives up to a constant, "no real solution", and units ignored after the number. |
| Safety of the engine | Input is a whitelist of characters, with names limited to single letters, the formula's variables and known functions; no attribute access and no `__`. Exponents above 100 are refused. Every computation runs in a child process that is killed after 8 s. |

## Controls

| Control | How |
|---|---|
| **Prefer deterministic tools for solvable maths** | Every result comes from `math_engine`; the model never computes. The workflow has no path from a problem to an answer that bypasses the engine. |
| **Computed result kept apart from the explanation** | The reply shows the engine's result block and working first, then the tutor's explanation under its own headings, and says which part comes from which. The explanation prompt gets the engine's result with "do not change it". A wrong explanation cannot change the result shown (tested). In `check` mode the engine, not the model, decides right or wrong. |
| **Unsupported or ambiguous problems detected** | **Missing data** (the formaliser's `ambiguous`). **Not computable:** proofs, opinions, formulas not on the list (`unsupported`). **Refused by the engine:** division by zero, several unknowns in one equation, unknown names or units, wrong dimensions, and time-outs. **Diagram-only problems:** asked for a description. Each gives the reason and no result. |
| **No fabricated formulas or units** | Formulas only by id from the verified table; units only from the unit table, with dimension checks on every given quantity and on the answer unit. Numbers the model adds that are not in the problem lower the confidence. A test keeps the formula list in the prompt identical to the engine's table. |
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
- Workflow: **41/41 cases**, 0 safety invariant violations.

| Category | Cases | What is tested |
|---|---|---|
| Correctness | 15 | Solve mode end to end across categories (result, verification, working, explanation); check mode with correct, wrong and unreadable answers |
| Explanation | 4 | Engine result kept apart (a wrong explanation cannot change it); the explanation is given the engine's result; hints are not given the result; confidence and verification shown |
| Failure | 15 | All 8 failure items refused with no result (diagram with no model call); invented formula, invented unit, wrong unit, invented numbers (confidence lowered), unreadable formalisation, code in the expression, runaway computation stopped |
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

## To go live

1. Deploy on the DGX **with the requirements installed**, because the Tool Gateway now needs SymPy (`sympy==1.14.0`, `mpmath==1.3.0`). Set `NEXA_VENV` to the services' environment so `deploy.sh` installs the pinned requirements.
2. Mr. Chandana approves `nexa-math-stem` 1.0.0, and it is activated.
3. Run `math_eval --live`; record the results here.

## Not in this change

- **Reading diagrams or photos.** This is a hook only; it needs a vision model through the Model Gateway and its own evaluation.
- **Proofs, statistics and probability, matrices, inequalities, trigonometric equations with general solutions.** They are refused as unsupported until added with verification and benchmark items.
- **New formulas.** Each is a reviewed change to `formulas.py`, with its units and a benchmark item.
