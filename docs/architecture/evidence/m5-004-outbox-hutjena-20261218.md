# NEXA-M5-004 evidence: store-and-forward on the reference edge profile (Hutjena), 18 Dec 2026

**Node:** Hutjena (Jetson Orin NX 16 GB), M5-004 code from `main` (d186d45), package v2.
**Core:** DGX, the same commit, deployed through the retrieval evaluation gate (passed, recorded `a0f40922438af9ae`).
**Link:** Hutjena has no direct route to the core. It reaches the core's knowledge service through a restricted SSH tunnel: Hutjena → jump host → DGX `127.0.0.1:8103`. The tunnel's key may only forward; it has no shell on either host. It runs as `nexa-core-tunnel.service` on the node. A school whose only link to the core comes and goes is exactly the case M5-004 is for.
**Tool:** `v1/edge/deploy/outbox_check.sh`, 5 cycles × 20 records per step, run 05:51–05:53 UTC.

| Cycle | Core link cut | Offline send | Cut in the middle of a throttled send | After reconnect |
|---|---|---|---|---|
| 1 | refused (REJECT) | link down, 20 records kept | 10 acknowledged, 5 unacknowledged | 30 sent, 30 acknowledged |
| 2 | silently dropped (DROP) | link down after timeout | 10 acknowledged, 5 unacknowledged | 30 sent, 30 acknowledged |
| 3 | refused | link down | **5 resent records answered `duplicate`** (their acknowledgement had been lost) | nothing left |
| 4 | dropped | link down after timeout | 10 acknowledged, 5 unacknowledged | 30 sent, 30 acknowledged |
| 5 | refused | link down | 10 acknowledged, 5 unacknowledged | 30 sent, 30 acknowledged |

**Node, at the end** (epoch `e1551e99`):
- 200 probe records created in this run, **200 acknowledged**, 0 pending, 0 rejected;
- streams: `probe` 200 acknowledged, `sync` 2 (package events), `reports` 1.

**Core, `inbox.verify("e1551e99…")`:**

| Stream | Committed | Rows | Distinct ids | Rejected | Exactly once, in order |
|---|---|---|---|---|---|
| probe | 200 | 200 | 200 | 0 | **true** |
| sync | 2 | 2 | 2 | 0 | **true** |
| reports | 1 | 1 | 1 | 0 | **true** |

**Result:** across five disconnect/reconnect cycles, including cuts in the middle of a send and a lost acknowledgement, nothing was lost (every sequence 1…N is present) and nothing was duplicated (rows = distinct ids = committed). Order was kept, and the node and the core agree record for record. The acceptance criterion is met.

**Fixed after the run:** the check's final summary step ran its helper from `/tmp` without the app on the Python path, so the summary was produced by hand (same helper, `PYTHONPATH` set). The script now sets it. The sync results above are unaffected.
