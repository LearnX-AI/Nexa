# NEXA-M5-008: Edge monitoring, remote administration and update control

Status: **complete**. Verified at Hutjena on 26 Dec 2026: fleet view, a remote audit, a refused update, a signed
update and a signed rollback. Evidence: `evidence/m5-008-operations-hutjena-20261226.md`.

Builds on:
- M5-004: the outbox, which delivers each record exactly once, including after time offline;
- M5-003: signed curriculum packages with rollback;
- M5-006: the data-flow matrix (flows E9, E10, C5, C6);
- M5-007: the `nexa-edge` account, sandboxing and the security audit.

## 1. What operators can see

Every 15 minutes, each node sends a **health record** to core through the outbox. A report made while offline
arrives later, once.

| Field | What it says |
|---|---|
| `services` | `nexa`, `nexa-edge-gateway`, `nexa-edge-knowledge`, `nexa-core-tunnel`, `ollama`, `ufw`: active or not |
| `link` | Whether the last contact with core succeeded, and when |
| `disk`, `memory`, `load`, `temperature_c`, `uptime_s` | Capacity and condition of the node |
| `models` | Installed models (name, digest, size) and the ones loaded |
| `package` | Curriculum package serving now and the previous one; sources, chunks, core index; store size |
| `sync` | Last package sync event |
| `outbox` | Backlog per stream, rejected count, oldest pending, last acknowledged |
| `versions` | Code release and fingerprint (`RELEASE.json`), chat version hash, OS, kernel |
| `node_state` | From the root agent: pending security updates, reboot needed, last security-audit counts and failing checks |

**No learner content.** The record carries states, versions, sizes and counts only. It never reads chats,
questions, uploads, remembered terms, users or identities. A test plants learner data beside the node and checks
that none of it reaches the record. The core inbox keeps only these keys and refuses any health record that
contains an email address (registry flow E9).

**The fleet view at core:** `edge.cli fleet`, or `GET /v1/edge/fleet` (admins; a school admin sees only their
school). Each node shows one of these states:

| State | When |
|---|---|
| `ok` | Reported within 45 minutes, no problems |
| `attention` | A service down, under 5 GB free, backlog over 500 or rejected records, an audit FAIL, security updates pending, or a reboot needed |
| `stale` | No report for more than 45 minutes (three missed) |
| `offline` | No report for more than a day |

Each row also shows the code, chat and package versions, free disk and the backlog. `--json --details` gives
the full records.

On the node itself: `edge.cli health` shows the record that would be sent, and `GET /v1/edge/health` (admins)
returns it.

## 2. Remote administration: signed, allowlisted, pulled

- **Nothing reaches into a node.** Nodes accept no incoming administration; the firewall (M5-007) allows none.
  Every 2 minutes, the node's knowledge service pulls the commands waiting at core for its school.
- **Commands are signed at core** with an operator's SSH key (`ssh-keygen -Y sign`, namespace `nexa-admin`). The
  approved operators' **public** keys are in `v1/edge/deploy/admin_signers`, reviewed like any code change, and
  installed as `/etc/nexa-edge/admin_signers`, owned by root.
- **A root agent runs them** (`nexa-edge-admin.timer`, every 2 minutes). Running a command needs root (installing
  code, restarting services), but the agent runs nothing except the allowlist below, and only if:
  1. the signature verifies against an approved operator key, so a compromised NEXA service can place a file
     in the inbox but cannot sign one;
  2. the command is for this school and this node (or all of the school's nodes);
  3. it is inside its validity time (at most 7 days);
  4. it has not been run before, which the agent's root-only ledger records;
  5. the action is on the allowlist, with valid arguments;
  6. a disruptive action falls in the maintenance window, or the command is marked `--emergency`.

| Action | Disruptive | What it does |
|---|---|---|
| `collect_state` | no | Refresh OS-update, reboot and audit state now |
| `run_audit` | no | `security_audit.sh --summary`: counts and failing check IDs |
| `run_boundary_check` | no | `data_boundary_check.sh`: PASS/FAIL lines |
| `restart_service` | yes | Restart `nexa`, `nexa-edge-gateway`, `nexa-edge-knowledge`, `nexa-core-tunnel` or `ollama` |
| `update_code` | yes | Install a signed release (section 3) |
| `rollback_code` | yes | Reinstall the previous code |
| `rollback_package` | yes | Serve the previous curriculum package |
| `reboot` | yes | Reboot in 90 seconds |

**Maintenance windows:** set in `/etc/nexa-edge/admin.json`, in school local time. The default is
`Mon-Fri 18:00-06:00` and `Sat-Sun 00:00-24:00`, so lessons are never interrupted unless an operator marks a
command as an emergency.

**Audit trail:** every command, whether it ran, failed or was refused, is recorded in two places:
- on the node, in `/var/log/nexa-edge-admin.jsonl` (root-only): who signed it, who issued it, the action, its
  arguments, the result and the time taken;
- at core, through the outbox (stream `admin`, kind `admin_result`, flow E10). `edge.cli admin results` lists them.

## 3. Updates: signed, checked, reversible

| Update | How it is controlled | How it is reversed |
|---|---|---|
| **Code** (`v1`) | `edge.cli release build --commit <sha> --key <operator key>` at core: a tar of `v1` at that commit, with a manifest (commit, sha256, size) signed in namespace `nexa-release`. The node installs it only for a signed `update_code` command, and only if the manifest signature and the bundle's sha256 verify. The bundle may not contain absolute paths, `..`, links or devices. | `install.sh` keeps the code it replaces in `/opt/nexa-edge/app/prev`. If the install fails, or the services are not healthy afterwards, the agent reinstalls the previous code by itself. `rollback_code` does the same on request. |
| **Curriculum** | Signed packages (M5-003) | The previous package is kept; `rollback_package` |
| **Models** | Names, digests and sizes reported in every health record, so a change is visible | Changing a model is an installer step with its own evidence (eval gate); not a remote action |
| **OS** | Automatic Ubuntu security updates, with NVIDIA L4T packages excluded (M5-007) | Reboot only in the window (`reboot`) |

Each install writes `RELEASE.json`: the release, a fingerprint of the code and the time. The health record carries
it, so the fleet view shows which code each node runs.

## 4. Operator procedures

**Once per operator: create a signing key on the DGX.** Use a passphrase; the key never leaves the DGX:
```bash
ssh-keygen -t ed25519 -C "<name>@nexa-ops" -f ~/.ssh/nexa_admin
```
Add the public key to `v1/edge/deploy/admin_signers` by PR, in this form:
```
<name>@nexa namespaces="nexa-admin,nexa-release" ssh-ed25519 AAAA...
```
After the next install, nodes accept that operator's signatures.

**Day to day, at core:**
```bash
E() { (set -a; . <(sudo cat /etc/nexa/knowledge.env); set +a; cd ~/Nexa/Nexa && /home/admin/Nexa/venv-v1/bin/python -m v1.edge.cli "$@"); }
E fleet                                                               # health and versions of every node
E admin actions                                                       # what can be done
E admin issue --school hutjena --do run_audit --key ~/.ssh/nexa_admin  # runs within about 4 minutes
E admin results --school hutjena
E release build --commit origin/main --key ~/.ssh/nexa_admin          # then:
E admin issue --school hutjena --do update_code --arg release=<release> --key ~/.ssh/nexa_admin
```

## 5. Threats addressed

- **A compromised NEXA service gives itself root through the agent.** Blocked: the service cannot sign commands
  or releases, and the signers file and the agent's code and ledger belong to root.
- **A stolen or replayed command.** Blocked: commands are bound to one school and node, expire, and run once.
- **A tampered release.** Blocked: the signature covers the manifest, and the manifest's sha256 covers the bundle.
  An admin signature cannot be replayed as a release signature, because the namespaces differ.
- **An update breaks a school during lessons.** Prevented: disruptive actions run only in the maintenance window,
  and a failed install rolls back by itself.
- **An operator's key is lost.** Remove it from `admin_signers` (PR, then install), and issue a new one. Commands
  already issued with the lost key expire within 7 days at most.

## 6. Open items

- Two-person approval for emergency commands; for now a single signed command suffices.
- History of health records at core, beyond the latest per node, with a 90-day retention (proposed under M5-006).
