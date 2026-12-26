# NEXA-M5-007: Edge security, hardening and secrets management

Status: **complete for the pilot node** (26 Dec 2026). The threat model and checklist are done. At Hutjena, every
critical finding is fixed and the rest are tracked (section 6). Secrets follow the approved mechanism (section 5).
Evidence: `evidence/m5-007-hardening-hutjena-20261226.md`.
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
| H1.3 | Unattended security upgrades on, and the daily `apt-daily-upgrade.timer` running (Jetson images ship it off) | High |
| H1.4 | Every apt source signature-checked (no `trusted=yes`) | Critical |
| H2.1 | Only named administrators in `sudo` | High |
| H2.2 | No `NOPASSWD` sudo rules, except a documented, narrow one | Medium |
| H2.3 | Root password locked | Medium |
| H2.4 | Each NEXA service runs as its own account, with no login shell and not in `sudo` | High |
| H2.5 | System folders (`/etc`, `/usr`, `/usr/sbin`, `/usr/lib`, `/boot`, `/opt`…) and kernel modules belong to root and are not writable by a group or others | Critical |
| H2.6 | Services that start as root run only files, in folders, that root alone can change | Critical |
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
| H5.2 | Data directories not readable by other accounts (traverse only, where the chat must open `revocations.json`) | High |
| H5.3 | Private keys mode 600 | Critical |
| H5.4 | No secrets in shell history | Medium |
| H5.5 | No release or transfer leftovers in `/tmp` | Low |
| H5.6 | No world-writable NEXA files | High |
| H5.7 | Data files (outbox, inbox, identity, uploads) readable only by their service | High |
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
| F-01 | `nexa-edge-gateway`, `nexa-edge-knowledge` and `nexa-core-tunnel` run as `nvidia`, the interactive admin account (in `sudo`). The chat runs as `nexa` with no login. | High | **fixed** at Hutjena (26 Dec): `install.sh` creates `nexa-edge` (no login, no sudo) with code owned by root; `harden.sh tunnel` moves the tunnel and its key to `/etc/nexa-edge/tunnel` | NEXA engineering |
| F-02 | No systemd sandboxing: `systemd-analyze security` rates all three NEXA units UNSAFE | Medium | **fixed** at Hutjena for the edge services and tunnel (26 Dec): sandbox drop-in for the edge services, removed automatically if they don't come back healthy; sandboxed tunnel unit. The chat (`nexa.service`, interim v0) is tracked until it is replaced | NEXA engineering |
| F-03 | No host firewall. 9 ports open to the network, including printing (631) and rpcbind (111), which the node does not use | High | **fixed** at Hutjena (26 Dec): firewall on and confirmed; printing (a snap) disabled; rpcbind masked | NEXA operations |
| F-04 | Local service token valid for 10 years | Low | open | NEXA engineering |
| F-05 | `/assets` PDF names guessable from the time they were made, and served without sign-in | Medium | **fixed** in this change | NEXA engineering |
| F-06 | `/ingest-material` accepted anything when no token was set | Medium | **fixed** in this change | NEXA engineering |
| F-07 | Node disk not encrypted | High | **tracked**: LUKS for data volumes on the next build; a running Jetson cannot be encrypted in place. Until then: physical security (H11), and revocation and rotation (section 7) | NEXA operations |
| F-08 | Jetson secure boot (fuse-based, irreversible) not enabled | Medium | **tracked**: decide with the hardware supplier before scaling beyond the pilot | Programme owner |
| F-09 | School LMS backups to Dropbox unencrypted, including the LMS's copy of the assertion key (M5-006 E8) | High | **tracked**: rclone crypt, owner decision pending | EduNeX operations |
| F-10 | 521 Ubuntu security updates pending; automatic security updates off | Critical | **fixed** at Hutjena (26 Dec): 539 security updates installed (L4T held), rebooted, automatic updates scheduled | NEXA operations |
| F-11 | SSH: root login allowed with a key, password login on, X11 on, any account may log in | High | **fixed** at Hutjena (26 Dec): no root login, no X11, 3 tries, `AllowUsers nvidia`. Passwords stay on until each admin has a key (F-12) | NEXA operations |
| F-12 | No SSH keys on the node: every admin login uses a password | Medium | **tracked**: install the admins' keys, then `KEYS_ONLY=yes harden.sh basics --apply` | NEXA operations |
| F-13 | Journal in memory only: logs lost on reboot | Medium | **fixed** at Hutjena (26 Dec) | NEXA operations |
| F-14 | `/var/lib/nexa-edge`, its identity folder and the chat's uploads readable by every account | Medium | **fixed** in code (`identity.py` sets 711) and at Hutjena (26 Dec) | NEXA engineering |
| F-15 | 2 shell-history lines look like typed secrets | Low | **fixed** at Hutjena (26 Dec): lines removed. They were typed on the node only and never shared | NEXA operations |
| F-16 | `/etc`, `/etc/init.d`, `/usr`, `/usr/sbin`, `/usr/lib`, `/usr/local`, `mount.nfs` and all 1,527 kernel-module files belonged to `nvidia` and were group-writable, from the Jetson image: `nvidia` (and every service running as it) could replace system programs or load kernel code without sudo | Critical | **fixed** at Hutjena (26 Dec): ownership back to root, write removed. New audit checks H2.5 and H2.6 catch it on every node | NEXA operations |
| F-17 | The supplier's setup kit `/opt/twsetup` (run as root by the one-time `twInit` service, when a factory file is present) was owned by `nvidia` | Medium | **fixed** at Hutjena (26 Dec): root-owned, `twInit` disabled. `twsetup` (USB/OTG switch) kept | NEXA operations |
| F-18 | DGX: `~/.ssh/authorized_keys` group-writable | Low | open: `chmod 600` | NEXA operations |
| F-21 | Automatic updates were configured, but the daily apt timers were off in the Jetson image, so they would never run; the audit passed H1.3 on the setting alone | High | **fixed**: `harden.sh basics` enables the timers, and H1.3 fails without them. At Hutjena the timers are enabled (26 Dec) | NEXA operations |
| F-19 | `/boot` (kernel, device tree, `extlinux.conf`) belonged to `nvidia`, from the Jetson image: `nvidia` could change what the node boots | Critical | **fixed** at Hutjena (26 Dec): root-owned. H2.5 now checks inside `/boot` | NEXA operations |
| F-20 | The core rejected the node's identity events (`unknown kind 'identity_event'`): the core's knowledge service was still the M5-004 version | Medium | **fixed** (26 Dec): core at `d8f439f`; 9 events requeued and acknowledged | NEXA operations |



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

## 8. Audit results: Hutjena, 26 Dec 2026 (before hardening)

Jetson Orin NX, Ubuntu 22.04.5, kernel 5.15.148-tegra. `security_audit.sh`: **6 FAIL, 14 WARN**. After steps 1–2
and the F-16/F-17 fixes the same day: **4 FAIL, 5 WARN**; after part 2, the update backlog and a reboot: **0 FAIL**. (In between, the remaining FAILs were H1.2, the update backlog, and H2.4 ×3
(fixed by part 2).) The firewall was tested by a new SSH login and a chat answer before it was confirmed.

| Area | Result |
|---|---|
| H1 updates | FAIL: 521 security updates pending; WARN: no automatic updates. PASS: apt signatures on every source, no reboot pending |
| H2 accounts | FAIL ×3: the edge gateway, knowledge and core tunnel run as `nvidia` (sudo). PASS: the chat runs as `nexa` (nologin), Ollama as `ollama`, no NOPASSWD, root locked, one admin account |
| H3 SSH | FAIL: `PermitRootLogin without-password`. WARN: passwords, X11, `MaxAuthTries` 6, no `AllowUsers`. All admin logins come from the school LMS server (10.10.50.10); 0 failed logins in 7 days |
| H4 network | FAIL: no firewall. Open to the network: 22, 8000, 8103, 111 (rpcbind), 631 (printing); Tailscale on its own interface. Local only: Ollama, model gateway, MariaDB, tunnel |
| H5 secrets | PASS: `edge.env` root:nvidia 640, `v0.env` root:nexa 640, both private keys 600, no leftovers, nothing world-writable. WARN: data folders 755, 2 history lines |
| H6 disk | WARN: no encryption. Swap is zram (in memory, not on disk) |
| H7 boot | Jetson secure boot not fused; no bootloader password |
| H8 sandboxing | WARN ×3: UNSAFE |
| H9 logs | WARN: journal in memory. PASS: clock synchronised |
| H10 recovery | PASS: revocations file and local packages present |

## 9. Remediation steps for a node

1. `sudo bash harden.sh basics --apply`, which:
   - keeps the journal across reboots;
   - stops printing and rpcbind;
   - hardens SSH (no root login or X11, 3 tries, admins only), tested with `sshd -t` before reload;
   - makes data folders private;
   - turns on automatic Ubuntu security updates (no automatic reboot; NVIDIA L4T packages are not included).

   1b. Remove secrets from shell history.
2. `sudo bash harden.sh firewall --apply`, then check SSH and the chat, then `harden.sh firewall-confirm`.
   If you don't confirm, the firewall switches itself off after 5 minutes.
3. In a maintenance window, outside lessons: install the pending security updates with NVIDIA's L4T
   packages held, then reboot, and run `offline_check.sh` and `security_audit.sh`.
4. Run `install.sh <school>` (from part 2): the edge services move to `nexa-edge`, sandboxed. Then run
   `harden.sh tunnel --apply`: the core tunnel moves to `nexa-edge`. Both restore the previous setup by
   themselves if a service does not come back.
5. Re-run `security_audit.sh`, and record the result here.
