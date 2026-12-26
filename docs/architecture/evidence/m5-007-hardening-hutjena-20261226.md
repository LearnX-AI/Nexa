# NEXA-M5-007 evidence: Hutjena school node hardened (26 Dec 2026)

Node: Jetson Orin NX, Ubuntu 22.04.5, L4T kernel 5.15.148-tegra. Audit: `v1/edge/deploy/security_audit.sh`.

## Before and after

| Run | FAIL | WARN | Notes |
|---|---|---|---|
| Before (08:35) | 6 | 14 | No firewall; services as `nvidia` (sudo); root SSH login; 521 updates; logs in memory |
| After `harden.sh basics` + firewall (09:54) | 4 | 5 | Firewall confirmed after a new SSH login and a chat answer ("Lae", Teacher mode) |
| After part 2 + ownership fixes (11:17) | 1 | 3 | Remaining FAIL: H1.2 (update backlog) |
| After 539 security updates, reboot, `447b837` installed (13:56) | **0** | **5** | All six services active after reboot; offline check passed (grounded answer with the internet cut). WARNs: SSH passwords (F-12), disk encryption (F-07), interim v0 chat not sandboxed, 2 data files readable (H5.7, made private by hand), 91 non-security updates |

Final summary (11:17):

```
PASS H2.4   service nexa / nexa-edge-gateway / nexa-edge-knowledge / nexa-core-tunnel run without login or sudo
PASS H2.5   system folders and kernel modules belong to root
PASS H3.1   root login over SSH disabled          PASS H3.6   SSH limited to: allowusers=nvidia
PASS H4.1   ufw active: 5 allow rules, default deny (incoming)
PASS H5.1   /etc/nexa-edge/edge.env root:nexa-edge 640; /etc/nexa-v0/v0.env root:nexa 640
PASS H5.7   data files readable only by their service
PASS H8.1   nexa-edge-gateway / nexa-edge-knowledge exposure: OK (were UNSAFE)
PASS H9.1   journal is persistent
FAIL H1.2   521 security updates pending          WARN H3.2 password login; H6.1 no disk encryption; H8.1 v0 chat UNSAFE
RESULT 1 FAIL, 3 WARN
```

## What was done

| Finding | Action | Verified by |
|---|---|---|
| F-03 firewall | ufw: SSH from the admin source and the tailnet, chat from the LAN, knowledge from the LMS server; printing (snap) and rpcbind off | H4.1 PASS; new SSH login and chat answer before confirming |
| F-11 SSH | No root login, no X11, `MaxAuthTries 3`, `AllowUsers nvidia` (tested with `sshd -t`) | H3.1–H3.6 |
| F-13 logs | Persistent journal, capped at 500 MB | H9.1 |
| F-10 updates | Automatic Ubuntu security updates on (no automatic reboot; L4T packages not included) | H1.3 |
| F-14 data folders | `/var/lib/nexa-edge` and `identity` 711, uploads 750, data files private | H5.2, H5.7 |
| F-15 history | 2 secret-looking lines removed | H5.4 |
| F-16 system folders | `/etc`, `/usr`, `/usr/sbin`, `/usr/lib`, `/usr/local` and 1,527 kernel modules back to root | H2.5 |
| F-19 `/boot` | Kernel and boot settings back to root | H2.5 (checks inside `/boot`) |
| F-17 supplier kit | `/opt/twsetup` root-owned; one-time `twInit` disabled | manual |
| F-01 accounts | `nexa-edge` system account (no login, no sudo); code and venv root-owned; tunnel key in `/etc/nexa-edge/tunnel` (root:nexa-edge 640); old key copy removed from the admin home | H2.4 ×3 |
| F-02 sandboxing | Drop-in for the edge services (no fallback needed); sandboxed tunnel unit | H8.1 OK ×2 |
| F-20 identity events | Core redeployed to `d8f439f` (eval gate 1c82f9337de49590); 9 rejected events requeued | outbox: identity acked 10, rejected 0 |

The tunnel (`127.0.0.1:18103`) and store-and-forward kept working after the move: the core answered through the
tunnel, and the reports, sync and probe streams were all acknowledged.

## Security update backlog (F-10, F-21)

- The daily apt timers were off in the Jetson image (F-21), so automatic updates would never have run.
  They were enabled, and `harden.sh` now enables them on every node.
- `unattended-upgrade` spent many minutes computing a 521-package set at full CPU. Instead, the 539 Ubuntu
  security updates were installed directly from `jammy-security` only (`apt-get upgrade` with that one
  source list, keeping existing settings), with all 49 NVIDIA L4T packages held.
- Rebooted at 12:14. All services came back. `offline_check.sh` passed. The audit showed 0 FAIL.

## Open (tracked in the findings register)

- **F-12:** install admin SSH keys, then `KEYS_ONLY=yes harden.sh basics --apply`.
- **F-07:** disk encryption on the next build.
- **F-08:** Jetson secure boot, a decision with the supplier.
- **F-09:** encryption of the LMS Dropbox backups.
- **F-04:** token lifetime.
- **F-18:** DGX `authorized_keys` mode.
- **The interim v0 chat** is not sandboxed until it is replaced.
