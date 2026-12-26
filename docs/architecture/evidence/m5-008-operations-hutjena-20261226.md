# NEXA-M5-008 evidence: monitoring, signed administration and reversible updates (Hutjena, 26 Dec 2026)

- **Core:** DGX at `3074760` (eval gate `7f9caa9eb2e8b710`).
- **Node:** Hutjena, Jetson Orin NX, installed as release `3074760b9922`.
- **Operator key:** `sehan@nexa`, ED25519, `SHA256:pVRp0fVg2aoEV23DCb6rqiezpUtz8UQSBNdItQwMEIs`. The private key has a
  passphrase and stays on the DGX.

## 1. Health and version state, without learner content

`edge.cli fleet` at core:

```
STATE     SCHOOL     NODE           LAST  CODE       CHAT         PKG  DISK   BACKLOG PROBLEMS
ok        hutjena    tegra-ubuntu   1m    3074760b99 d4524f8f8038 v2   693.6G 0       -
```

The record holds service states, link, disk, models, package, sync, outbox backlog and versions, plus the agent's
OS-update and audit state. It holds no chats, questions, uploads, users or identities. The tests plant learner data
on the node and check that none of it appears; the core inbox refuses any health record that contains an email
address (M5-006 flow E9).

## 2. Signed commands, end to end

`edge.cli admin results --school hutjena`:

| Time (UTC) | Command | Status | Detail |
|---|---|---|---|
| 05:57:32 | `run_audit` | ok | 0 FAIL, 5 WARN, in 9.4 s |
| 06:06:38 | `update_code` (release not built yet) | **failed** | release manifest not downloaded yet; nothing installed |
| 06:11:09 | `update_code 5a79a46a8db7` | ok | signed release (4.1 MB, sha256 `3809c52d…`) verified, installed, services healthy |
| 07:08:58 | `update_code 5a79a46a8db7` (again) | ok | same code: no change; previous code kept |
| 07:11:42 | `rollback_code` | ok | previous code (`3074760b9922`) reinstalled, services healthy |

The node's own log, `/var/log/nexa-edge-admin.jsonl` (root-only), records each command twice, as `started` and as
its result, with `signer: sehan@nexa`, the issuer and the time taken. For example:

```
{"action": "run_audit", ..., "signer": "sehan@nexa", "status": "started"}
{"action": "run_audit", "detail": "0 FAIL, 5 WARN", "duration_s": 9.4, ..., "signer": "sehan@nexa", ...}
```

Each command went from core to the node, was run by the agent and was reported back, within about 5 to 8 minutes
(two 2-minute polls, plus the outbox).

## 3. Reversible

After the rollback, the fleet view shows Hutjena back on the release it started on:

```
ok        hutjena    tegra-ubuntu   3m    3074760b99 d4524f8f8038 v2   693.8G 0       -
```

The edge services restarted under the sandbox at each install, and the chat (`nexa`) kept running throughout.

## 4. Refusals, covered by tests

`v1/tests/test_edge_admin_m5_008.py` uses real `ssh-keygen` signatures. The agent refuses:
- a tampered command;
- a command signed by an unknown key;
- a replayed command;
- an expired command;
- a command for another school or node;
- an action off the allowlist;
- a disruptive command outside the maintenance window, unless marked emergency;
- a release signature replayed across namespaces;
- a tampered bundle;
- an unsafe tar path;
- a rollback to code that has no admin agent.

A failed install rolls back automatically.

## 5. Fixed along the way

PR #234:
- `edge.cli release build` now matches the runbook;
- `admin results` shows the telling line (for example "services healthy") instead of the installer's first line;
- a race in the test fixtures is removed: the background loop no longer runs in node tests.
