# NEXA-M5-004: Offline Queue, Store-and-Forward & Reconnection Sync

Status: **Submitted for review.** Implemented, tested in CI (a chaos test of repeated disconnects) and on the reference edge profile (Hutjena, 18 Dec 2026): 5 disconnect/reconnect cycles, including cuts in the middle of a send; the core holds exactly the 203 records the school created, each once, in order ([evidence](evidence/m5-004-outbox-hutjena-20261218.md)).
Builds on:
- NEXA-M2-009 and NEXA-M5-003, the school knowledge package and its pull-based install;
- NEXA-M5-001, the school edge node;
- NEXA-M2-007, the Moodle plugin's own outbox for LMS events.

## 1. What travels, and in which direction

| Direction | What | Mechanism | Before M5-004 |
|---|---|---|---|
| Core → school (inbound) | Knowledge packages (full or delta) | Pull, verified install, atomic switch (M5-003) | Download restarted from zero after any interruption |
| School → core (outbound) | Package events: installed, refused, offline, download interrupted or resumed | **Outbox**, stream `sync` | Kept only in the school's local log |
| School → core (outbound) | Usage reports (counts only) | **Outbox**, stream `reports` | Sent once, lost if the core was unreachable |
| School → core (outbound) | Probe records for the reconnection check | **Outbox**, stream `probe` | none |
| School LMS → core | LMS content events | The Moodle plugin's outbox (M2-007, plugin 2.0), passed through by the node | Unchanged: the node holds no learner credentials. The schools still run plugin 1.2, which sends no LMS events; their courses reach the core through the EduNeX course sync instead |

The outbox is generic: a new outbound stream is one producer that calls `enqueue(stream, kind, payload)`, plus one accepted kind in the core's inbox. Learner data is not an outbound stream. The inbox rejects unknown kinds and strips unknown fields from reports.

## 2. Outbound queue (school server)

`v1/edge/outbox.py`, one SQLite database per node, at `/var/lib/nexa-edge/outbox.sqlite`.

- **Durable.** WAL with `synchronous=FULL`. A record is on disk before `enqueue` returns, and survives restarts and power cuts.
- **Idempotent.** Every record has a unique id. A producer that retries after a crash passes the same `record_id`, and no second record is created. Package events use a hash of the event as their id.
- **Ordered.** Each stream has its own sequence number, 1, 2, 3…. Records are sent in sequence order. A record waiting for its retry time **holds back the rest of its stream only**; other streams keep flowing.
- **Bounded.** Records are limited to 64 KB, and a batch to 50 records or 256 KB.
- **Epoch.** A new database gets a random epoch, sent with every batch. A node rebuilt from scratch starts new streams, instead of colliding with its old sequence numbers.

States: `pending` (waiting, or retrying), `acked` (committed by the core), `dead` (rejected by the core, with the reason), and `requeued` (a dead record sent again as a new record).

## 3. Delivery, acknowledgements and retries

One batch is one `POST /v1/edge/inbox` with `{epoch, items}`. The core answers per record:

| Core's answer | Meaning | School server |
|---|---|---|
| `committed` | Stored now | `acked` |
| `duplicate` | Already stored (an earlier acknowledgement was lost) | `acked`; nothing is applied twice |
| `out_of_order` | An earlier record of the stream is missing | Stays `pending`, due now; the missing one goes first |
| `rejected` | Invalid kind or content, or a sequence number reused under another id | `dead`, with the reason; the stream continues |
| no answer for the record | The batch was cut part-way | Retried |

- **Transport failures** (no route, timeout, reset, any non-200) are never fatal. Every record in the batch is retried with exponential backoff and jitter (5 s doubling to a 15-minute cap, then randomised), for as long as it takes.
- **Crash safety.** There is no "in flight" state. A crash between sending and recording the acknowledgement just sends the records again, and the core answers `duplicate`.
- **Dead letters.** A rejected record never blocks its stream, because the core commits the rejection as that sequence number. An operator can requeue it once the cause is fixed: `outbox requeue`, or `POST /v1/edge/outbox/retry`.

## 4. Inbound side (core)

`v1/edge/inbox.py`, one SQLite database beside the packages the core serves (`NEXA_EDGE_PACKAGE_DIR/inbox.sqlite`).
- **Exactly-once commitment** per (node, epoch, stream). A record is committed only when it is the next sequence number. The record and the stream's new position are written in **one transaction**, so the core never acknowledges what it did not store.
- **Duplicate suppression** by record id. A resent record gets its original outcome.
- **Conflict detection.** A sequence number already committed under another id is rejected. That can only happen if an outbox was copied or tampered with.
- **Validation and minimisation.** Reports keep counts only. Sync events keep package fields only. A rejected record keeps its reason, never its content.
- **Only school servers can post** (`edge_node` role), and each is identified by its school and subject.

## 5. Ordering

- **Within a stream:** strict. The core commits only the next sequence number, and the school server never sends past a waiting record.
- **Across streams:** independent. A backlog of reports never delays package events.
- **Inbound packages:** versions only move forward, and a delta applies only to its base version (M5-003).

## 6. Bandwidth throttling

One token bucket, `NEXA_EDGE_SYNC_MAX_KBPS` (0 = unlimited), is shared by outbox batches and package downloads. After a long outage, the backlog then goes out at the configured rate instead of saturating the school's link. The burst is about one second of traffic.

## 7. Resumable transfers

Package downloads go to `downloads/<school>-v<N>-from-<M>.tar.gz.part`:
- **An interrupted download is kept,** and the next pull continues it with `Range: bytes=<have>-`.
- **`If-Range` carries the core's ETag.** If the file changed on the core, the whole new file is sent, and old and new bytes are never spliced together.
- **Nothing partial is ever installed.** A completed file goes through every check in M5-003 (signature, school, order, hashes, model). A file that fails a check is deleted, so the next pull starts clean.
- Interruptions and resumptions are logged, and reach the core through the `sync` stream.

Outbound records are small (64 KB at most), so a cut batch is simply resent. Only the inbound packages, up to tens of megabytes, need byte-level resume.

## 8. Reconnection behaviour

The service runs a cycle every `NEXA_EDGE_OUTBOX_INTERVAL_S` (60 s):
1. **If the link was down,** it probes it with an empty batch. When the core answers, every waiting record becomes due at once (`reconnected`), so the backlog does not wait out each record's backoff.
2. **It drains in order,** throttled, until nothing is due, or until a batch fails, which means the link is down again: it stops and lets the backoff decide.

Packages are still pulled every `NEXA_EDGE_SYNC_INTERVAL_S` (30 min). A usage report is enqueued after each pull, and acknowledged records older than `NEXA_EDGE_OUTBOX_KEEP_DAYS` (30) are pruned daily. Pending and dead records are never pruned.

## 9. Auditable status

| Where | What it shows |
|---|---|
| `GET /v1/edge/outbox` (school admin), `python -m v1.edge.cli outbox status` | Per stream: pending, acked, dead and requeued counts; records retrying, with attempts, next attempt and last error; rejected records, with reason and time; age of the oldest pending record; last acknowledgement |
| `GET /v1/edge/status` | A summary of the above, next to the package state |
| `outbox-audit.jsonl` (school) | Every batch outcome, failure, reconnection and requeue |
| `GET /v1/edge/inbox/status` (core admin), `outbox inbox` | Per school, node and stream: committed position, record counts by kind and status, recent rejections |
| `outbox inbox --epoch E` (core) | For one school server: per stream, whether the committed records are exactly 1…N, each once (`exactly_once_in_order`) |

## 10. Acceptance tests

| Test | How | Result |
|---|---|---|
| Survives repeated disconnect and reconnect, no duplicates, nothing lost | `test_repeated_disconnects_lose_nothing_and_duplicate_nothing`: 400 steps, 3 seeds. The link to the core goes down and up every 25 steps. While up, each call can drop the request, drop the acknowledgement after the core committed, or cut the batch part-way. The node restarts at random, keeps producing records offline, and 3% of records are invalid. | **Passes**: every stream committed exactly 1…N, each once, in order; payloads identical; invalid records rejected, with no stream blocked; nothing pending at the end |
| Auditable status for pending and failed items | `test_a_waiting_record_holds_back_the_rest_of_its_stream_only`, `test_inbox_commits_once_in_order_and_explains_everything_else` | **Passes** |
| Resumable transfers | `test_an_interrupted_download_resumes_where_it_stopped`, `test_a_changed_file_is_fetched_whole_not_spliced` | **Passes** |
| Throttling | `test_bandwidth_is_throttled` | **Passes** |
| End to end over HTTP | `test_school_outbox_to_core_inbox_over_http` | **Passes** |
| On the reference edge profile | `v1/edge/deploy/outbox_check.sh`: cycles where the core link is refused or silently dropped, records made offline and online, a cut in the middle of a throttled send; then the core's `exactly_once_in_order` check | **Passes on Hutjena:** 200/200 probe records acknowledged; core committed 1…200 once each, in order; 5 resent records recognised as duplicates; sync and report streams exact as well |

## 11. Configuration

| Setting | Default | Meaning |
|---|---|---|
| `NEXA_EDGE_OUTBOX` | on | `off` keeps the old fire-and-forget reports |
| `NEXA_EDGE_OUTBOX_INTERVAL_S` | 60 | Outbox cycle |
| `NEXA_EDGE_OUTBOX_BATCH` / `_BATCH_KB` / `_ITEM_MAX_KB` | 50 / 256 / 64 | Batch and record limits |
| `NEXA_EDGE_RETRY_BASE_S` / `_MAX_S` | 5 / 900 | Backoff |
| `NEXA_EDGE_SYNC_MAX_KBPS` | 0 | Bandwidth limit for sends and downloads |
| `NEXA_EDGE_OUTBOX_KEEP_DAYS` | 30 | Retention of acknowledged records |
| Core: `NEXA_EDGE_PACKAGE_DIR` | | Where the inbox lives; without it the core refuses inbox posts with 503 |
