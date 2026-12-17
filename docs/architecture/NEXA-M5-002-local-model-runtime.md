# NEXA-M5-002: Local Model Runtime & Offline Inference Profile

Status: **Submitted for review.**

- **Tested on the reference edge profile:** NEXA-M5-001 Tier M, Jetson Orin NX 16 GB, Hutjena, 16 Dec 2026. The offline check passed 15/15, along with the fallback hierarchy and the model switch and rollback ([evidence](evidence/m5-002-offline-hutjena-20261216.md)).
- **Capability matrix:** proposed, for approval.
Builds on: NEXA-M5-001 (school edge node), NEXA-M2-009 (edge knowledge cache), NEXA-ADR-0001 (model gateway, logical models).

## 1. Principle

A school node answers with what it has on site. NEXA services never name a model or a runtime. They ask the **model gateway** for a **logical model**, for example `nexa-chat-precise` or `nexa-embed-default`. The gateway's registry maps each logical model to a runtime, a concrete model and a **version**, and stamps that version on every answer trace.

So changing the model, the quantisation or the runtime is a configuration change on the node, not a code change. Because the gateway sits in between, the architecture stays model- and runtime-independent.

## 2. Offline capability matrix (proposed for approval)

"Offline" means the school has no internet and cannot reach core NEXA. Everything below runs on the node alone.

| Capability | Who | Service on the node | Offline behaviour | Approval |
|---|---|---|---|---|
| Curriculum answer with citations | Student, teacher | Edge knowledge | Full: local retrieval over the school package, local answer model, citations | Approved in M2-009 (edge); confirm for M5 |
| Repeated questions | All | Edge knowledge | Full: answered instantly from the answer cache (per package version, role and question) | Approved in M2-009 |
| Off-curriculum question | All | Edge knowledge | Labelled general answer from the local model, never presented as curriculum | Proposed |
| Teacher-only material | Teacher | Edge knowledge | Full: served to teacher roles only | Approved in M2-009 |
| Chat with uploads, reply, memory, history | All | v0 (interim) | Full: the uploaded file is read on the node; history is in the node's database | Proposed |
| Maths worked and checked | All | v0 (sympy) | Full: computed, not generated | Proposed |
| Lesson plan, questions, PDF export | Teacher | v0 | Full: asks for its details, then writes | Proposed (teaching policy 1.0.0/1.1.0 conditions apply) |
| Safety guardrails | All | Widget and services | Full: no network needed | Required, not optional |
| Web search, reading a web page | All | v0 | **Not available**: the user is told, and nothing hangs | Not offered offline |
| Image generation | All | — | **Not available on a node** (no memory beside the answer model) | Not offered on nodes |
| M4 education agents | — | Core only | **Not on nodes**: evaluation-only under the 12 Dec decision | Not offered |
| Content sync, LMS events | System | Edge sync, LMS plugin | Queued: packages and events catch up when a link or USB bundle arrives | Approved in M2-009 |

## 3. Runtime options

| Runtime | Devices | Use | Status |
|---|---|---|---|
| **Ollama** | Jetson (CUDA), x86 with an NVIDIA GPU, CPU | Reference runtime for Tier S and M: one service, pulls and pins models, serves chat and embeddings | **Reference** (Pomnsoe, Hutjena) |
| vLLM | x86 with an NVIDIA GPU of 16 GB or more | Tier L: higher throughput with many classes at once | Gateway backend exists (`vllm`); not validated on a node |
| NVIDIA NIM | x86 or DGX | Core, or Tier L with NIM containers | Gateway backend exists (`nim`); core only |
| llama.cpp server or TensorRT-LLM | Jetson, x86 | Possible faster Jetson runtimes | Not built. Each reaches the gateway through its OpenAI-compatible API, so adding one is a backend entry plus the section 7 tests |

## 4. Model limits and performance targets (Tier M reference)

| Item | Reference | Limit or target | Measured on Hutjena (14 Dec 2026) |
|---|---|---|---|
| Answer model | `llama3.1:8b-instruct-q5_K_M` (logical `nexa-chat-precise`) | At most 8B parameters at q4–q5 on 16 GB; on Tier S (8 GB), 3–4B or 8B q4 with a 2,048-token context | 5.7 GB on disk |
| Embedding model | `nomic-embed-text` (`nexa-embed-default`) | Must pass the package probe check (M2-009) | 0.27 GB |
| Context | 4,096 tokens (Ollama lean settings) | Prompt plus answer must fit | NEXA prompts about 1,600–2,700 tokens |
| Single answer, idle node | — | **45 s or less** | 40 s |
| Reading the passage / writing | — | — | 419 tokens/s / 11.2 tokens/s |
| Class of 30 at once | — | **All answered; 9 in 10 within 4 minutes** | 30/30; 9 in 10 within 185 s |
| 100 over a lesson, 30 % repeats | — | **All answered; 9 in 10 within 3 minutes** | 100/100; 9 in 10 within 148 s |
| Accuracy under load | M2-008 live suite on the DGX: 77.6 % | **Within 5 points of the core** | 83–90 % |
| Memory | 16 GB shared | **No out-of-memory kill; at least 1 GB free at peak**; no desktop session on a node | 1.5 GB free at peak (desktop running) |
| Temperature and power | 40 W mode | No throttling below the chosen mode | Peak 64 °C, 28.6 W |

## 5. Fallback hierarchy

Each answer request goes down this list and stops at the first step that answers:

1. **Answer cache.** The same question, role and package version was answered before: served instantly. This works with no model at all.
2. **Core NEXA** (only with `NEXA_EDGE_ANSWER_ROUTE=core_first` and a link). The core's larger model writes the answer from the node's own retrieved passages, within 25 s. Otherwise the request falls through.
3. **Local answer model** through the gateway, in a fair queue. If the model restarts, queued answers wait up to 120 s for it.
4. **Passages only.** No model can answer: the controlled `generation_unavailable` reply, with the retrieved curriculum passages and their citations, so the student still gets the source text.
   - If the embedding model is down too, a node waits at most `NEXA_EDGE_EMBED_WAIT_S` (20 s), then finds the passages by keyword search.
   - This answer is never cached.
   - Measured on Hutjena: 5 passages in 20.0 s with Ollama stopped.
5. **No evidence.** Nothing relevant is in the package: a clear "not in your curriculum" reply, or a general answer labelled as such where allowed.

Capabilities that need the internet (web search, web pages) are not in the hierarchy: offline they reply that the feature needs a connection.

## 6. Model versioning and update rules

1. **Models are named by logical name and version.** Each node's registry entry records runtime, concrete model and version string, and the version is stamped on every trace. The concrete model is pinned by its Ollama digest in the node record.
2. **The core approves models; nodes never choose their own.** A model reaches a node only after it passes on the core:
   - the M2-008 live suite, within 5 points of the current model;
   - the M4-009 safety and role-boundary checks;
   - the section 7 tests on a reference node.
3. **Distribution matches the network.** With a link, the node pulls the approved model by name and checks the digest. With no link, the model files arrive as a bundle with the package (USB or scp) and are imported. Either way the digest must match the approved record.
4. **Switch by configuration, keep the previous model.** The new model is installed beside the current one. The gateway's registry is pointed at it (`NEXA_MODEL_CONFIG`) and the gateway restarted. The previous model stays on disk until the next approval, so rollback is the same switch in reverse.
5. **An embedding model change is a package change.** A new embedding model means re-embedding: the package probe check decides whether the node re-embeds or refuses (M2-009). It is never switched alone.
6. **Every switch is recorded** on the node and reported (counts only): old and new version, time, and result of the post-switch check.

## 7. Tests on the reference edge profile

Tools:
- `v1/edge/deploy/offline_check.sh`, run as root on the node, out of hours. It cuts the internet with a firewall rule that keeps the school network and SSH open and removes itself after 30 minutes. It undoes everything at the end.
- `v1/tools/edge_offline_check.py`, called by the script.

| Test | What it shows | Pass |
|---|---|---|
| 1. Capability matrix, offline | Each capability in section 2 asked once, as a student or teacher would (E1–E5 edge, V1–V10 v0) | Every "Full" capability works; every "Not available" one replies and does not hang |
| 2. Fallback hierarchy | Answer cache; then Ollama stopped: a new question gets passages only, a repeated question gets the cached answer; v0 with no model; Ollama restarted | Each step answers as in section 5 |
| 3. Model switch and rollback | `nexa-chat-precise` switched from q5 to q4 by configuration only, an answer on q4, then rolled back | The gateway reports the new version, then the old one, and both answer |
| 4. Performance | M5-001 Hutjena load test | Section 4 targets |

Results: [m5-002 evidence](evidence/m5-002-offline-hutjena-20261216.md). The first two runs found eight defects, all fixed in code before run 3 (evidence, section 4).

## 8. Acceptance (NEXA-M5-002)

| Criterion | Status |
|---|---|
| Approved offline capability matrix | Proposed (section 2); needs the approver |
| Performance targets | Set and measured (section 4) |
| Fallback hierarchy | Defined (section 5). Tested on Hutjena: cache, passages-only in 20 s with Ollama stopped, recovery |
| Deployment and update rules | Defined (section 6). Tested on Hutjena: model switched q5 → q4 → q5 by configuration, with the version reported at each step |
| Tested on the reference edge profile | **Done:** 15/15 offline on Hutjena, 16 Dec 2026 |
