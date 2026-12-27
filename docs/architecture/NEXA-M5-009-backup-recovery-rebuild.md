# NEXA-M5-009: Backup, recovery and edge node rebuild

Status: **built and verified at Hutjena** (restore validation `RESULT known-good`; configuration backup at core),
26–28 Dec 2026. Evidence: `evidence/m5-009-recovery-hutjena-20261228.md`. The full rebuild drill on spare
hardware is open item O2.

Acceptance: *a documented rebuild process can restore a replacement node to a known-good state without
relying on undocumented local knowledge or copying secrets insecurely.*

How this is met:
- **No undocumented local knowledge.** Everything that was set up by hand at Hutjena is now in the repo
  (v0 service, Ollama settings, models with their digests, v0 package lock) or in the **node profile** that
  every node sends to core (section 2). `rebuild.sh` rebuilds from those two sources only.
- **No secrets copied by hand.** Each secret is made again on the new node, issued by core with a one-time
  code, or read from the school's Moodle over SSH straight into the settings file (section 4). Nothing is
  shown on screen, pasted, put on a USB stick or copied from the old disk.
- **Known-good is a test, not an opinion.** `validate_restore.sh` checks services, data, answers, sync,
  security and the configuration against the profile, and prints `RESULT known-good` only when all pass.

Builds on M5-003 (signed packages), M5-004 (outbox), M5-005 (school identity), M5-006 (data-flow matrix:
flows E11 and C7 added), M5-007 (hardening, audit) and M5-008 (signed admin, releases, rollback).

## 1. What is on a school node, and where it comes back from

| Item | On the node | Backed up / source of truth | Recovered by |
|---|---|---|---|
| Operating system (JetPack 6.2.1, L4T R36.4.3) | NVMe | NVIDIA image | Flash (6.1), `rebuild.sh preflight packages` |
| Network, firewall, SSH settings | NetworkManager, ufw, sshd drop-in, `/etc/nexa-edge/harden.env` | **Node profile at core** | `preflight` prints the nmcli line; `harden` re-applies |
| Edge code (v1) | `/opt/nexa-edge/app` (+ `prev`) | Git, signed releases (M5-008) | `rebuild.sh edge` |
| Edge settings (non-secret) | `/etc/nexa-edge/edge.env` | Node profile | `install.sh` defaults + profile |
| Edge credentials (core token, sync key) | `edge.env` | **Issued by core** | `rebuild.sh enrol` (one-time code) |
| Local identity secret, knowledge-gateway token | `edge.env` | Not backed up: made on the node | `install.sh` makes new ones |
| Curriculum package (signed) | `/var/lib/nexa-edge/packages` | **Core** (approved packages) | `rebuild.sh package` / `recover package` |
| Edge search index, registry | `/var/lib/nexa-edge/registry.db` | Built from the package | Installed with the package |
| Outbox (records waiting for core) | `/var/lib/nexa-edge/outbox.sqlite` | Itself until acknowledged by core | `recover outbox` (6.3); lost if the disk is lost |
| Identity state, revocations | `/var/lib/nexa-edge/identity/` | Core (M5-005: revocations return at reconnect) | Automatic at first sync |
| Models | Ollama store | **`models.json`** (names + digests) | `rebuild.sh ollama` pulls and checks digests |
| Ollama settings | `ollama.service.d/nexa-edge.conf` | **Repo** `ollama-nexa-edge.conf` | `rebuild.sh ollama` |
| Chat (v0) code, PDFs | `/opt/nexa-v0` | **Repo** (root of `main`) | `rebuild.sh v0` |
| Chat Python packages | `/opt/nexa-v0/venv` | **Repo** `v0-requirements.lock` | `rebuild.sh v0` |
| Chat settings (non-secret) | `/etc/nexa-v0/v0.env` | Node profile | `rebuild.sh v0` |
| Chat database password, ingest token | `v0.env` | Not backed up: made on the node | `rebuild.sh v0` makes new ones |
| School identity key | `v0.env`, `edge.env` | **The school's Moodle** (`local_nexa_integration/assertion_key`) | `rebuild.sh key` (read over SSH, never shown) |
| Chat curriculum index (Chroma) | `~nexa/Nexa/chroma_store` | Built from the PDFs + package lessons | First start of v0, then `rebuild.sh lessons` |
| **Learner chat history** | MariaDB `nexa_ai` | **Not backed up off the node** (M5-006 L1: transcripts stay local) | Lost with the disk; see RPO |
| Tunnel key | `/etc/nexa-edge/tunnel/id_tunnel` | Not backed up: a new key is made | `rebuild.sh tunnel` (public key only is sent) |
| Operator signers, admin windows | `/etc/nexa-edge/admin_signers`, `admin.json` | Repo / node profile | `install.sh` |

## 2. Configuration backup: the node profile

The root admin agent (M5-008) writes `/var/lib/nexa-edge/admin/profile.json` every 6 hours (and on
`collect_state`). The node sends it to core on stream `profile`, kind `node_profile`, **only when it changes**.
Core keeps every version; `nexa profile --school <school>` prints the latest.

It holds: platform and versions (L4T, code release, package version, chat code hash), network (connection,
method, address, gateway, DNS), firewall settings and rules, SSH settings, admin windows, the non-secret
lines of `edge.env` and `v0.env`, models with digests, Ollama settings, the tunnel's endpoints and trusted
host-key fingerprints, and which services are enabled.

**No secrets**, enforced twice:
1. On the node (`profile.py`): a setting is dropped if its name looks secret (`KEY`, `TOKEN`, `SECRET`,
   `PASSWORD`, `PASS`, `PWD`, `CREDENTIAL`) **or** its value looks secret (a JWT, 32+ hex, 40+ base64,
   `sk-…`, a PEM block). If anything secret is still found, no profile is written.
2. At core (`inbox.py`): a profile that carries a secret-looking value is refused and only the reason is kept.

## 3. Recovery-point and recovery-time expectations

RPO = how much can be lost. RTO = how long until the school has a working service again.

| Scenario | RPO | RTO (target) | Notes |
|---|---|---|---|
| Configuration | ≤ 6 h of configuration changes (profile interval); 0 for anything in the repo | — | Run `nexa admin … collect_state` after a change to send the profile at once |
| Curriculum package / edge index damaged | 0 (core holds every approved package) | 15 min | `recover package`; the previous package is served meanwhile if it is intact |
| Chat curriculum index damaged | 0 (rebuilt from PDFs + package) | 30–40 min | v0 rebuilds on start; then `rebuild.sh lessons` |
| Outbox damaged | 0 for readable rows; unreadable rows lost | 5 min | `recover outbox`; health and reports are regenerated anyway |
| Model damaged or changed | 0 | 20–60 min (download size, school link) | `rebuild.sh ollama` |
| Chat database damaged | Since the last local dump (**none today**: open item O1) | 15 min to an empty working chat | History is learner data that stays local by design |
| Disk / board failure → replacement node | Learner chat history: **all** (local-only). Unsent outbox records: since the last sync (normally ≤ 15 min online). Everything else: 0 | **4 h** with a spare Jetson on site, plus delivery time | Section 5 |
| Factory rebuild of the same node | As replacement | 4 h | Section 5 |
| Stolen or lost node | As replacement, plus credentials must be stopped | 1 h to cut access; rebuild as above | Section 6.6 |

RTO breakdown for a full rebuild (to be confirmed by the drill): flash 45 min; packages 10; Ollama and
11 GB of models 30–90 min depending on the link; edge, enrol, tunnel, package 30; chat with first index
build 40; lessons, hardening, validation 30.

## 4. Secrets: how each one comes back

| Secret | Where it comes from on a rebuild | Crosses the network? | Shown to anyone? |
|---|---|---|---|
| Core token (`NEXA_EDGE_CORE_TOKEN`) | Core issues it for a **one-time code** | Yes, inside the SSH tunnel | No: written straight into `edge.env` |
| Sync key (`NEXA_EDGE_SYNC_KEY`) | Core derives it for the school, with the token | Yes, inside the tunnel | No |
| One-time enrolment code | Operator makes it on core (`nexa enroll-code`) | Typed by the operator, not echoed | To the operator only; useless once used or after ≤ 12 h |
| Local identity secret, gateway token | Made on the node by `install.sh` | No | No |
| Chat DB password, ingest token | Made on the node by `rebuild.sh v0` | No | No |
| Tunnel private key | Made on the node; only the **public** key is added to the jump host and core, limited with `restrict,permitopen` | Public key only | Public key only |
| School identity key | Read from the school's Moodle with `cfg.php` over SSH, straight into both env files | Yes, inside SSH (LMS → node, same LAN) | No |
| Operator signing key | Stays with the operator (`~/.ssh/nexa_admin`, passphrase); only the public key is in the repo | No | No |

Enrolment details (`v1/edge/enroll.py`):
- The code has 100 bits of randomness; core stores only its sha256, bound to one school and one node name,
  with a time limit of at most 12 h. It is spent on first use, **including a failed use** (wrong node).
- Enrolment revokes every earlier token of that node (`node-revocations.json`), so the old disk's token no
  longer works at core. `nexa node-revoke --school <s> --node <n>` stops all of them (stolen node).
- Every enrolment is logged at core (`enroll-log.jsonl`): school, node, who issued the code, when.

The old node's secrets are never reused. If the old disk is ever found, it holds only revoked credentials,
a tunnel key that is no longer authorised, and (unless rotated) the school identity key (see 6.6).

## 5. Rebuild procedure (replacement hardware or factory rebuild)

Before you start, from core (any operator):
```
nexa profile --school <school> > <school>-profile.json     # the configuration to restore
nexa enroll-code --school <school> --node <new-hostname>     # one-time code, valid 12 h at most
```

On the new node (after 6.1), as the admin account:
```
sudo -v
git clone https://github.com/LearnX-AI/Nexa.git ~/Nexa-src            # or: copy a signed release
cd ~/Nexa-src && REL=$(git rev-parse --short=12 origin/main)
rm -rf /tmp/nexa-rel && mkdir -p /tmp/nexa-rel && git archive origin/main | tar -x -C /tmp/nexa-rel
cd /tmp/nexa-rel && R="sudo bash v1/edge/deploy/rebuild.sh <school>"
$R preflight --profile ~/<school>-profile.json
$R packages
$R ollama
sudo env NEXA_RELEASE=$REL bash v1/edge/deploy/rebuild.sh <school> edge --profile ~/<school>-profile.json
$R tunnel --profile ~/<school>-profile.json       # add the printed public-key lines; remove the old node's
sudo systemctl enable --now nexa-core-tunnel
$R enrol                                          # type the one-time code
$R package
$R v0 --profile ~/<school>-profile.json
sudo env NEXA_LMS=<lms-admin>@<lms-ip> NEXA_MOODLE=<moodle-dir> bash v1/edge/deploy/rebuild.sh <school> key
$R lessons
$R harden --profile ~/<school>-profile.json       # then harden.sh firewall-confirm within 5 minutes
$R validate --profile ~/<school>-profile.json     # must end with: RESULT known-good
```
Every step can be re-run; each checks first and changes only what is missing. If a step fails, fix the
cause it prints and run that step again.

Unlike the M5-002 install, the archive here includes the repository root, because the chat (v0) code and
curriculum PDFs live there.

## 6. Scenarios

### 6.1 Factory image
Flash JetPack 6.2.1 (L4T R36.4.3) with NVIDIA SDK Manager to the NVMe, create the admin account, set the
time zone to `Pacific/Port_Moresby`, and set the static address from the profile (`preflight` prints the
exact `nmcli` line). L4T packages are then held (`packages`): L4T changes only with a new tested image.

### 6.2 Local knowledge or index damaged
```
nexa-node recover check       # integrity of registry, outbox, identity, package signature and chunk count, disk
nexa-node recover package     # set the damaged package aside, serve the previous one, fetch it again from core
```
(`nexa-node` = the node CLI as `nexa-edge`, see M5-008 section 4.) The chat's own index is rebuilt by
stopping `nexa`, moving `chroma_store` aside, and starting `nexa` (it rebuilds from the PDFs), then
`rebuild.sh <school> lessons`.

### 6.3 Queued sync damaged
`recover outbox` reads every row that can still be read, moves the damaged file aside
(`outbox.sqlite.damaged-<time>`), starts a new outbox (new epoch) and queues the saved rows again **under
their original record ids**. Core keeps each record once by id, so rows that had already arrived are not
duplicated (test `test_outbox_reset_keeps_unsent_records_under_their_ids`).

### 6.4 Model or package reinstallation
`rebuild.sh <school> ollama` installs the pinned Ollama, re-applies its settings, pulls any missing model
and **refuses** a model whose digest differs from `models.json`. A model change goes through a PR to
`models.json` and the eval gate, not a manual `ollama pull`. Curriculum packages: `nexa-node pull`.

### 6.5 Corrupted storage
1. `recover check`: what is damaged. 2. If only data files: 6.2 / 6.3. 3. If the file system or disk:
treat as hardware failure (6.7). Check the disk with `smartctl -a /dev/nvme0` (package `smartmontools`).

### 6.6 Stolen or lost node
1. On core: `nexa node-revoke --school <s> --node <n>` (every node token stops at once).
2. Remove its tunnel public key from the jump host and core.
3. Rotate the school identity key: `NEXA_KEY_ROTATE=1` with the `key` step on the new node sets a new key in
   Moodle; the old key stops working for new sign-ins at once (sessions end within 8 h, M5-005).
4. Rotate the core-side sync key for that school only if the package contents are a concern (M5-007 key table).
5. Rebuild as in section 5.

### 6.7 Hardware replacement
Rebuild a spare as in section 5, with the old node's host name (or a new one: make the code for that name).
The new node gets the old address, so the LMS and firewall rules need no change.

## 7. Validation after restoration (`validate_restore.sh`)

Read-only. Each line is PASS or FAIL; the last line is `RESULT known-good` (exit 0) or `RESULT n FAIL`.
1. Services active: `nexa`, `nexa-edge-gateway`, `nexa-edge-knowledge`, `nexa-core-tunnel`, `ollama`, `ufw`,
   `nexa-edge-admin.timer`, `mariadb`.
2. `recover check`: databases, package signature and chunk count, disk.
3. A curriculum answer from the local model, with a short-lived local student token.
4. The chat page answers (200).
5. Core reachable through the tunnel.
6. The outbox delivers to core.
7. `security_audit.sh`: 0 FAIL (M5-007).
8. `data_boundary_check.sh`: PASS (M5-006).
9. With the expected profile: school, code release, package version, chat code, network, firewall settings,
   SSH settings, admin windows, edge and chat settings, and model digests all match.

## 8. Acceptance tests

| Criterion | Tests (`v1/tests/test_edge_m5_009.py`) |
|---|---|
| Credentials without copying secrets | `test_code_enrols_once_for_one_node_and_never_stores_the_code`, `test_wrong_node_or_expired_code_is_refused_and_spent`, `test_enrolment_writes_credentials_into_the_env_file_keeping_the_rest` |
| Old node's credentials stop working | `test_reenrolment_revokes_the_old_nodes_tokens`, `test_core_refuses_a_revoked_node_token` |
| Configuration backup has no secrets | `test_profile_keeps_settings_and_drops_secrets`, `test_core_returns_the_latest_profile_of_a_node` |
| Damaged storage found and recovered | `test_check_finds_a_damaged_database`, `test_outbox_reset_keeps_unsent_records_under_their_ids`, `test_outbox_reset_survives_an_unreadable_file` |
| Rebuild documented in code, no secret shown | `test_rebuild_script_never_shows_or_copies_a_secret`, `test_pinned_models_and_settings_are_in_the_repo`, `test_validate_restore_is_valid_and_read_only` |
| Data flows registered | `test_data_flows_m5_006.py` (E11 node profile, C7 enrolment) |

## 9. Open items

| # | Item | Owner |
|---|---|---|
| O1 | Chat history has no backup at all, so a damaged database loses it. Option: a nightly local `mysqldump` kept on the node for 7 days (protects against corruption, not disk loss; it is another copy of learner transcripts, so it needs the M5-006 retention owner's approval) | Data owner |
| O2 | Live drill: rebuild Hutjena's configuration on a spare (or the same node after a backup of its learner data) and record the RTO | NEXA operations |
| O3 | A spare Jetson per region, prepared to step 5 `ollama`, would cut the RTO to about 1 h | Programme owner |
| O5 | Hutjena's chat ran `main.py` from 84d2c81 (21 Dec), without the M5-007 fixes F-05 (unguessable PDF names) and F-06 (ingest fails closed): found by comparing with the repo on 26 Dec. Update it to `main`; the profile's chat hash now shows such drift | NEXA operations |
| O4 | Pomnsoe and Sogeri: deploy M5-009 and confirm their profiles arrive at core | NEXA operations |
