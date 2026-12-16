# NEXA-M5-001: School Edge Node Architecture & Hardware Profile

Status: **Draft for review.** Measured on one device so far: the Pomnsoe Jetson Orin NX 16 GB (M2-009, 16 Nov 2026). The Sogeri x86 node is being profiled. The Jetson Orin Nano Super has not been tested.
Milestone: M5 (authorised evaluation environments only: the approver's decision of 12 Dec 2026, item 6)
Builds on: NEXA-M2-009 (school edge knowledge cache, the software this node runs), NEXA-M1-001 (service boundaries), NEXA-M1-008 (environments), ADR-0007 (NEXA Mini)
Principle: **central improvement, local delivery.** The core (DGX) ingests, governs, evaluates and builds packages. The school node serves them and needs no connection to work.

## 1. What a school edge node is

A school edge node is one computer at the school, on the same network as the school's LMS (Moodle) server. It answers students' and teachers' questions from that school's approved curriculum package, with a local language model. It keeps answering when the internet or the core is unreachable.

The node runs the **same NEXA v1 code as the core**: the knowledge service in edge mode, the model gateway, and Ollama. Nothing in NEXA is specific to one device. The hardware choice is a question of capacity, power, cost and supply, not of software (section 6).

```mermaid
flowchart LR
  subgraph School["School site (LAN)"]
    U[Students and teachers<br/>browsers on the school network] --> LMS[School LMS server<br/>Moodle + NEXA widget]
    LMS -- questions, role --> KN
    subgraph Node["NEXA school edge node"]
      KN[nexa-edge-knowledge :8103<br/>retrieval, grounding, citations,<br/>answer cache, access rules, sync]
      GW[nexa-edge-gateway :8100 local<br/>model gateway, queue]
      OL[Ollama :11434 local<br/>answer model + embedding model]
      PK[(Package store<br/>current + previous version)]
      KN --> GW --> OL
      KN --> PK
    end
  end
  subgraph Core["Core NEXA - DGX"]
    BUILD[Per-school package build<br/>signed full and delta]
    ANS[Large-model answers]
    REP[Counts-only reports]
  end
  KN -- pull every 30 min, when reachable --> BUILD
  USB[USB or scp bundle] -. no link .-> PK
  KN -. core_first answers, question + role only .-> ANS
  KN -. counts only .-> REP
```

## 2. Service map

| Service | Listens on | Does | Holds | Restart | Needs the core? |
|---|---|---|---|---|---|
| `nexa-edge-knowledge` (v1/knowledge, `NEXA_EDGE_MODE=true`) | 0.0.0.0:8103 (school LAN only) | Hybrid retrieval over the package, grounded answers with citations, access rules (teacher-only material), answer cache, LMS pass-through, package sync every 30 min, counts-only reports | Package store (`current`, `previous`), registry SQLite, sync log | `Restart=always`, 3 s | No. Only sync and the optional `core_first` answers use it, and both fall back to serving what is installed |
| `nexa-edge-gateway` (v1/model_gateway) | 127.0.0.1:8100 | Fair generation queue (`NEXA_GENERATION_CONCURRENCY`), timeouts, waits out a short Ollama restart | Nothing persistent | `Restart=always`, 3 s | No |
| Ollama | 127.0.0.1:11434 | Answer model (`llama3.1:8b` q5_K_M on the Orin NX), question embedding (`nomic-embed-text`) | Model files (about 6 GB) | Ollama's own unit, plus NEXA's memory settings drop-in | No |
| School LMS server (separate machine) | School LAN | Moodle, the NEXA widget, the LMS-sync plugin outbox | Learner accounts, LMS content | School's own | The plugin replays queued events when the core is reachable |
| v0 `nexa.service` (interim, for the LMS chat widget) | 0.0.0.0:8000 | The LMS chat widget: chat, uploads, reply, history, lesson plans. Runs as its own `nexa` account from `/opt/nexa-v0`, with package versions pinned to the core's | National curriculum PDFs and the school's LMS material in a local index; chat history in a local MariaDB | `Restart=always`, 5 s | No |
| MariaDB (with v0) | 127.0.0.1:3306 | v0 chat history | Learner chat history: stays on the node | Distribution unit | No |

**Interim v0.** The LMS chat widget speaks only v0's API. Until the widget talks to the edge node, a node that serves an LMS widget also runs v0, as Pomnsoe and Hutjena do. This follows the M2-010 decision to retire v0 once the widget has an edge-node path.
- **Images:** v0's image generation is not installed on a node; it would not fit beside the answer model in 16 GB.
- **Learner data:** history and uploads never leave the node.
- **Shared model:** v0 and the edge node share Ollama and the answer model, so a node's answers-a-minute (section 3) covers both together.

What never runs on a school node: document ingestion, OCR, index builds, evaluation, package building, restricted (assessment-key) material, and any other school's content (M2-009 sections 2 and 6).

**Data on the node.** These stay at the school:
- that school's curriculum package;
- teacher-only material, served to teacher roles only;
- the answer cache, which is in memory and lost on restart;
- logs.

Learner identities, questions and history live on the node and the school's LMS only. A `core_first` request carries the question and the asker's role, never the learner's identity. Reports are counts only.

## 3. Sizing assumptions

The figures in this section are from the Pomnsoe Jetson Orin NX 16 GB, `llama3.1:8b-instruct-q5_K_M`, package of 59 sources and 1,135 chunks ([M2-009 load evidence](../knowledge/evidence/m2-009-load-jetson-20261116.md)).

| Quantity | Measured or derived | Used for sizing |
|---|---|---|
| Answer generation rate | 5–7 answers a minute (Orin NX, any power mode) | The binding limit on every device |
| Class of 30 asking at once | 30/30 answered, median 104 s, max 253 s (queue settings) | Tier M target |
| 100 students over a lesson (5 min arrival, 30 % repeats) | 100/100 answered, median 82 s, p90 134 s (queue + lean settings) | Tier M target |
| 100 distinct questions at the same moment | Exceeds one Orin NX (82/100 within the 10-minute queue limit) | Needs Tier L, or `core_first` |
| Repeated questions | 35 of 100 answered instantly from the cache in the realistic run | Planning assumes 30 % repeats |
| Memory | 16 GB was not enough for a 100-question burst until the lean Ollama settings: flash attention, q8_0 KV cache, 4,096-token context. After the lean run, 0.9 GB was free | 8 GB devices need a smaller model or context (section 5) |
| Retrieval cost | 0.7 ms vector, 2.4 ms full text (x86); a few times slower on Jetson | Negligible against generation |
| Package size | 1,801 chunks from 71 sources: 5.2 MB download, 12.8 MB installed; delta for 2 sources 0.11 MB | Storage and bandwidth are not the constraint |
| Model files | Answer model about 5.7 GB (8B q5_K_M), embedding model about 0.3 GB | Storage floor |
| Accuracy under load | 72–84 % correct, against 77.6 % for the M2-008 live suite on the DGX | Load does not lower answer quality |

**Second device (Hutjena, 14 Dec 2026).** The same test on a second Orin NX 16 GB, with v0 and the desktop also running, gave matching results ([evidence](evidence/m5-001-load-hutjena-20261214.md)):
- **30 at once:** 30/30 answered, median 125 s;
- **100 over 5 minutes:** 100/100 answered, median 42 s, 9 in 10 within 148 s, 90 % correct;
- **peak:** 13.7 GB used, 64 °C, 28.6 W, and no out-of-memory kill.

Without the answer queue, 30 at once got only 18/30 and 100 at once 27/100.

**Planning rule.** A node is sized by how many answers a minute it writes. Students waiting is acceptable up to about 2 minutes for 9 in 10 questions. A school with *n* students who may ask in the same 5 minutes needs about *n* × 0.7 (non-repeated) ÷ 5 answers a minute.

## 4. Deployment tiers

| Tier | For | Reference hardware | Answer model | Expected capacity | Status |
|---|---|---|---|---|---|
| **S: small** | One class at a time, up to about 15 asking together; schools with limited power | Jetson Orin Nano Super 8 GB (candidate) | A 3–4B model, or 8B at q4 with a 2,048-token context, chosen by the validation in section 5 | To be measured | **Not validated** |
| **M: standard** | One class of 30 at once, or 100 students over a lesson | Jetson Orin NX 16 GB (Pomnsoe, Hutjena) | `llama3.1:8b` q5_K_M, lean settings, no desktop session | Measured on two devices (section 3) | **Validated** (M2-009; M5-001 at Hutjena) |
| **L: large** | Several classes at once, 100+ at the same moment | x86 with an NVIDIA GPU of at least 16 GB, or two Tier M nodes | `llama3.1:8b` or larger | To be measured | Not validated. The Sogeri node is the first x86 candidate |
| **Assisted (any tier)** | Schools with a dependable link | Any of the above | Local, with `NEXA_EDGE_ANSWER_ROUTE=core_first` | The core writes answers within 25 s when reachable; local is the fallback | Built (M2-009). Needs the core network path (M2-009 decision 1) |

## 5. Jetson Orin Nano Super: candidate, not final

| | Orin Nano Super (developer kit) | Orin NX 16 GB (Pomnsoe, measured) |
|---|---|---|
| Memory | 8 GB LPDDR5, shared by CPU and GPU, 102 GB/s | 16 GB, shared |
| AI performance | 67 TOPS (sparse) | 157 TOPS (Super mode) |
| CPU | 6-core Arm Cortex-A78AE, 1.7 GHz | 8-core Arm Cortex-A78AE |
| Power | 7–25 W, configurable | 10–40 W |
| Storage | microSD and NVMe on the carrier | NVMe |
| Price (developer kit) | USD 249 (list) | Higher |

Sources: [NVIDIA developer blog](https://developer.nvidia.com/blog/nvidia-jetson-orin-nano-developer-kit-gets-a-super-boost/), [NVIDIA user guide](https://docs.nvidia.com/jetson/orin-nano-devkit/user-guide/latest/), [CNX Software](https://www.cnx-software.com/2024/12/18/249-nvidia-jetson-orin-nano-super-developer-kit-targets-generative-ai-applications-at-the-edge/). The Orin NX column uses NVIDIA's published module figures. The Hutjena unit confirms the parts it can show:
- the device reports *NVIDIA Jetson Orin NX Engineering Reference Developer Kit Super*;
- 8 Cortex-A78AE cores at up to 1.98 GHz;
- 15 GB usable memory;
- a 40 W power mode;
- JetPack 6.2.1 (L4T R36.4.3).

**Why it is not final.**
- The Orin NX needed lean memory settings at 16 GB. The Nano Super has half that memory, shared by the OS, Ollama, the answer model, the embedding model, the KV cache and NEXA.
- An 8B q5 model (about 5.7 GB) leaves too little headroom on 8 GB.
- The Nano Super will therefore run a smaller model or quantisation. That changes answer quality, which has to be measured, not assumed.

**Validation it must pass before it can be the Tier S reference.** The same tools and packages as M2-009 are used, so results are comparable:

| Check | Pass |
|---|---|
| M2-008 live suite over the school package, offline | No fabricated citations; answer accuracy within 5 points of the Orin NX (0.879) |
| Class of 15 at once (`loadtest.sh`) | 15/15 answered, 9 in 10 within 2 minutes |
| Class of 30 over 5 minutes, 30 % repeats | 30/30 answered |
| Memory | No out-of-memory kill in any run; at least 0.5 GB available at peak |
| Power loss (section 7) | Back to answering with no manual step, within 5 minutes of power returning |
| Thermal | Full sustained load for 30 minutes at the school's room temperature with no throttling below the chosen power mode |
| Package install and model check | Same probe-vector check passes, or the node re-embeds, as on the Orin NX |

## 6. Hardware independence

| Layer | Depends on the device? | How independence is kept |
|---|---|---|
| NEXA services (Python, FastAPI, numpy, SQLite) | No | Pure Python, with wheels for x86_64 and aarch64 (numpy pinned to 2.2.6 for both). The same code runs on the core |
| Model runtime | Yes: Ollama builds for CUDA on Jetson (JetPack), CUDA on x86, or CPU | The node only talks to Ollama's HTTP API. Any device Ollama supports can serve |
| Embedding numerics | Can differ between Ollama versions and devices | The package carries probe vectors. Above 0.999 cosine the core's vectors are used; between 0.8 and 0.999 the node re-embeds locally (found on Pomnsoe: 0.90); below 0.8 the package is refused |
| OS | Ubuntu 22.04/24.04 (x86) or JetPack/L4T Ubuntu (Jetson) | systemd units and `install.sh` are the same on both |
| Packages | No | Signed per school, device-neutral SQLite + float16 vectors |

A new device class is accepted by passing the section 5 checks with its own figures, not by code changes.

## 7. Power, restart and environment

Remote schools have unreliable grid power, heat, dust and humidity, and sometimes solar power. The node is designed to come back on its own.

| Event | Required behaviour | How it is met | To verify on each device |
|---|---|---|---|
| Power cut, then power returns | Node boots and serves with no one present | Auto power-on after AC loss: a BIOS setting on x86, the default on Jetson developer kits. Services are `enabled` with `Restart=always` | Pull the plug during a load test; time to first answer |
| Power cut during a package install | Old version keeps serving | Install builds beside the live version, then switches with one atomic write of `current` | Covered by tests; repeat on the device |
| Power cut during an answer | That question fails; the LMS shows an error and the student asks again | No learner state is lost: history is in the LMS | — |
| Ollama crashes or runs out of memory | Queued answers wait up to 120 s for it to return | `NEXA_GENERATION_OUTAGE_WAIT_S=120`, systemd restarts Ollama | Load test with a forced Ollama restart |
| Disk corruption after repeated power loss | Must not happen in normal use | NVMe with ext4 journaling. No microSD for the system or packages. UPS recommended | Inspect `fsck` and `dmesg` after the power tests |
| Heat (rooms often 30–35 °C) | No throttling below the chosen power mode | Ventilated, dust-filtered enclosure off the floor; Jetson power mode set to the measured one | 30-minute sustained load (section 5) |
| Theft and tampering | Node is not easily removed or opened | Locked cabinet with the network switch. Secrets are generated on the node and never copied off it | — |
| Long internet outage | Keeps serving; catches up when reconnected | Pull resumes; several versions behind gets a full package; USB import when there is no link | Covered by M2-009 tests |

**Field evidence (14 Dec 2026).**

| Site | Event | Finding |
|---|---|---|
| Pomnsoe | Mains power failure | The node and the school's LMS server went offline together (both last seen about 15 h earlier). Whether they return unattended is to be checked when power is restored |
| Pomnsoe | Power restored after the failure | Booted on 14 Dec with no shutdown recorded, and all services came up from their enabled units. On 16 Dec it was serving its package with v0 answering. Whether anyone switched it on by hand is to be confirmed; the planned unplug test at Hutjena settles unattended restart |
| Sogeri | Three boots in 8 days, none preceded by a shutdown | Unclean power loss is routine, not exceptional. A UPS is a requirement at sites like this, not an option |
| Hutjena | 25-minute classroom load test | Peak 64 °C junction, 28.6 W at the board input, no throttling, at 40 W mode (room temperature not recorded) |
| Sogeri | Node reachable, then unreachable, while running | The wired connection was DHCP-only with a static address added and no gateway. When DHCP fails, NetworkManager restarts the connection and the address drops. By 14 Dec the connection was on its 112th activation. Without a gateway, the node also could not answer anything outside its own subnet. Fixed on 14 Dec. **Requirement:** a node's address, gateway and DNS are set statically (`ipv4.method manual`). The installer now stops if there is no gateway and warns on DHCP (`v1/edge/deploy/install.sh`). Pomnsoe and Hutjena were already static |

**Power budget.**
- **Tier S and M (Jetson):** 15–40 W. A 12 V DC supply and a small UPS or solar battery give hours of operation. This is a reason to prefer Jetson at off-grid schools.
- **Tier L (x86 with GPU):** typically 150–400 W under load. It needs a grid supply and a larger UPS.

## 8. Minimum and recommended specification

| | Minimum (Tier S) | Recommended (Tier M) | Large (Tier L) |
|---|---|---|---|
| Compute | NVIDIA GPU with CUDA through Ollama, 8 GB unified or VRAM; 6 CPU cores | 16 GB unified (Orin NX 16 GB) or a 12 GB+ VRAM GPU; 8 cores | 16 GB+ VRAM GPU; 8+ cores |
| Memory | 8 GB (shared on Jetson) | 16 GB | 32 GB system RAM plus GPU VRAM |
| Storage | 128 GB NVMe | 256 GB NVMe | 512 GB NVMe |
| Network | 1 GbE to the LMS server; internet optional | 1 GbE; internet for 30-minute sync | 1 GbE; internet |
| Power | 25 W supply; UPS recommended | 40 W supply; UPS for 30 minutes or more | Grid supply; UPS sized to the GPU |
| OS | JetPack 6.x (Ubuntu 22.04) or Ubuntu 24.04 LTS | Same | Same |
| Management | SSH from the district or core over a private network (tailnet) | Same, plus remote power cycling (smart plug or UPS management) | Same |

## 9. Upgrade path

1. **Software first.** Package and model updates arrive from the core. Lean settings and queue tuning are configuration, not hardware.
2. **Offload.** With the core network path in place, `core_first` routing makes the core write answers when reachable. This raises any tier's capacity without new hardware.
3. **Scale up.** Move the NVMe drive and configuration from a Tier S device to a Tier M or L device. The package store and secrets move with it, and `install.sh` re-runs the service setup.
4. **Scale out.** Add a second node behind the LMS. This needs a small load balancer and a shared answer cache. Neither is built yet, so this step is a design to be done in M5.

## 10. Hardware decision criteria

A device is accepted for a tier only if it passes every **must**. Among devices that pass, the **scored** criteria decide.

| Criterion | Type | How it is assessed |
|---|---|---|
| Runs the reference stack unchanged (`install.sh`, Ollama, the package checks) | Must | Install on the device |
| Passes the section 5 checks at its tier's capacity | Must | M2-008 live suite, `loadtest.sh` |
| Returns to service after power loss with no manual step | Must | Section 7 test |
| NVMe storage; no microSD for the system | Must | Specification |
| OS security updates for at least 3 years | Must | Vendor support dates |
| No learner data leaves the school (the configuration audit passes) | Must | `/v1/edge/status`, configuration review |
| Answers a minute per watt | Scored | Load test ÷ measured power |
| Purchase and shipping cost to PNG, and local availability of spares | Scored | Quotes |
| Power draw and suitability for UPS or solar | Scored | Measured |
| Thermal behaviour at 35 °C | Scored | Section 7 test |
| Ease of field replacement (standard parts, re-imaging time) | Scored | Trial |

## 11. Sites for M5 validation

| Site | Device | Role in M5 | State |
|---|---|---|---|
| Pomnsoe | Jetson Orin NX 16 GB, `pomnsoe-nexa-server` (10.20.50.11) | Tier M reference; all M2-009 measurements | **Back after the power failure.** It booted at 06:20 UTC on 14 Dec, with no shutdown recorded before the boot. On 16 Dec all five services were active: Ollama, the edge gateway and knowledge service, v0 and MariaDB. It was serving pomnsoe package v3, v0 answered, and the network was static with its gateway |
| Hutjena | Jetson Orin NX 16 GB Super, `hutjena-nexa-server` (10.10.50.11), 1 TB NVMe, JetPack 6.2.1, 40 W, static network | Second Tier M site; first M5 deployment | **Deployed 14 Dec 2026.** Edge node serving hutjena v1 (71 sources, 1,801 chunks, re-embedded locally, probe 0.9006); grounded test answer with citations. v0 for the LMS widget: demo check all pass (upload, reply, memory, history, search, lesson-plan questions). Answer model `llama3.1:8b-instruct-q5_K_M`: reads 419 tokens/s, writes 11.2 tokens/s, 40 s for one 250-word answer over a 2,700-token passage. Up 103 days before the work, and still up on 16 Dec (105 days), with all five services active |
| Sogeri | Jetson (`tegra-ubuntu`, 10.30.50.11). `sogerinsoe-YL-ALU2F4L` (10.30.50.10) is Sogeri's **LMS server**, so NEXA is not installed there | Third site | **Not ready.** Booted after unclean power losses on 7, 12 and 14 Dec, with no shutdown recorded. Network configured as DHCP with no gateway, so it dropped off the network while running. **Fixed on 14 Dec:** static address and gateway. There has been no network gap since (watched every 5 s), and it has been up 2 days 5 h with no reboot. NEXA not yet installed |
| Orin Nano Super | Not yet obtained | Tier S candidate | Needs a unit for section 5 |

## 12. Acceptance (NEXA-M5-001)

| Criterion | Status | Where |
|---|---|---|
| Reference architecture documented | Drafted | Sections 1, 6 |
| Service map | Drafted | Section 2 |
| Sizing assumptions | Measured on two Orin NX 16 GB nodes (Pomnsoe, Hutjena) | Section 3 |
| Environmental constraints | Drafted, with field evidence from Pomnsoe and Sogeri; device power-loss tests pending | Section 7 |
| Hardware decision criteria | Drafted | Section 10 |
| Minimum and recommended specifications, deployment tiers, upgrade path | Drafted | Sections 4, 8, 9 |
| Jetson Orin Nano Super evaluated, not treated as final | Evaluation plan drafted; no unit tested | Section 5 |
| Reviewed | Pending | Approver and Educational Validation Group |

## 13. Open decisions

1. **Core network path for school nodes**, carried over from M2-009: a named Cloudflare tunnel, or a shared tailnet. This is needed for sync and `core_first`.
2. **The NEXA device for Sogeri**: an existing school machine, or a new Jetson. NEXA is not co-hosted on a school's LMS server: answer generation would compete with Moodle for the CPU.
3. **Obtaining an Orin Nano Super** for the section 5 validation.
4. **Retiring v0** on school nodes (M2-009 decision 4). This needs the LMS chat widget to talk to the edge node.
5. **https for the LMS widget.** The LMS is served over https and the node over http, so browsers block the widget. The node needs an https address, the same at every site.
