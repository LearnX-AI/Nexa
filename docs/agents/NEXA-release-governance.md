# NEXA release governance: approved versions only

Requirement (Mr. Chandana, 5 Dec 2026): *"Unapproved versions must only be executable within authorized evaluation environments and must not be activated for general users."* He also asked that `nexa-content-media` 1.1.0 be suspended from operational use.

## What was wrong

To run live evaluations, unapproved versions were moved to `active`, with the approval field used as a note ("live evaluation only; not approved for schools"). `active` is open to every user the agent serves, so the note did not restrict anything. This applied to `nexa-content-media` 1.1.0 and `nexa-school-insights` 1.0.0.

## The control

A lifecycle state, **`evaluation`**:

| | `active` | `evaluation` |
|---|---|---|
| Needs | the approver's **signed approval** of that exact version (since 12 Dec 2026, below) | a reason: who authorised the evaluation and why |
| Who can put a version there | `agents.approve` (admin, platform_admin, national_admin), **with** the signed approval | `agents.admin` (ai_engineer, admin, platform_admin) |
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

## Signed approvals (12 Dec 2026)

Requirement (Mr. Chandana, 12 Dec 2026): *an enforced, version-specific approval mechanism with authenticated approver identities and four-eyes authorization; no developer or automated process may record management approval without explicit authorization.* Why it was needed: [NEXA-approval-records-investigation.md](NEXA-approval-records-investigation.md).

A role cannot prove who approved, because anyone holding the identity secret can mint a token with any role. An approval is therefore signed by the approver, with a key that exists only on the approver's own computer.

**The approval.** It is a JSON statement (`nexa.approval/1.0`) of:
- agent;
- version;
- the version's content fingerprint;
- decision (`approve` or `reject`);
- scope (`production`);
- the approver's key id;
- a note;
- the time.

It is signed with Ed25519 (RFC 8032).

**The registry accepts it only if:**
- the signature verifies against a key in `v1/agent_runtime/approvers.json`;
- the key is not revoked and its role is `release approver`;
- it names this agent, this version and this exact content (a changed manifest is a different version and needs its own approval);
- it was signed in the last 30 days and not in the future;
- four eyes holds: the approver is not the version's owner, and the identity that submits it is not the approver's own.

Anything else is refused (403 or 422), and nothing changes. A **reject** is recorded and blocks approval.

**What is refused outright:**
- a typed `approved_by` or `approved_on` (422);
- a move to `approved` or `active`, or back to `active` from `suspended`, without a verified signed approval (403);
- a manifest that declares itself `approved`, `active` or `deprecated`: it is registered as `review`, and its claim is kept in the history.

**The record.** The signed statement and signature are stored in the version's history (`version.approval`). The registry re-verifies them whenever it shows the version. `approved_by` and `approved_on` are filled from the signature and are never typed.

**Keys.** `approvers.json` holds public keys only. A key is added or revoked by a reviewed pull request, which the approver confirms before it is merged. A revoked key's approvals stop counting at once. The private key never leaves the approver's computer.

**The steps:**

1. *Engineering* asks for a decision:
   ```
   python -m v1.tools.agent_lifecycle <agent> <version> --request-approval --evidence "..." --actor user:<name>
   ```
   This writes `request-<agent>-<version>.json`, which engineering sends to the approver with the evidence.
2. *The approver* runs `python nexa_approver.py sign request-<agent>-<version>.json` on their own computer. The tool is a single file that uses Python's standard library only and makes no network connections. It shows exactly what is being decided; the approver types APPROVE or REJECT and sends back `approval-<agent>-<version>.json`.
3. *Engineering* submits it:
   ```
   python -m v1.tools.agent_lifecycle <agent> <version> --to active --approval approval-<agent>-<version>.json --reason "..." --actor user:<name>
   ```
   The decision is verified and recorded first, then the version moves.

**Before 12 Dec 2026.** Typed approval records stay in the history unchanged, and the registry shows them as *not an approval*. `python -m v1.tools.approval_reconcile` notes each one and moves any that are still runnable to evaluation.

`nexa-tutor` 1.0.0 and `nexa-precise` 1.0.0, which were active before M4, are a pinned baseline (by content fingerprint) pending the M3 reconciliation.

Tests: `v1/tests/test_approvals.py`.
