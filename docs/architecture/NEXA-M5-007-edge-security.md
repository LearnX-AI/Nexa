# NEXA-M5-007: Edge security, hardening and secrets management

Status: **in progress**. The threat model and checklist are complete. Hutjena's audit results feed the
findings register (section 6).
Applies to: school edge nodes (pilot: Hutjena, NVIDIA Jetson, Ubuntu). It does not cover school LMS
servers: NEXA is never installed on them (M5-001).

## 1. What we protect

| Asset | Where on the node | Why it matters |
|---|---|---|
| Learner chats, uploads and remembered terms (M5-006 L1–L3) | MariaDB `nexa_ai`, `/opt/nexa-v0/uploads`, `user_memory.json` | Personal data of minors |
| School identity key (`NEXA_ASSERTION_KEY`) | `/etc/nexa-v0/v0.env`, `/etc/nexa-edge/edge.env`, and the school LMS's plugin setting | Anyone holding it can sign in to the chat as any teacher or student of that school (M5-005) |
| Node signing secret (`NEXA_IDENTITY_SECRET`) | `edge.env` | Mints tokens for the node's own services. Generated on the node and valid only there. |
| Core credentials: `NEXA_EDGE_CORE_TOKEN`, `NEXA_EDGE_SYNC_KEY`, tunnel key `~/.ssh/nexa_core_tunnel` | `edge.env`, the service account's `~/.ssh` | They reach the core as this school: send to its inbox, fetch its packages, open the tunnel (limited to core port 8103) |
| GitHub deploy key (`Host github-nexa`) | the admin account's `~/.ssh` | Read-only access to the NEXA source |
| Knowledge packages and models | `/var/lib/nexa-edge`, Ollama store | Integrity: a learner must get the approved curriculum |
| The node's availability | the whole node | Lessons and exams depend on it, offline included |

## 2. Who might attack, and how

| Actor | Realistic aim | Entry points |
|---|---|---|
| A1 Internet user | Read chats or files, use the service, deface | The chat via the Cloudflare route (`nexa-<school>.edunex.edu.pg` → node:8000) |
| A2 Student or visitor on the school LAN | Read others' chats, act as a teacher, disrupt classes | node:8000, :8103 and :22 on the LAN, Wi-Fi |
| A3 Staff member with physical access | Copy data, take the node, plug in USB | The console, USB, the disk |
| A4 Thief | Resell the hardware; data exposure follows | The disk |
| A5 Compromised supplier or core | Push malicious code, packages or models | git, pip, apt, the Ollama registry, knowledge packages |
| A6 Compromised school LMS server | Forge sign-ins | It holds the assertion key |

## 3. Threats and controls

| # | Threat | Control | State |
|---|---|---|---|
| T1 | Internet user reads or writes chats (A1) | Signed school identity: every chat call needs a session from the LMS, and another user's chats are refused (M5-005) | In place |
| T2 | Internet user fetches generated files by guessing names (A1) | `/assets` names carry 96 random bits | **Fixed (F-05)** |
| T3 | Material injected through `/ingest-material` (A1, A2) | Token required, compared in constant time; refused when unset | **Fixed (F-06)** |
| T4 | LAN users reach internal services (A2) | Host firewall: chat port open to the LAN and the tunnel host only, knowledge port to the LMS server, SSH to the admin network, Ollama on loopback | Checklist H4 |
| T5 | Password guessing on SSH (A2) | Keys only, no root login, `MaxAuthTries` 4 or fewer, SSH limited to named accounts | Checklist H3 |
| T6 | A bug in a NEXA service becomes control of the node | Services run as accounts with no login and no sudo, under systemd sandboxing | **F-01, F-02** |
| T7 | A stolen node exposes learner data and keys (A3, A4) | Disk encryption; keys revocable from core; per-school keys | **F-07 tracked** |
| T8 | Tampered boot or OS (A3) | Secure boot where the hardware allows; BIOS or bootloader locked | F-08 tracked |
| T9 | Malicious package or model (A5) | Packages signed and verified before install (M5-003); code by git over a read-only deploy key; apt signatures required; pinned Python requirements | In place, plus H1.4 |
| T10 | Forged sign-in from a compromised LMS (A6) | Per-school key, so the damage stays at one school; key rotation and revocation (M5-005); the LMS is outside NEXA's control | Accepted, with rotation |
| T11 | Unpatched OS | Unattended security updates; reboots in a set window | Checklist H1 |
| T12 | Secrets leak through source, ClickUp, ZIPs, chat or logs | Section 5: env files only, CI credential scan, log redaction (M1-006) | In place |
| T13 | No trail after an incident | Persistent journal, sudo and SSH logged, identity audit (M5-005), outbox and inbox records (M5-004) | Checklist H9 |

## 4. Hardening checklist

`v1/edge/deploy/security_audit.sh` checks every item it can and prints `PASS`, `WARN` or `FAIL` with the
ID below. It is read-only and never prints a secret. Items marked *manual* are recorded by the installer
at handover.

| ID | Requirement | Severity if missing |
|---|---|---|
| H1.1 | No reboot pending after updates | Medium |
| H1.2 | No pending security updates | High |
| H1.3 | Unattended security upgrades on | Medium |
| H1.4 | Every apt source signature-checked (no `trusted=yes`) | Critical |
| H2.1 | Only named administrators in `sudo` | High |
| H2.2 | No `NOPASSWD` sudo rules, except a documented, narrow one | Medium |
| H2.3 | Root password locked | Medium |
| H2.4 | Each NEXA service runs as its own account, with no login shell and not in `sudo` | High |
| H3.1 | SSH: no root login | High |
| H3.2 | SSH: keys only, no passwords | High |
| H3.3 | SSH: no keyboard-interactive login | Medium |
| H3.4 | SSH: no X11 forwarding | Low |
| H3.5 | SSH: `MaxAuthTries` 4 or fewer | Low |
| H3.6 | SSH: `AllowUsers` or `AllowGroups` set | Medium |
| H3.7 | Authorized keys reviewed: each one known and named | Medium |
| H4.1 | Host firewall on, default deny incoming | High |
| H4.2 | Only the expected ports listen on the network: 8000 (chat), 8103 (knowledge), 22 (SSH) | High |
| H4.3 | Each open port limited to the sources that need it (T4) | High |
| H5.1 | Secret env files owned by root, mode 640 or tighter, readable only by the service's group | Critical |
| H5.2 | Data directories not world-accessible | High |
| H5.3 | Private keys mode 600 | Critical |
| H5.4 | No secrets in shell history | Medium |
| H5.5 | No release or transfer leftovers in `/tmp` | Low |
| H5.6 | No world-writable NEXA files | High |
| H6.1 | Data at rest encrypted (LUKS) | High (F-07) |
| H6.2 | Swap encrypted or off | Medium |
| H6.3 | Data volumes known and sized | Info |
| H7.1 | Secure boot on where the hardware supports it (*manual* on Jetson) | Medium (F-08) |
| H7.2 | Bootloader or BIOS password set | Low |
| H8.1 | systemd sandboxing: `NoNewPrivileges`, `ProtectSystem=strict`, `PrivateTmp`, `ProtectHome`, no capabilities | Medium |
| H9.1 | Journal persistent | Medium |
| H9.2 | Journal size capped | Low |
| H9.3 | auditd (optional) | Low |
| H9.4 | Failed SSH logins reviewed | Info |
| H9.5 | Sudo use reviewed | Info |
| H9.6 | Clock NTP-synchronised (sign-in tokens expire within minutes) | High |
| H10.1 | Revocations file present (M5-005) | Info |
| H10.2 | Packages kept locally for reinstall | Info |
| H11 | Physical: node in a locked room or cabinet; USB boot disabled (*manual*) | Medium |

## 5. Secrets: the approved mechanism

M1-006 is the approved mechanism; this section applies it to the school node.

- **Where secrets live:** only in root-owned env files (`/etc/nexa-edge/edge.env`, `/etc/nexa-v0/v0.env`),
  group-readable by the one service account that needs them (mode 640), and loaded by systemd
  `EnvironmentFile=`. SSH keys live in the service account's `~/.ssh`, mode 600.
- **Created on the node:** the installer generates the node signing secret and the local service token;
  they are never printed and never leave the node.
- **Issued by core, delivered once:** the core token, sync key and tunnel key go to the node by the
  transfer route (DGX → jump host → PC → node). Every copy is deleted after use.
- **Never:** in git, ClickUp, shared ZIPs, chat messages, screenshots or logs. CI fails on credential
  patterns in the repository (`test_no_credentials_in_repo`). Logs redact secret fields (M1-006 section 5).
  The audit reports secrets in shell history (H5.4).
- **Inventory and rotation:**

| Secret | Created by | Lifetime | Rotate | Revoke if lost |
|---|---|---|---|---|
| `NEXA_IDENTITY_SECRET` (node) | installer | until rotated | yearly, or on suspicion | regenerate; local tokens become invalid |
| `NEXA_KNOWLEDGE_GATEWAY_TOKEN` (node, local) | installer | 1 year (F-04) | with the secret above | as above |
| `NEXA_ASSERTION_KEY` (per school) | operator | until rotated | yearly, or when LMS admins change | new key in the LMS and both env files; old sessions end within 8 hours |
| `NEXA_EDGE_CORE_TOKEN` | core identity CLI | 180 days | before expiry (next: June 2027) | revoke the subject at core (M5-005 revocations) |
| `NEXA_EDGE_SYNC_KEY` | core `edge.cli school-key` | until rotated | yearly | new key at core; the node refuses old packages |
| Tunnel key `nexa_core_tunnel` | operator | until rotated | yearly | remove from the jump host's and the DGX's `authorized_keys` |
| `NEXA_DB_PASSWORD`, `NEXA_INGEST_TOKEN` (v0) | operator | until rotated | yearly | `ALTER USER`; new token in v0 and the loader |
| GitHub deploy key | operator | until rotated | yearly | delete the key in GitHub |

## 6. Findings register

| ID | Finding | Severity | State | Owner |
|---|---|---|---|---|
| F-01 | Edge services run as `nvidia`, the interactive admin account (in `sudo`) | High | open: dedicated `nexa-edge` account in the installer | NEXA engineering |
| F-02 | No systemd sandboxing on the edge units | Medium | open: hardening drop-ins | NEXA engineering |
| F-03 | Knowledge service listens on all interfaces with no firewall | High | open: firewall (H4) | NEXA operations |
| F-04 | Local service token valid for 10 years | Low | open: 1 year, renewed by the installer | NEXA engineering |
| F-05 | `/assets` PDF names guessable from the time they were made, and served without sign-in | Medium | **fixed** in this change | NEXA engineering |
| F-06 | `/ingest-material` accepted anything when no token was set | Medium | **fixed** in this change | NEXA engineering |
| F-07 | Node disk not encrypted | High | **tracked**: LUKS for data volumes on the next build; a running Jetson cannot be encrypted in place | NEXA operations |
| F-08 | Jetson secure boot (fuse-based, irreversible) not enabled | Medium | **tracked**: decide with the hardware supplier before scaling beyond the pilot | Programme owner |
| F-09 | School LMS backups to Dropbox unencrypted, including the LMS's copy of the assertion key (M5-006 E8) | High | **tracked**: rclone crypt, owner decision pending | EduNeX operations |

Hutjena's audit results add findings here (section 8).

## 7. Incident response for a school node

1. **Contain.** For a suspected compromise or a lost node:
   - revoke the node's core token at core (`identity core-revoke`), so its outbox and package downloads
     stop;
   - remove the tunnel key from the jump host and the DGX;
   - if it's reachable, stop the chat (`systemctl stop nexa`) and remove the Cloudflare route.
2. **Rotate.** Issue a new assertion key for the school (in the LMS and both env files), and rotate the
   sync key, the DB password and the ingest token. A stolen node's keys never work again.
3. **Assess.** Use the journal, the identity audit (`edge.cli identity status`), the inbox records at core,
   and `security_audit.sh`. Learner data at risk: the chats on that node (M5-006 L1–L3).
4. **Notify.** As M5-006 section 7: the programme owner and the school principal within 24 hours, the
   safeguarding lead if a child is affected.
5. **Recover.** Reinstall the OS, run `install.sh <school>` with new keys, install the latest package from
   core, then run `data_boundary_check.sh` and `security_audit.sh`. Chat history from before the incident
   is not restored onto a node that may have been tampered with.
6. **Learn.** Record a finding here, with a test or an audit check that would have caught it.

**Tamper expectations:** a node that has been out of the school's control (stolen, repaired by a third
party, found opened) is treated as compromised: recover it by steps 1–5, don't just reconnect it.

## 8. Audit results

*To be filled from `security_audit.sh` on Hutjena.*
