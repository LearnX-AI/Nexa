# NEXA-M5-010: Field validation and M5 exit review

Status: **technically ready; not complete.** Every exit-gate capability is built, tested in CI and shown at the
reference school, Hutjena. The gate also requires it "under the 7-school pilot profile", and so far one school of
seven has been shown. The remaining work is field rollout and review decisions, not new design.

Checker: `python -m v1.tools.m5_exit_check` (add `--live` on core to read the node registry). Tests:
`v1/tests/test_m5_exit_check.py`.

## 1. Exit gate against evidence

| # | Exit-gate requirement | Built and tested in | Field evidence | Result |
|---|---|---|---|---|
| X1 | Continued essential operation while disconnected | M5-001 edge node, M5-002 local model, M5-003 local curriculum cache, M5-005 offline identity | Hutjena: classroom load test, offline answers with provenance on 50 of 50, Moodle-signed offline sign-in | **Condition**: M5-001 to M5-003 and M5-005 are awaiting review; one site |
| X2 | Deterministic recovery and sync after reconnection | M5-004 store-and-forward (exactly once, in order), M5-009 recover and rebuild | Hutjena: 5 cut-and-reconnect cycles, 203 of 203 records each once; restore `RESULT known-good` | **Condition**: M5-004 awaiting review; live rebuild drill (M5-009 O2) still to do |
| X3 | Controlled data movement | M5-006 data-flow registry (33 flows, including C8) and the boundary check | Hutjena, core and the Pomnsoe backups checked against the registry | **Condition**: M5-006 awaiting review |
| X4 | Secure fleet management | M5-007 hardening, M5-008 signed administration, M5-009 enrolment, M6-001 node registry | Hutjena: hardening and audit, fleet view, signed commands | **Condition**: the registry is not yet live on core |
| X5 | Remote update and rollback | M5-008 signed code releases; M5-003 signed curriculum packages | Hutjena: a refused update, a signed update and a signed rollback | **Condition**: shown at one site; M5-003, which covers packages, is awaiting review |
| X6 | Auditable security and operations | M5-007 security audit, M5-008 command results ledger, M6-001 hash-chained registry log | Hutjena audit runs and command results at core | **Pass** at one site |
| X7 | Under the 7-school pilot profile | 1 Core (DGX Spark) + 7 NEXA Mini (Jetson Orin NX 16GB + 1TB) | Hutjena only | **Condition**: 1 of 7 |

## 2. Conditions to clear for M5 completion

| # | Condition | Owner | How it is shown |
|---|---|---|---|
| K1 | Review decisions on M5-001 to M5-006 (designs submitted Nov–Dec 2026) | Architecture reviewer | Each status line moves to accepted |
| K2 | M6-001 registry live on core: core registered, Hutjena adopted, the other schools added | NEXA operations | `edge.cli registry`, `registry verify`, then `m5_exit_check --live` |
| K3 | Sogeri rebuilt to Hutjena's level, then field-validated (section 3) | NEXA operations | `evidence/m5-010-field-sogeri-<date>.md` |
| K4 | Pomnsoe migrated from the old layout, then field-validated | NEXA operations | `evidence/m5-010-field-pomnsoe-<date>.md` |
| K5 | The four further NSOE nodes built, enrolled and field-validated | NEXA operations | One evidence file per school |
| K6 | Live rebuild drill with a measured recovery time (M5-009 O2) | NEXA operations | Evidence file with the recovery time |
| K7 | UPS at sites with routine power loss (Sogeri: three unclean boots in 8 days) | Programme owner | Installed; no unclean boots over 14 days |

M5 is **complete** when K1 to K7 are cleared and `m5_exit_check --live` shows X7 at 7 of 7.

## 3. Field validation at each school

Run on the node after it is installed or rebuilt (`v1/edge/deploy`), in this order. Record the outputs in that
school's evidence file.

1. **Identity.** Register the node at core (`registry add`), issue an enrolment code, and enrol the node. The
   registry must show it `active` and `trusted`.
2. **Hardening.** Run `security_audit.sh`. No check may fail.
3. **Offline operation.** Run `offline_check.sh` with the core tunnel stopped. Curriculum answers must come from
   the local model with sources, and sign-in must still work.
4. **Knowledge.** Run `knowledge_check.sh` with the installed package. Retrieval must work offline with sources,
   give the same results on repeat, and refuse an altered package on reconnection.
5. **Reconnection.** Run `outbox_check.sh` through at least 3 cut-and-reconnect cycles. Every record must reach
   core exactly once.
6. **Data boundaries.** Run `data_boundary_check.sh`. Every check must pass: no OpenAI key, images off, local
   answers and signed sign-in.
7. **Update and rollback.** Issue a signed `update_code` and then a rollback from core. Both must appear in
   `admin results`.
8. **Recovery.** Run `validate_restore.sh`. It must print `RESULT known-good`.
9. **Fleet.** At core, `registry` must show the school `ok`, on its cohort's target release, with no flags.

## 4. Recommendation

Accept M5 as **technically ready** and continue the pilot rollout under conditions K1 to K7. Do not declare M5
complete until the pilot profile is shown. M6-001 can proceed now, because the registry is the tool for tracking
K2 to K5.
