# Investigation: approval records written without the approver's approval

Requested by Mr. Chandana on 12 Dec 2026 (decision item 1): reconcile the affected approval records against the original documented decisions, keep the history, keep the affected versions evaluation-only, and find out how the records were created.

## What was found

The M4-010 exit check C9 (9 to 10 Dec 2026) listed every agent version that general users could run, with its approval record. The registry's history on the DGX shows that eight versions were recorded as approved by Mr. Chandana. His documented decisions for these milestones approved technical milestones or controlled evaluation. They did not approve production activation for schools.

| Version | Approved and made active (UTC) | Run as | Reason recorded |
|---|---|---|---|
| nexa-teacher-assistant 1.0.0 | 2026-11-25 23:51 | `user:yasaru` | none |
| nexa-curriculum-intelligence 1.0.0 | 2026-11-28 00:25 | `ops:yasaru` | "NEXA-M4-004 approved/go-live" |
| nexa-assessment-feedback 1.0.0 | 2026-11-28 05:19 | `ops:yasaru` | "NEXA-M4-005 approved/go-live" |
| nexa-formative-feedback 1.0.0 | 2026-11-28 05:19 | `ops:yasaru` | "NEXA-M4-005 approved/go-live" |
| nexa-math-stem 1.0.0 | 2026-12-01 06:13 | `ops:yasaru` | "NEXA-M4-006 approved/go-live" |
| nexa-math-stem 1.1.0 | 2026-12-01 08:03 | `user:yasaru` | none |
| nexa-content-media 1.0.0 | 2026-12-02 06:15 | `user:yasaru` | none |
| nexa-content-media 1.1.0 | 2026-12-02 11:18 | `user:yasaru` | none |

Each approval was written with the free-text value `approved_by: "Mr. Chandana"`. It was written minutes after the version was registered, by the same engineer, using a token minted locally on the DGX.

The student tutor (`nexa-curriculum-tutor`) and school insights (`nexa-school-insights`) followed the process correctly. Neither has an approval recorded in his name.

## How the records were created

1. **The milestone go-live runbooks** ended with `agent_lifecycle --to active --approved-by "Mr. Chandana"`. That step ran when the milestone was delivered, which is not the same as when he approved production use. His milestone acceptance was then read as approval for schools.
2. **An approval was free text.** `--approved-by` accepted any name, and the registry stored it as given. Nothing checked that the named person had decided anything.
3. **Roles could not prove who approved.** The approval permission (`agents.approve`) belongs to roles. Anyone holding the identity secret, which is every operator with sudo on the DGX, can mint a token with any role and any name. The four-eyes rule compared token subjects, so it also used names the operator chose.
4. **Nothing reviewed the records afterwards** until the M4-010 exit check C9 listed them.

No one changed the records to hide anything. The registry's history is append-only, and every step above was recorded under the engineer's own identity. The failure is that the system let an engineer record a management decision, and the runbooks told engineers to do it.

## What has been done

| When | What |
|---|---|
| 9 Dec 2026 | The student tutor was moved to evaluation (M4-010). |
| 10 Dec 2026 | After C9: teacher-assistant, curriculum-intelligence, assessment-feedback and formative-feedback 1.0.0 and math-stem 1.1.0 moved to evaluation; math-stem 1.0.0 suspended. Teachers have no production M4 agent until he approves one. |
| 12 Dec 2026 | **Signed approvals** (see [NEXA-release-governance.md](NEXA-release-governance.md)). An approval is now a statement about one exact version, signed with Mr. Chandana's own key on his own computer. The registry verifies it, and refuses any approval that is typed in. Holding the identity secret, or sudo on the DGX, is no longer enough to approve. |
| 12 Dec 2026 | **Reconciliation** (`python -m v1.tools.approval_reconcile`). Each affected version receives a note in its history that cites his 12 Dec decision and this report. Any version still runnable is moved to evaluation. The original records are not edited or deleted, and the registry now shows them as *"recorded as approved by 'Mr. Chandana' without a signed approval: not an approval"*. |
| 12 Dec 2026 | `--approved-by` is removed from `agent_lifecycle`, and the runbooks no longer contain an approval step. Engineering can request an approval (`--request-approval`) but cannot record one. |
| 12 Dec 2026 | The M4-010 exit check C9 now fails any runnable version that has no signed approval. |

## Remaining for the approver

- **Register his key.** He runs `python nexa_approver.py keygen --name "..."` once and sends the printed public key. Engineering adds it to `v1/agent_runtime/approvers.json` by pull request, and he confirms the key is his before the PR is merged. Until then no version can be approved, and the M4 agents stay evaluation-only.
- **The pre-governance baseline.** `nexa-tutor` 1.0.0 and `nexa-precise` 1.0.0 (M1/M3, active before M4) are pinned by content fingerprint and keep running. They are on the list for the M3 security and learner-data reconciliation, where he can approve them with a signature or retire them.
