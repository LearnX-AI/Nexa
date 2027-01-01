# NEXA-M6-001: National school-node registry and fleet coordination

Status: **implemented and live on core** (1 Jan 2027; [evidence](evidence/m6-001-registry-core-20270101.md)). Code: `v1/edge/registry.py`. Tests:
`v1/tests/test_registry_m6_001.py` (12 tests, one per acceptance point and lifecycle path). Data flow: C8 in
`NEXA-M5-006-data-flows.json`.

Builds on:
- NEXA-EDGE-001 and NEXA-ADR-0007: one logical NEXA Core, a managed fleet of NEXA Mini nodes;
- M5-008: health and version records from every node, through the outbox (flow E9);
- M5-009: one-time enrolment codes, node tokens and revocation at core (flow C7).

## 1. What the registry holds

One record per managed node, at core, in `NEXA_EDGE_PACKAGE_DIR/registry.sqlite` (mode 600).

| Area | Fields | Source |
|---|---|---|
| Identity | `node_id` (`nxn-` + 12 hex, never reused), `school_id`, `hostname`, `school_name`, `region` | typed by the operator at registration |
| Profile | `role` (`mini`, `core`), `hardware`, `runtime` (`edge-v1`, `core-v1`) | operator |
| Rollout | `cohort` (`pilot`, `canary`, `stable`, `hold`), the cohort's target release, approved `capabilities` | operator |
| Lifecycle | `state`: `planned` → `active` → `suspended` → `decommissioned` | enrolment and operator actions |
| Trust | `enrolled_at`, `token_expires_at`, `revoked_at` → `pending`, `trusted`, `expiring`, `expired`, `revoked`, `decommissioned` | enrolment (M5-009) and revocations at core |
| Versions and health | code release, chat hash, package, models, disk, backlog, health state, last seen | **read from the node's own health records (E9)**, never typed in |

Versions and health are not stored in the registry. They are joined in when it is read, so the registry cannot
say a node runs something it does not.

**Hardware profiles.** `jetson-orin-nx-16gb` is the NSOE pilot NEXA Mini: Jetson Orin NX 16GB (T818) and a 1TB SSD.
`dgx-spark` is for NEXA Core, or for a school that moves to higher-capacity hardware. `x86-gpu` and `other` cover
anything else. Moving a school to other hardware is a change to the `hardware` field. The NEXA Mini application
contract (`runtime edge-v1`) stays the same, as NEXA-ADR-0007 requires.

**Capabilities.** A NEXA Mini is approved by default for the M5 edge contract:
- `chat`, `curriculum_rag` and `local_inference`;
- `offline_identity` and `store_and_forward`;
- `lms_proxy`, `remote_admin` and `remote_update`.

`image_generation` is off until it is approved for a cohort, because it needs GPU memory and content review.

## 2. Acceptance

| Criterion | How it is met | Test |
|---|---|---|
| **A1** Every managed node is uniquely identifiable | A node id that is never reused. Only one live record may hold a given (school, host name). A replacement machine is a new record, and the old record is decommissioned. | `test_each_node_has_a_unique_id_that_is_never_reused` |
| **A2** Health and version state without unnecessary learner data | `status()` joins the registry with E9 health rows. It returns only the keys in `STATUS_KEYS`: states, versions and counts. Free text refuses e-mail addresses and phone numbers. The registry has no learner columns. | `test_status_never_exposes_learner_data`, `test_registry_refuses_personal_data_in_free_text` |
| **A3** Stale, unknown and untrusted nodes are clearly flagged | Each row has a `status` and `flags` (below). The worst rows are listed first, and the summary counts the nodes that need attention. | `test_status_joins_registry_with_health_and_flags_what_needs_attention`, `test_a_decommissioned_node_that_still_reports_is_flagged` |
| **A4** Onboarding and offboarding are auditable | Every change is an event with the operator's login, the time, the reason and the before and after values. Events are hash-chained, so `verify()` finds any edit or deletion. | `test_lifecycle_is_an_unbroken_audit_chain` |

### Status of a node, worst first

| Status | Meaning |
|---|---|
| `untrusted` | A revoked, expired or decommissioned node that still reports. Also any node whose trust is revoked or expired. |
| `unregistered` | Health records arrive from a node that is not in the registry. |
| `offline` | No report for more than a day. |
| `stale` | No report for more than 45 minutes (three missed reports). |
| `never_seen` | The node is enrolled (active) but has never reported. |
| `attention` | A service is down, disk is low, the backlog is large, an audit failed, or updates or a reboot are pending (M5-008). |
| `drift` | The node runs a code release other than its cohort's target. |
| `ok` | None of the above. |
| `planned`, `suspended` | Not in service. |

Flags add detail, for example `token_expiring` when a token expires within 14 days.

## 3. Lifecycle, and how it ties into enrolment

```
registry add ──► planned ──enroll-code + enroll──► active ──suspend──► suspended ──reactivate──► planned
                                                     │                                              │
                                                     └──────────────decommission◄───────────────────┘
```

- **Onboarding.** `enroll-code` refuses a node that is not registered, or that is suspended or decommissioned.
  It prints the exact `registry add` command to run first. Redeeming a code checks the registry again, marks the
  node `active`, and records the token's expiry. Both steps are audit events.
- **Revocation.** `node-revoke` stops every token of the node at core (M5-009) and records `revoked`.
- **Suspension** (for example a stolen node). The node's tokens stop. It stays registered and can be reactivated
  later with a new enrolment code.
- **Decommissioning** (the node is retired or replaced). The node's tokens stop, its id is never reused, and its
  host name is free for a new record. Its history stays.
- **Adoption.** `registry adopt` registers, as active, a node that was enrolled before the registry existed. The
  enrolment time is taken from the enrolment log.

## 4. Operator commands, at core

```bash
E() { (set -a; . <(sudo cat /etc/nexa/knowledge.env); set +a; cd ~/Nexa/Nexa && /home/admin/Nexa/venv-v1/bin/python -m v1.edge.cli "$@"); }
E registry                                                  # every node: status, trust, versions, flags
E registry --json                                           # the same, with a summary, for dashboards
E registry add --school sogeri --node tegra-ubuntu --school-name "Sogeri National High School" --region Central
E enroll-code --school sogeri --node tegra-ubuntu           # onboarding continues as in M5-009
E registry set sogeri/tegra-ubuntu --cohort canary --reason "first to receive release 2"
E registry target pilot 447b837                             # the release the pilot cohort should run
E registry suspend sogeri/tegra-ubuntu --reason "node stolen from the library"
E registry decommission sogeri/tegra-ubuntu --reason "replaced after water damage"
E registry events [sogeri/tegra-ubuntu | --school sogeri]   # the audit log
E registry verify                                           # the audit chain is unbroken
```

API, for admins only (a school admin sees only their own school):
- `GET /v1/edge/registry`: the summary and every node's row;
- `GET /v1/edge/registry/events?node_id=…|school=…`: the audit log and the chain check.

## 5. The NSOE 7-school pilot

| Role | School | Host | Hardware | Cohort | Registry action |
|---|---|---|---|---|---|
| Core | (central) | spark-e531 | dgx-spark | pilot | `add --role core` |
| Mini | hutjena | tegra-ubuntu | jetson-orin-nx-16gb | pilot | `adopt`: it was enrolled on 28 Dec 2026, before the registry existed |
| Mini | sogeri | (being rebuilt) | jetson-orin-nx-16gb | pilot | `add`, then enrol when the rebuild is done |
| Mini | pomnsoe | (old layout; migrated after the demo) | jetson-orin-nx-16gb | pilot | `add`, then enrol after the migration |
| Mini | four further NSOE schools | — | jetson-orin-nx-16gb | pilot | `add` each one when its node is built |

## 6. Threats addressed

- **An unknown machine claims to be a school node.** It cannot get a token without an enrolment code, and a code
  is issued only for a registered node. A node that reports without being registered is flagged `unregistered`.
- **A stolen or retired node keeps working.** Suspension and decommissioning stop its tokens at core. If it still
  reports, it is flagged `untrusted`.
- **The record of who onboarded or removed a node is altered.** The events are hash-chained, and `verify()` shows
  where the chain breaks.
- **The registry becomes a store of personal data.** It has no learner fields, its free text refuses e-mail
  addresses and phone numbers, and its status view returns only the keys in `STATUS_KEYS`.

## 7. Open items

- Re-enrol Hutjena with a per-node token (after the 4 Jan demo), so that its trust reads `trusted` and the
  `legacy_token` flag clears.
- Show trust as not-applicable for the `core` role, which is not enrolled like a school node.
- Per-node certificates in place of bearer tokens (mTLS). The `trust` field already carries the state, and adding
  certificates would change only where it comes from.
- Two-person approval for decommissioning. For now, one operator's action is enough.
- A national dashboard page over `GET /v1/edge/registry`.
