# NEXA-M5-009 evidence: Hutjena backup, recovery and restore validation (26–28 Dec 2026)

Node: Hutjena, Jetson Orin NX, JetPack 6.2.1 (L4T R36.4.3), Ubuntu 22.04.5. Core: DGX, `fdb8d4b` (eval gate PASS,
recall@5 95.8). Node code: `a789dee` (release `a789dee…`, after #237–#239).

## 1. Hand-made setup moved into the repo (26 Dec)

Read-only commands on the node (secret values masked on the node, never printed) produced:

| Found on the node | Now in the repo |
|---|---|
| v0 unit (`User=nexa`, `/opt/nexa-v0`, uvicorn on 8000) | `v1/edge/deploy/nexa-v0.service` |
| Ollama 0.32.0 and six `Environment=` settings | `models.json` (`ollama_version`), `ollama-nexa-edge.conf` |
| Models `llama3.1:8b-instruct-q5_K_M` `27fe1b0ab52c`, `…q4_K_M` `46e0c10c039e`, `nomic-embed-text` `0a109f422b47` | `models.json` (rebuild refuses another digest) |
| 148 Python packages of the chat (pip freeze) | `v0-requirements.lock` |
| v0 settings: DB host 127.0.0.1, images off, assertion mode, school id, revocations path; DB grants (all on `nexa_ai` only) | `rebuild.sh v0` |
| Tunnel: key `id_tunnel`, jump `ubuntu@` jump host, core `admin@` core | `rebuild.sh tunnel` |
| `index.html`, `requirements.txt`, `nexa_mysql_setup.sql` identical to `main` | — |

**Finding:** the chat's `main.py` (`d4524f8f8038`) was `84d2c81` (21 Dec), without the M5-007 fixes F-05 (PDF names
not guessable) and F-06 (ingest fails closed). Updated to `main` the same day: `c94890242c80`, `active`, HTTP 200.
The node profile now records the chat code hash, so such drift is visible at core.

## 2. Restore validation (`validate_restore.sh`, 26 Dec, after #237)

```
PASS service nexa / nexa-edge-gateway / nexa-edge-knowledge / nexa-core-tunnel / ollama / ufw /
     nexa-edge-admin.timer / mariadb                      active
PASS registry.db / outbox.sqlite / identity/identity.sqlite   ok
PASS package                    database ok, 496 sources match the manifest
PASS disk                       693.8 GB free
PASS curriculum answer          grounded 5 (status, citations)
PASS chat (v0) page             HTTP 200
PASS core through tunnel        ok
PASS outbox to core             sent (token accepted)
PASS security audit             0 FAIL, 5 WARN
PASS data boundaries            pass
RESULT known-good
```
The first run reported `FAIL package: manifest.sig missing`: the check looked for a file an installed package
never keeps (the signature is checked at install). Fixed in #237 to verify every source against the manifest,
as install does; a test now tampers with an installed package and sees it caught.

## 3. Configuration backup at core (`nexa profile --school hutjena`, 27 Dec 22:53 UTC = 28 Dec 08:53 PNG time)

Received at core with no secrets: network (manual, 10.10.50.11/24, gateway and DNS 10.10.50.1), firewall
(active, 5 rules; settings ADMIN 10.10.50.10, CHAT 10.10.50.0/24, LMS 10.10.50.10, read back from ufw),
SSH hardening lines, admin windows, 15 non-secret edge settings, 5 non-secret chat settings, three models
with digests, Ollama 0.32.0 and its settings, tunnel endpoints and 7 trusted host-key fingerprints,
versions (chat `c94890242c80`, code release, package 2), and enabled services. No token, key or password
appears; the core refuses a profile that carries one.

Found and fixed on the way:
- #238: the profile was never written: a field named `host_key_fingerprints` tripped the secret-name check,
  and the agent swallowed the error. Renamed `trusted_hosts`; failures are now logged; the test reads every
  source the node reads.
- #239: models and Ollama version were empty (the CLI has no `$HOME` as a root service): now read from
  Ollama's local API. Firewall settings were empty (hardened before `harden.env` existed): read back from ufw.

## 4. Not yet exercised live

- The full rebuild on replacement hardware (runbook section 5), including enrolment with a one-time code,
  a new tunnel key and the school key from Moodle: planned as drill O2. Each step is covered by tests.
- RTO figures in the runbook are estimates until the drill.
