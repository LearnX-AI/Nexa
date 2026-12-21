# NEXA-M5-006 evidence: data boundaries checked on the live servers (21 Dec 2026)

The matrix is in `docs/architecture/NEXA-M5-006-learner-data-boundaries.md` (26 flows), generated from
`docs/architecture/NEXA-M5-006-data-flows.json`. CI checks that every outbox stream, inbox kind, edge
endpoint and outside call in the chat is registered (`v1/tests/test_data_flows_m5_006.py`).

## 1. Hutjena school node: `data_boundary_check.sh` at `2c31a95`

```
PASS X1  chat has no OpenAI key
PASS X4  images off (NEXA_IMAGES=off)
PASS E6  answers route=local (core_first needs approval)
PASS L1  signed school identity (NEXA_IDENTITY_MODE=assertion)
-- retention (counts only)
{
  "messages": 97,
  "sessions": 33,
  "users": 6,
  "oldest": "2026-12-14 03:32:30",
  "sessions_past_retention": 0,
  "chat_retention_days": 365,
  "uploads": 6,
  "uploads_past_retention": 0,
  "upload_retention_days": 30,
  "users_with_memory": 9
}
RESULT data boundary PASS
```

- The school's transcripts, uploads and remembered terms stay on the node. No outbox stream or inbox kind
  carries them.
- Nothing is past retention, so no deletion is due. Automatic purging (`v0_retention.py purge --apply`,
  run daily) is switched on only once the reviewer approves the retention periods.
- The 9 users with remembered terms include 3 with no chats. These are test sign-ins from before the
  signed identity of 18 Dec.

## 2. Core (DGX), checked 18 Dec

- `OPENAI_API_KEY` is set in `/etc/nexa/nexa.env`. Only whether the key is set was checked; its value was never shown.
- Flow K4: the core chat's general, document and web-page answers go to gpt-4o.
- On 18 Dec, NEXA operations decided to keep it on. The programme owner confirms or withdraws that in the review.

## 3. School LMS backups (flow E8), checked 18 and 21 Dec at Pomnsoe

- `/usr/local/sbin/pomnsoe-backup.sh` runs nightly. It streams these to Dropbox through rclone (remote
  `edunexdropbox`, folder `PowerX-Group/05-Backup/PomNSOE`), keeping 14 days:
  - the full Moodle database;
  - moodledata;
  - the Moodle code, including `config.php`.
- `rclone listremotes --long` shows `edunexdropbox: dropbox`. The backups are **not encrypted**: there is no
  `crypt` remote.
- The flow is outside NEXA and run by EduNeX operations. It is recorded as **needs a decision**: approve
  the transfer, add client-side encryption (rclone crypt, with the password kept off the server), restrict
  folder access, and test a restore. Sogeri (`sogeri-backup.sh`) is expected to be the same; to confirm.

## 4. Defects found while checking, all fixed

| PR | Defect | Fix |
|---|---|---|
| #218 | `install.sh` ended silently after `== network`. Under `pipefail`, `ip route \| awk '{…; exit}'` died of SIGPIPE, so no code was installed. | The routes are read once and awk reads to the end. A test runs the network step under pipefail, and it fails on the old installer. |
| #219 | The retention report could not load the MySQL driver from the edge venv. | It runs with the chat's own interpreter, with `-I`. Nothing is installed into the chat's environment. |
| #220 | "Latest news" questions showed *Searching…*, but no search ran. The local model answered "I don't have real-time access… 2021". | Online web questions are searched (dated news for news questions) before general knowledge, and the model is given today's date. Only the query text is sent (flow X2). |
| #221 | Web keywords matched inside words. *research* and *renewable* went to web search, and were refused offline. | Whole words only, with a test. Curriculum answers still come first. |

## 5. Open for the review (document section 9)

1. Retention periods: 365 days for conversations and 30 days for uploads.
2. Whether students keep web search (X2).
3. The LMS backups to Dropbox (E8): approval, encryption and access.
4. Confirm OpenAI at the core (K4).
5. Name the safeguarding lead.
