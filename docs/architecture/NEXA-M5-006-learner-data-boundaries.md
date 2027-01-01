# NEXA-M5-006: Learner data minimisation, retention and sync boundaries

Status: **submitted for review** (18 Dec 2026). The matrix below is generated from the registry
`docs/architecture/NEXA-M5-006-data-flows.json`. Reviewer: the NEXA programme owner with the
EduNeX data owner. Anything marked *proposed* takes effect when approved. Until then, the stricter of
today's behaviour and the proposal applies.

## 1. What this decides

For every kind of data NEXA touches, this document says where it may live and what may cross between a
school and the core. The kinds are learner, teacher, usage, transcript, assessment, analytics and
operational data. Each piece of data gets one of these treatments:

| Treatment | Meaning |
|---|---|
| **local-only** | Stays on the school's servers. Never synchronised. |
| **sync** | May synchronise, in the listed form only. |
| **aggregate** | Leaves the school only as counts, never record by record. |
| **pseudonymise** | Leaves only with the person replaced by a pseudonymous id (`moodle:<id>` or `user#<keyed hash>`). Never with an email, a name or content. |
| **minimise** | Leaves only as the smallest content the user's own request needs (a search query), with no identity attached. |
| **prohibited** | Must not leave the school, or must not be held by NEXA at all. |
| **prohibited-by-default** | Off unless the owner approves it for a school. The approval is recorded in the registry. |

## 2. Legal and policy position (checked 18 Dec 2026)

- **No general data protection law yet.** Papua New Guinea has no general personal data protection law
  and no regulator. The Data Governance and Data Protection Bill 2026 is in public consultation (fifth
  draft). It has sections on lawful bases, consent, sensitive data and *children's personal data*.
  This design follows that direction now, so NEXA will not need to be reworked when the Act passes.
- **There is no cross-border transfer rule today.** Sending learners' questions abroad (for example to
  OpenAI) is therefore a **policy decision for the owner**, not something the law settles. The default
  here is that nothing leaves PNG from a school.
- **Policy we align with:**
  - the National Data Governance and Data Protection Policy 2024 (DICT);
  - the Digital Government Act 2022, which governs public-body ICT and data sharing;
  - NEXA-GOV-001 (Governance, Safety, Data and Trust Framework): data class D2 for a learner's run,
    rule B4 (national analytics see aggregates only), and section 4 (the learner-data model, and 12 months
    proposed for logs and traces).
- **Child protection.** Learners include children. Welfare and distress cases follow the school's child
  protection procedure and the safeguarding lead named in GOV-001. NEXA's role ends at directing the learner to a person (M4-001).
- In the matrix, "basis" therefore means the purpose the service is provided for, plus the policy that
  permits the flow. It is **not** a statutory lawful basis. When the Act passes, the owner maps each flow
  to its lawful basis (section 9).

## 3. Defaults at a school

1. **Transcripts, uploads, remembered terms and identities stay at the school.** No outbox stream, inbox
   kind or endpoint can carry them. The inbox drops any other field, and a test proves it
   (`test_no_transcript_leaves_the_school`).
2. **Usage is counts only** (report kind: the listed count fields).
3. **Identity events are pseudonymous.** They carry the subject and roles, never an email or chat content.
4. **NEXA holds no marks** (M4-005). Assessment results stay in the school's LMS.
5. **Welfare escalations never leave the school through NEXA** and never appear in reports or analytics.
6. **These are off by default at a school:** OpenAI (no key), image generation (`NEXA_IMAGES=off`), and
   forwarding questions to the core (`NEXA_EDGE_ANSWER_ROUTE=local`). Each needs the owner's approval to
   turn on.
7. **Web search sends the query only**, never the user's identity, and is refused while offline. Whether
   students keep it is an open decision (section 9).
8. **Course content from core is synced without user data** (`users=0`). Restores keep the school's
   enrolments, roles, groups and course images.

What this means for each data category:

| Category | Stays local | May sync centrally | Must be aggregated | Must be pseudonymised | Must not leave the school |
|---|---|---|---|---|---|
| Learner (uploads, remembered terms, welfare) | all | — | — | — | uploads, memory, escalations |
| Teacher (identity, published content) | sign-ins, roles | published course content (E7), revocations (E4) | — | offline role decisions (E3) | chats, as for learners |
| Usage | detailed use in chat logs | — | answers, routes, cache hits (E2) | — | per-user usage |
| Transcript | questions, answers, ratings, images, shares (L1) | — | — | — | yes. Exceptions only by approval: E6, X1, X4; X2 is query-only |
| Assessment | in the LMS, not NEXA | — | — | — | marks and results (L5) |
| Analytics | — | — | school insights (K2) | traces at core (K1) | learner-level rows |
| Operational | logs | package, sync and probe events (E1, E5) | — | — | — |

## 4. The data-flow matrix

Every flow, in both directions, with its purpose, sensitivity, retention, basis, owner and permitted sync
behaviour.

<!-- BEGIN data-flow matrix (generated) -->

#### Edge → central (school node to core)

| ID | Flow | Data | Purpose | Sensitivity | Treatment | Retention (school / core) | Lawful / policy basis | Owner | Permitted sync behaviour | Status |
|---|---|---|---|---|---|---|---|---|---|---|
| E1 | Package events | package installed/refused/offline/download events; version, sources and chunk counts, reasons | Core knows which curriculum each school serves and whether updates fail | internal | **sync** | sync log kept; outbox copy 30 days after acknowledgement / 365 days (proposed) | Operation of the service under the EduNeX/NDoE engagement; no personal data | NEXA operations | Outbox stream 'sync', kind 'sync_event'; exactly once, in order (M5-004); unknown fields dropped by the inbox | enforced |
| E2 | Usage reports | package version; answers by route and status (counts); cache hits (count); reporting period | Capacity planning and service health across schools | internal | **aggregate** | counters in memory; outbox copy 30 days after acknowledgement / 3 years (proposed) | Operation of the service; counts only, no personal data | NEXA operations | Outbox stream 'reports', kind 'report'; the inbox keeps only the listed count fields | enforced |
| E3 | Identity decisions taken offline | pseudonymous subject (moodle:<id>); roles granted provisionally or withheld; event and time | Oversight: no privilege expands silently while a school is offline (M5-005) | personal-minor | **pseudonymise** | identity audit 365 days (proposed) / 365 days (proposed) | Security and access control of the service (ADR-0005) | School principal (local); NEXA security (central) | Outbox stream 'identity', kind 'identity_event'; subject only, never email, name or chat content | enforced |
| E4 | Revocations made at the school | subject or email of the revoked account; not_before, until; reason | A revoked account stays revoked if the node is rebuilt, and core sees revocations | personal | **sync** | while in force, then 2 years (proposed) / while in force, then 2 years (proposed) | Security of the service; the email is needed only when the revocation is by email | School principal | Outbox stream 'identity', kind 'revocation'; given back to the school's nodes on reconnection | enforced |
| E5 | Reconnection probes | synthetic record number and run label | Testing store-and-forward (outbox_check.sh) | internal | **sync** | 30 days after acknowledgement / 90 days (proposed) | Service testing; no personal data | NEXA operations | Outbox stream 'probe', kind 'probe'; the inbox accepts only n, run, at | enforced |
| E6 | Questions forwarded to core for an answer (core_first) | question text; asker's role (student/teacher); school id; filters and course context | A better answer from core's larger model when the school chooses core_first | personal-minor | **prohibited-by-default** | answer cache, per package version, 24 hours / not stored by the knowledge service beyond request handling; service logs per M3-008 | Off by default (NEXA_EDGE_ANSWER_ROUTE=local). Enabling it for a school needs the owner's approval, recorded here, because a learner's question can contain personal details | School principal with the EduNeX data owner | Never carries the learner's identity: question, role and school only (M2-009) | configured |
| E7 | School LMS content events | course content teachers publish (pages, files, lessons) with its course and school | A school's own approved lessons reach core for approval and come back in its package | personal | **sync** | as in the school's LMS / while the content is active; withdrawn content deleted from indexes (M2-007) | Teachers' published course material, under the school's LMS terms; no learner records (users=0) | School principal (content); NEXA curriculum steward (approval) | Moodle plugin 2.x outbox to core (M2-007), passed through the node; not active at the schools yet (plugin 1.2) | configured |
| E8 | School LMS server backups to Dropbox | full Moodle database: learner accounts, enrolments, grades, quiz attempts, forum posts, messages, logs, plugin settings (incl. the M5-005 assertion key); moodledata: all submitted and uploaded files; Moodle code incl. config.php (database credentials) | Disaster recovery of the school's LMS | sensitive | **sync** | none kept locally (streamed) / 14 days in Dropbox (KEEP_DROPBOX_DAYS), then deleted by the script | Disaster recovery of the school LMS, run by EduNeX operations. Sends the school's complete learner records to a commercial cloud provider outside PNG; needs the owner's approval like K4, and encryption whatever the decision | EduNeX operations (not NEXA) | Nightly at 18:00 by /usr/local/sbin/pomnsoe-backup.sh (Sogeri: sogeri-backup.sh), streamed by rclone to Dropbox remote 'edunexdropbox', folder PowerX-Group/05-Backup/<School>. Checked 21 Dec 2026 at Pomnsoe: the remote is type 'dropbox', NOT encrypted (no rclone crypt). Required before approval: client-side encryption (rclone crypt) so Dropbox holds only ciphertext; access to the Dropbox folder limited to named EduNeX operators; restore tested | needs-decision |
| E9 | Node health and version reports | service states, link state, disk free, memory, load, temperature; model names, digests and sizes; curriculum package version, sources and chunks; sync and outbox backlog counts; code release, chat version hash, OS release; OS security updates pending, reboot needed, security audit counts | Operators see each node's health and version state, and act on problems (NEXA-M5-008) | internal | **sync** | outbox copy 30 days after acknowledgement / latest per node kept for the fleet view; history 90 days (proposed) | Operation and security of the service; no personal data: no chats, questions, uploads, users or identities | NEXA operations | Outbox stream 'health', kind 'node_health', every 15 minutes; the inbox keeps only the listed keys and refuses any record containing an email address | enforced |
| E10 | Results of operator commands | command id, action, status (ok/failed/refused) and reason; signer and issuer; short output: check names, counts, service states, release ids | Every remote administrative action is auditable at core (NEXA-M5-008) | internal | **sync** | node log /var/log/nexa-edge-admin.jsonl (root-only), 365 days (proposed); outbox copy 30 days after acknowledgement / 365 days (proposed) | Operation and security of the service; no personal data | NEXA operations | Outbox stream 'admin', kind 'admin_result'; the inbox keeps only the listed keys | enforced |
| E11 | Node profile (configuration backup) | platform and versions (L4T, code release, package, chat code hash); network address, gateway, DNS; firewall and SSH settings, maintenance windows; non-secret settings of edge.env and v0.env; model names and digests, Ollama settings; tunnel endpoints and trusted host-key fingerprints; enabled services | Rebuild a replacement node to the same configuration without relying on local knowledge (NEXA-M5-009) | internal | **sync** | latest only (/var/lib/nexa-edge/admin/profile.json), refreshed every 6 h / every changed version, 365 days (proposed); the latest is used for a rebuild | Operation and recovery of the service; no personal data and no secrets | NEXA operations | Outbox stream 'profile', kind 'node_profile', only when its digest changes. Secrets are dropped on the node by name and by value (profile.SECRET_NAME / SECRET_VALUE) and core refuses a profile that still carries one | enforced |
| X4 | Image generation on the central image server | the image prompt | Illustrations | personal-minor | **prohibited-by-default** | generated images as L1 / transient on the image server | Off at school nodes (NEXA_IMAGES=off, M5-002); on the core only | NEXA operations | No prompt leaves a school while NEXA_IMAGES=off | configured |

#### Central → edge (core to school)

| ID | Flow | Data | Purpose | Sensitivity | Treatment | Retention (school / core) | Lawful / policy basis | Owner | Permitted sync behaviour | Status |
|---|---|---|---|---|---|---|---|---|---|---|
| C1 | Knowledge packages | approved curriculum: national and the school's own; metadata and vectors | Offline curriculum answers | public | **sync** | current and previous version / all versions while supported | Approved curriculum content; declares itself free of learner data or is refused (M5-003) | NEXA curriculum steward | Signed, verified, never another school's content (M5-003) | enforced |
| C2 | Revocations from core | subject or email, not_before, until, reason | Core can suspend an account at every node of a school | personal | **sync** | as L4 / while in force, then 2 years | Security of the service | NEXA security | Pulled on reconnection; only that school's; merged, never removed | enforced |
| C3 | EduNeX course content sync | course backups without user data (users=0): sections, files, activities | Schools teach the EduNeX courses | public | **sync** | replaced nightly / staging copies deleted after upload; S3 per EduNeX operations | EduNeX course content | EduNeX operations | No learner data: backups are made with users=0, restores keep the school's enrolments, roles and groups | enforced |
| C4 | Code and model releases | NEXA code from GitHub (read-only deploy key); model weights from the Ollama registry | Updating the school node | public | **sync** | current and backup copies / git history | Operation of the service | NEXA operations | Pulled by the node; nothing about users is sent | enforced |
| C5 | Signed operator commands | action from the allowlist, its arguments, school, node, validity time, issuer, operator signature | Controlled remote administration of school nodes (NEXA-M5-008) | internal | **sync** | deleted once run; id kept in the agent's ledger (last 1000) / until expiry; results as E10 | Operation and security of the service; no personal data | NEXA operations | Pulled by the node every 2 minutes; run by the root agent only if the signature verifies against the node's approved operator keys, the command is for this school and node, valid now, not seen before, on the allowlist, and (if disruptive) inside the maintenance window | enforced |
| C6 | Signed code releases | the NEXA v1 code at a commit, as a tar, with a signed manifest (commit, sha256, size) | Auditable, reversible code updates (NEXA-M5-008) | public | **sync** | current and previous code kept; bundles kept until replaced / while supported | Operation of the service | NEXA operations | Downloaded only for a signed update_code command; installed only if the manifest signature and the bundle sha256 verify; rolled back automatically if the install or health check fails | enforced |
| C7 | Node enrolment credentials | the node's core token (subject edge:<school>:<node>, role edge_node, 180 days); the school's sync key | Give a rebuilt or replacement node its credentials without copying secrets by hand (NEXA-M5-009) | internal | **sync** | in /etc/nexa-edge/edge.env (root and nexa-edge only) until replaced / core keeps only the sha256 of each one-time code, and the enrolment log (who, when, which node), 365 days (proposed) | Operation and security of the service; no personal data. The values are secrets: sent only over the core tunnel, never shown or logged | NEXA operations | Issued once per one-time code (single use, bound to school and node, at most 12 h) over the core tunnel; enrolment revokes the node's earlier tokens; node-revoke stops them all | enforced |

#### Edge → outside services

| ID | Flow | Data | Purpose | Sensitivity | Treatment | Retention (school / core) | Lawful / policy basis | Owner | Permitted sync behaviour | Status |
|---|---|---|---|---|---|---|---|---|---|---|
| X1 | General-knowledge answers from an external model (OpenAI) | the question and conversation context | General answers from gpt-4o when a server has an OpenAI key | personal-minor | **prohibited-by-default** | as L1 / held by the provider under its terms, outside PNG | Not permitted at schools without the owner's approval: it sends learners' questions to a third party abroad; PNG has no cross-border transfer rule yet, so this is a policy decision | EduNeX data owner | Off unless OPENAI_API_KEY is set; school nodes run without it (general answers from the local model) | configured |
| X2 | Web search | the search query derived from the user's question | Answering questions about current information when the user asks for it | personal-minor | **minimise** | as L1 / held by the search provider under its terms | User-initiated; the query only, never the user's identity; refused while offline (M5-002). A learner may type personal details into a query, so the owner decides per school whether web search stays on (proposed: on for teachers, owner to confirm for students) | School principal | Query text only, to DuckDuckGo; can be switched off per school if the owner prefers | needs-decision |
| X3 | Reading a web page the user gives | the URL the user pasted | Summarising a page the user chose | internal | **sync** | as L1 / none | User-initiated; no identity sent | School principal | An HTTP GET of that URL only; refused while offline | configured |

#### Core → outside services

| ID | Flow | Data | Purpose | Sensitivity | Treatment | Retention (school / core) | Lawful / policy basis | Owner | Permitted sync behaviour | Status |
|---|---|---|---|---|---|---|---|---|---|---|
| K4 | Core chat answers from OpenAI (gpt-4o) | general questions with the recent conversation; text of documents users upload; web page text a user asks about; asker's role as audience guidance; diagram requests (the request text and up to 1,800 characters of curriculum text), for the diagram's steps and labels | General, document and web-page answers in the core chat (core.edunex LMS widget); curriculum answers stay on the DGX | personal-minor | **prohibited-by-default** | n/a (core only) / core chat log as L1; at OpenAI under its API terms, outside PNG | Approved to stay ON at core on 18 Dec 2026 by NEXA operations, for answer quality; programme owner to confirm in review. Learners' questions and uploads go to a third party abroad; PNG has no cross-border rule yet. School nodes stay without a key (X1) | EduNeX data owner with the NEXA programme owner | No user email or name is sent; the content itself can identify a learner. Removing the key switches every path to the local model | configured |

#### Kept at the school only

| ID | Flow | Data | Purpose | Sensitivity | Treatment | Retention (school / core) | Lawful / policy basis | Owner | Permitted sync behaviour | Status |
|---|---|---|---|---|---|---|---|---|---|---|
| L1 | Chat transcripts at the school | user email and name; questions and answers; ratings; generated images and PDFs; share links | Chat history, conversation memory and sharing for the user | personal-minor | **local-only** | 365 days from the last message (proposed), then deleted by v0_retention; on request, a user's chats are erased / none: never synchronised | Providing the learning service the school offers its learners; transcripts may hold personal details a learner types | School principal | Must not leave the school by default. No outbox stream, inbox kind or endpoint carries transcripts | enforced |
| L2 | Uploaded documents at the school | files users upload to a chat and the text extracted from them | Answering questions about the user's own document | personal-minor | **local-only** | 30 days (proposed), then deleted by v0_retention / none | Providing the service; the user chose to upload | School principal | Must not leave the school | enforced |
| L3 | Per-user remembered terms | email → terms the user defined (e.g. 'DOE stands for ...') | Remembering a user's own definitions across chats | personal-minor | **local-only** | until the user's chats are erased, or 365 days without use (proposed) / none | Providing the service | School principal | Must not leave the school | enforced |
| L4 | Node identity state and revocations | pseudonymous subjects, confirmed and provisional roles, identity audit, revocations | Offline access control (M5-005) | personal | **local-only** | identity audit 365 days (proposed); revocations while in force, then 2 years / events and revocations as E3/E4 | Security of the service | School principal | Only the E3/E4 records leave | enforced |
| L5 | Assessment results and marks | marks, grades, assessment outcomes | None in NEXA: NEXA keeps no marks (M4-005); they stay in the school's LMS | sensitive | **prohibited** | not held by NEXA / not held by NEXA | NEXA-GOV-001 section 4: a learner-data model must be approved before NEXA may hold marks | School principal (in the LMS) | Must not be synchronised by NEXA; assessment drafts reviewed by teachers carry no marks | enforced |
| L6 | Welfare and distress escalations | that a learner was pointed to a person (helpline or teacher) | Getting a learner in distress to a human; teacher and child protection procedures | sensitive | **prohibited** | as the school's child protection procedure decides; NEXA records ids only (M4-001 TP-ESC) / none | Duty of care; handled by the school's child protection procedure, not by NEXA analytics | School principal (child protection focal point) | Must not leave the school through NEXA; never included in reports or analytics | enforced |

#### Kept at the core only

| ID | Flow | Data | Purpose | Sensitivity | Treatment | Retention (school / core) | Lawful / policy basis | Owner | Permitted sync behaviour | Status |
|---|---|---|---|---|---|---|---|---|---|---|
| K1 | Agent runs, messages and traces (core) | requests and outputs of agent workflows; pseudonymised users in traces (M3-008) | Running the M4 agents; audit and oversight | personal-minor | **pseudonymise** | not held at schools / run state 30 days (M3-006); message log per the audit retention policy (NEXA-GOV-001) | Providing the agents; audit | NEXA programme owner | Stays on core; traces carry keyed-hash user ids | enforced |
| K2 | School insights (core) | approved aggregate datasets loaded by a data steward | Explainable school insights for authorised staff (M4-008) | internal | **aggregate** | none / per dataset approval | Aggregates only; small-cell suppression and rounding (M4-008); national analytics aggregates only (NEXA-GOV-001 B4) | Data steward | No learner-level rows | enforced |
| K3 | School-node inbox (core) | E1–E5 as received | Exactly-once store of what school nodes send | personal | **sync** | n/a / per kind, as E1–E5; pruned by edge.cli outbox prune-inbox | As E1–E5 | NEXA operations | Only the listed kinds and fields are stored; rejected records keep the reason, not the content | enforced |
| C8 | National school-node registry | node id, school id, host name, school name and region; platform role, hardware and runtime profile; rollout cohort, cohort target release and approved capabilities; lifecycle state, enrolment time, token expiry and revocation time; audit log of onboarding, changes and offboarding (event, operator login, time, reason); joined at read time with E9: health state, last seen, code/chat/package versions, disk and backlog counts | Identify every managed node, coordinate rollout, and flag stale, unknown and untrusted nodes (NEXA-M6-001) | internal | **local-only** | none: the registry is kept only at core / node records for the life of the programme; decommissioned records and the audit log kept as history, 7 years (proposed) | Operation and security of the service; no learner data. Free text refuses e-mail addresses and phone numbers; operators are recorded by login name | NEXA operations | Not synchronised. Versions and health are read from E9 records already at core; nothing is asked of the node | enforced |

<!-- END data-flow matrix -->

## 5. Retention and deletion

| Data | Where | Retention | How it is enforced |
|---|---|---|---|
| Conversations (L1) | school v0 | 365 days from the conversation's last message (proposed, matching GOV-001's 12 months) | `v1/tools/v0_retention.py purge --apply`, run daily from cron. A conversation is kept or deleted whole. |
| Share links | school v0 | until they expire or their conversation is deleted | the same purge |
| Uploads (L2) | school v0 | 30 days (proposed) | the same purge |
| Remembered terms (L3) | school v0 | until the user is erased | `v0_retention.py erase-user`, then restart the chat service |
| Outbox copies | school node | 30 days after acknowledgement | `edge.cli outbox prune` (M5-004) |
| Identity audit (L4) | school node | 365 days (proposed) | to add to `identity` pruning when approved |
| Agent run state (K1) | core | 30 days (M3-006) | `state/purge.py`, hourly |
| Inbox records (K3) | core | per kind, as E1–E5 | `inbox prune` |
| LMS server backups (E8) | Dropbox (EduNeX operations) | 14 days | the backup script deletes older copies; **encryption needs a decision** |

**Deleting a person's data.** When a learner, a parent or the school asks for a person's data to be
deleted, the school administrator runs:

```bash
sudo bash -c 'set -a; . /etc/nexa-v0/v0.env; set +a; cd /opt/nexa-edge/app; \
  PYTHONPATH=. /opt/nexa-edge/venv/bin/python v1/tools/v0_retention.py --home /opt/nexa-v0 \
  erase-user learner@school.edu.pg'          # dry run: counts only
# then the same command with --apply, and: sudo systemctl restart nexa
```

The output shows a hashed user id and counts, never the email or any text. Nothing about this person was
ever sent to core except E3 (a pseudonymous subject) and any revocation (E4).

## 6. Consent and policy dependencies

- **Use by learners** relies on the school enrolling them in its LMS, under the school's own terms and
  the NDoE's policies. NEXA adds no consent of its own and collects nothing beyond what it needs to
  answer.
- **These need the owner's recorded approval, per school, before they are switched on:** core_first
  answers (E6), an OpenAI key (X1), images at a school (X4).
- **Holding marks, or giving teachers learner-level analytics,** needs the GOV-001 section 4 learner-data
  model to be approved first (M4-003, M4-005).
- **When the Data Governance and Data Protection Act passes,** the owner maps each flow to a lawful basis,
  and checks any children's data provisions against flows L1 to L3, E3 and X2.

## 7. Incident handling

An incident is any of these:
- learner data leaving a school by a route that is not in this matrix;
- an outbox or inbox record carrying content it should not;
- a lost or stolen node;
- a leaked key;
- a learner's chat seen by the wrong person.

1. **Contain** (whoever finds it, straight away):
   - stop the flow: switch the setting off, or `systemctl stop nexa-edge-gateway` to stop syncing;
   - revoke affected accounts (`edge.cli identity revoke`, M5-005);
   - rotate any exposed key (the M1-006 runbook).
2. **Report** to the NEXA programme owner, and to the school principal, within 24 hours. If a child's
   welfare is involved, also report to the safeguarding lead.
3. **Assess:** what data, whose, how many people, where it went. `data_boundary_check.sh` and the inbox
   (`/v1/edge/inbox/status`) show what was sent. Rejected records keep the reason, never the content.
4. **Notify:** the owner decides who is told (the school, the parents, the NDoE, DICT) and records the
   decision. When the Act passes, its notification rules apply.
5. **Fix and prevent:** record the incident as a defect (as M4-009 does), add a test that fails on it, and update this matrix.

## 8. Teacher and human oversight

- **Teachers review before learners see** generated lesson plans, assessments and feedback (M4-003 and
  M4-005). NEXA keeps no marks.
- **The school principal owns the school's local data (L1–L4).** They approve erasures, and any approval
  that switches on a prohibited-by-default flow.
- **The safeguarding lead reviews escalations.** They are recorded with ids only (M4-001, runbook
  section 5).
- **Oversight reads of a learner's run need a stated reason** under GOV-001. This is still open as
  M4-009 D-03.
- **National staff see aggregates only** (GOV-001 B4, M4-008).
- **Every change to the registry needs a review.** A new flow fails the tests until it is registered with
  every field and reviewed.

## 9. How it is enforced and checked

| Check | What it proves |
|---|---|
| `v1/tests/test_data_flows_m5_006.py` (CI) | every registry entry is complete, every outbox stream, inbox kind, edge endpoint and outside call in v0 is registered, learner data never leaves the school freely, transcripts cannot pass the inbox, retention and erasure work, and this matrix is up to date |
| `v1/edge/deploy/data_boundary_check.sh` (on a node) | X1 no OpenAI key, X4 images off, E6 local answers, L1 signed identity, and a retention report with counts only |
| `v1/tools/data_flow_matrix.py --write` | regenerates section 4 from the registry |

**Open decisions for the reviewer:**
1. Retention: 365 days for conversations and 30 days for uploads.
2. Whether students keep web search (X2).
3. **The school LMS backups (E8).** Each night they send each school's full Moodle database and files to Dropbox, kept for 14 days. Approve the transfer, and require client-side encryption (rclone crypt) with access limited to named operators.
4. **OpenAI at the core (K4):** kept ON by decision of NEXA operations on 18 Dec 2026. The programme owner confirms it. If it is withdrawn, remove `OPENAI_API_KEY` from `/etc/nexa/nexa.env` and restart the chat. Schools stay without a key either way.
5. Who the safeguarding lead is.
