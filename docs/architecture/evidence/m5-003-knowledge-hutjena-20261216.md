# NEXA-M5-003 evidence: local knowledge cache on the reference edge profile (Hutjena), 16 Dec 2026

**Node:** Jetson Orin NX 16 GB Super, the hutjena package v1 (71 sources, 1,801 chunks, built 14 Dec, re-embedded locally).
**Tool:** `v1/edge/deploy/knowledge_check.sh` with `v1/tools/edge_knowledge_snapshot.py`, run at 07:44–07:45 UTC.
**Conditions:**
- internet cut (school network open), restored at the end;
- disk: 647 GB free of 937 GB, packages 16 MB, models 11 GB.

| Test | Result |
|---|---|
| 1. Offline retrieval with provenance: 10 curriculum queries, top 5 each | 50 results; **provenance missing on 0** (source, version, title on every passage) |
| 2. The same queries again | **Identical ranked results 10/10**, same index and package |
| 2. After restarting the knowledge service | **Identical 10/10** |
| 3. The installed release offered again (a reconnect to the same release) | Refused ("version 1 is not newer"), **recorded** in the sync log, results identical 10/10 |
| 3. An altered copy of the package | Refused, **recorded**, results identical 10/10 |
| 3. A pull with the core unreachable | "core NEXA not reachable; serving the installed package", **recorded** as offline, results identical 10/10 |
| 4. Stale-content state | Package v1 built 2026-12-14, 2 days old, not stale |

**Sync log after the run** (the node's record of every package event):
- 14 Dec, 00:40: `installed` v1;
- 16 Dec, 07:44:44: `refused`, the same release;
- 16 Dec, 07:44:49: `refused`, the altered copy;
- 16 Dec, 07:44:53: `offline`.

**Finding, fixed:** the altered copy was refused with the reason "not newer", because the version was checked before the file hashes. An altered package of the same version was therefore reported as a version problem rather than as tampering. The installer now checks every file hash before the version, so an altered package is always reported as altered (`test_every_refused_package_is_recorded_and_changes_nothing`). In either order nothing was installed and the served content was unchanged.
