# NEXA release governance: approved versions only

Requirement (Mr. Chandana, 5 Dec 2026): *"Unapproved versions must only be executable within authorized evaluation environments and must not be activated for general users."* He also asked that `nexa-content-media` 1.1.0 be suspended from operational use.

## What was wrong

To run live evaluations, unapproved versions were moved to `active`, with the approval field used as a note ("live evaluation only; not approved for schools"). `active` is open to every user the agent serves, so the note did not restrict anything. This applied to `nexa-content-media` 1.1.0 and `nexa-school-insights` 1.0.0.

## The control

A lifecycle state, **`evaluation`**:

| | `active` | `evaluation` |
|---|---|---|
| Needs | an approver's name (`approved_by`) | a reason: who authorised the evaluation and why |
| Who can put a version there | `agents.approve` (admin, platform_admin, national_admin) | `agents.admin` (ai_engineer, admin, platform_admin) |
| Who runs it | every user the agent serves | only identities holding the role **`evaluator`**, which NEXA's evaluation tools add to their own tokens. No real user holds it, and it grants no other permission |
| General users | run it | are refused (409, "in evaluation: not approved for general use"), or keep running the newest **approved** active version |
| Leaves by | suspension or deprecation | approval (`evaluation → approved → active`), or back to review, draft or suspended. **Never directly to active** |

Transitions:
- `review → evaluation`, `approved → evaluation` and `suspended → evaluation` are allowed.
- An active version must be **suspended first** (`active → suspended → evaluation`), so taking it out of service is recorded. `agent_lifecycle --to evaluation` does both steps.
- Every change is in the registry's audit trail, with the actor and the reason.

Where it is enforced:
- the Agent Runtime, before an agent runs;
- the tool path, before a tool is invoked for an agent;
- the version an evaluation identity runs: the newest version in evaluation, even when an older approved version is in service.

The evaluator role still needs a role the agent serves. A student evaluation identity is still refused a teacher agent.

"Authorised evaluation environment" means:
- an evaluator token can be minted only with the identity secret, which only the NEXA operators on the DGX hold;
- the live evaluation tools (`*_eval.py --live`, the diagram accuracy pack) are the only code that mints one;
- each evaluation run is recorded under `eval:` identities.

## Operational steps (5 Dec 2026)

1. List every version of `nexa-content-media`. If an older version is still active, the registry would fall back to it when 1.1.0 is suspended, so any older active version is suspended too. 1.0.0 drew the incorrect Mendel diagram.
2. Suspend `nexa-content-media` 1.1.0: "activated for evaluation before approval; suspended at Mr. Chandana's request".
3. Move it, and `nexa-school-insights` 1.0.0, to `evaluation`, so the requested re-evaluations can run without either being available to general users.
4. Teachers then have no Content & Media agent until a version is approved.

Tests: `v1/tests/test_release_governance.py`.
