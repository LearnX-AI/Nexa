# NEXA-M5-003: Local Knowledge Cache & Offline RAG

Status: **Submitted for review.** Tested on the reference edge profile (Hutjena, 16 Dec 2026): offline retrieval with provenance on all 50 results, identical rankings on repeat and after restart, and every reconnect event refused or recorded with the content unchanged ([evidence](evidence/m5-003-knowledge-hutjena-20261216.md)).
Builds on:
- NEXA-M2-009, the school edge knowledge cache. It is implemented and in service at Pomnsoe and Hutjena; this milestone completes it.
- NEXA-M5-001, the school edge node.
- NEXA-M5-002, offline inference and its fallback hierarchy.

## 1. What a disconnected school has

Each school node holds **one signed knowledge package for that school**. Questions are answered from it with no connection to the core:
- retrieval is local (vector and keyword, fused);
- answers are written locally;
- every passage carries its provenance.

The core is the only place content is ingested, approved or changed. A node is **read-only**: anything that would change content is refused with 409 and must arrive in a package.

## 2. What is replicated

| Content | In a school's package | Rule |
|---|---|---|
| National approved curriculum (syllabuses, teacher and student guides, approved LMS lessons) | Yes | `scope: national`, approval status approved |
| That school's own approved material (its LMS courses) | Yes | `scope: school`, the same `school_id` |
| Another school's material | **Never** | Excluded at build time: Hutjena v1 excluded 8,705 chunks |
| Teacher-only material | Yes, served to teacher roles only | `access_classification: teacher_only` |
| Restricted material (answer keys, assessments marked restricted) | **Never** | Not packaged |
| Content outside its effective dates | Served only within `effective_from`–`effective_to` | Retrieval filter, every query |
| Learner data | **Never** | The package must declare itself free of learner data, or it is refused |

## 3. Versioning

- **Package version:** a whole number per school, set by the core, increasing with each release. Answers report the package version they used (`x_nexa.package_version`).
- **Full and delta packages:** a delta carries new, changed and withdrawn sources, and applies only to the version it was built from. A school several releases behind gets a full package.
- **Index identity:** each package names the core index it came from and the embedding model fingerprint. The node checks the model with probe vectors (M2-009, M5-002).
- **Versions kept:** current and previous. Rollback is one command; older versions are pruned.

## 4. Provenance

Every retrieved passage and every citation carries:
- source ID and version ID;
- content checksum;
- title;
- authority tier and scope;
- page or section;
- for LMS content: the LMS course and item.

The installer verifies every source against the core's content hashes before the package is served. Answers cite passages by marker ([S1]); a citation without a matching passage is removed.

## 5. Storage limits

| Item | Size (Hutjena, 14–16 Dec 2026) | Rule |
|---|---|---|
| One package (1,801 chunks, 71 sources) | 6.1 MB download, 12.8 MB installed | Two versions kept |
| Answer and embedding models | about 6 GB | Managed under M5-002 |
| Reserve | — | **An install is refused before unpacking unless the disk has room for the package, a third version during install, and a 1 GB reserve** (`NEXA_EDGE_MIN_FREE_MB`). The installed package is kept, and the refusal is recorded |

A Tier S node with 128 GB storage holds packages over a hundred times larger than today's.

## 6. Refresh policy

1. **With a link:** the node asks the core for its latest package every 30 minutes (`NEXA_EDGE_SYNC_INTERVAL_S`) and installs it if it is newer and passes every check.
2. **With no link:** an operator installs a package file brought on USB or copied from a PC, with the same command and the same checks.
3. **Checks on every install:**
   - signature from the core;
   - the right school;
   - newer than the installed version;
   - the delta's base matches;
   - every file hash;
   - the embedding model;
   - no learner data;
   - disk space.

   Any failure leaves the served version unchanged.

## 7. Stale content

A package does not expire: approved content stays approved until the core withdraws it. But a school that has not been updated for a long time must not look current.

- **Answers say how old the copy is.** After `NEXA_EDGE_STALE_DAYS` (45 days), every answer with curriculum citations says when the school's copy was last updated and suggests checking with the teacher. Answers also carry `x_nexa.package_built`, `package_age_days` and `package_stale`, and the node status shows the same.
- **Effective dates still apply.** Content past its `effective_to` date is never returned, however old the package is.
- **Withdrawals happen only with a newer package.** A withdrawal reaches the node only in a newer signed package. Until then the node serves what it has, with the age shown.

## 8. Reconnecting without corruption or silent replacement

| Event | Behaviour |
|---|---|
| The node reconnects and the core has the same release | Nothing is installed ("up to date", or "not newer" for a file) |
| A newer package arrives | Installed beside the current one, verified, then switched in one atomic step. It is recorded in the sync log as `installed`, with old and new version, and reported to the core |
| A package fails any check (altered, wrong school, older, wrong base, different model, no disk space) | **Refused, recorded in the sync log as `refused` with the reason and the version still served**; nothing changes |
| Power fails during an install | The previous version is still served (the switch is the last step) |
| A local change is attempted on the node | Refused: the node is read-only |
| A new release turns out to be wrong | `rollback` returns to the previous version, and is recorded |

## 9. Local retrieval and reranking

- **Hybrid retrieval:** vector (the node's own embeddings, re-embedded if its model build differs) plus keyword (full-text), fused by reciprocal rank. Ties are broken by chunk ID, so the same question on the same package gives the same ranking.
- **Reranking:** the feature reranker runs locally, with no model call. It is on only where the embedding model's defaults ask for it (off for `nomic-embed`).
- **Without the embedding model:** keyword search only, and the answer is the passages (M5-002 fallback).
- **The answer cache** is keyed by package version, so a new package never serves an answer written from the old one.

## 10. Tests on the reference edge profile

`v1/edge/deploy/knowledge_check.sh` runs on the node as root, with the internet cut as in M5-002. It uses `v1/tools/edge_knowledge_snapshot.py`.

| Test | Pass |
|---|---|
| 1. Offline retrieval with provenance: 10 curriculum queries | Results for every query; every passage has source, version and title |
| 2. Deterministic: the same queries again, and after restarting the knowledge service | Identical ranked IDs, same index and package |
| 3. Reconnect: the same release offered again; an altered copy; a pull with the core unreachable | Each refused or "offline", **recorded in the sync log**, and the results identical to before |
| 4. Stale-content state | The node reports the package age and whether it is stale |

Unit tests: `test_edge.py` (M2-009) and `test_edge_m5_003.py` (storage limit, recorded refusals, stale answers, determinism).

## 11. Acceptance (NEXA-M5-003)

| Criterion | Status |
|---|---|
| Replicated content sets defined | Section 2 |
| Cache and index versioning | Section 3 |
| Source provenance | Section 4 |
| Storage limits | Section 5 (new: disk check before install) |
| Refresh policy | Section 6 |
| Stale-content behaviour | Section 7 (new: age shown in answers and status) |
| Local retrieval and reranking | Section 9 |
| A disconnected school retrieves approved knowledge with provenance, deterministically | **Done:** 50/50 results with provenance; 10/10 identical on repeat and after restart |
| Reconnecting does not corrupt or silently replace authoritative content | **Done:** same release, altered copy and unreachable core all refused or offline, all recorded, results 10/10 identical (new: every refusal recorded; integrity checked before version) |
