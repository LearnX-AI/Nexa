# NEXA-M5-002 evidence: offline check on the reference edge profile (Hutjena), 16 Dec 2026

**Node:**
- Jetson Orin NX 16 GB Super, 40 W mode (NEXA-M5-001 Tier M);
- edge node serving hutjena package v1;
- v0 for the LMS widget, with `NEXA_IMAGES=off`.

**Models present:**
- `llama3.1:8b-instruct-q5_K_M` (the answer model, `nexa-chat-precise`);
- `llama3.1:8b-instruct-q4_K_M` (kept for the switch test);
- `nomic-embed-text`.

**Tool:** `v1/edge/deploy/offline_check.sh` with `v1/tools/edge_offline_check.py`.
- The node's internet was cut with a firewall rule, and the school network stayed open.
- GitHub was unreachable during every run.
- The rule was removed at the end of each run.

The check ran three times. The first two runs found defects, which were fixed in code before the next run (section 4).

## 1. Offline capability matrix (run 3, 07:17–07:21 UTC)

| ID | Capability | Result | Time | What the user saw |
|---|---|---|---|---|
| E1 | Curriculum answer with citations (edge) | pass | 22.3 s | grounded, citing the PCR lesson |
| E2 | Repeated question from the answer cache | pass | 0.0 s | the same grounded answer |
| E3 | Off-curriculum question, labelled | pass | 12.8 s | general: "Romeo and Juliet was written by William Shakespeare" |
| E4 | Teacher question | pass | 21.8 s | grounded starter activity |
| E5 | Package and model state reported | pass | — | package 1, embedding fingerprint |
| V1 | Upload a document and ask about it | pass | 13.1 s | the date and items from the file |
| V2 | Reply to a previous answer | pass | 5.1 s | a shorter answer |
| V3 | Conversation memory | pass | 0.0 s | the previous question, quoted |
| V4 | Chat history in the node's database | pass | — | 6 messages |
| V5 | Curriculum explanation | pass | 28.4 s | Darwin and Lamarck compared |
| V6 | Maths, worked and checked | pass | 44.5 s | worked solution, x = 3 and x = ½ |
| V7 | Lesson plan, asks then writes | pass | 77.8 s, 5 turns | four questions, then the plan |
| V8 | Web search offline | pass | 1.3 s | "I can't search the web right now: this server has no internet connection" |
| V9 | Web link offline | pass | 0.0 s | "I can't open web links right now", with an offer to read an attached copy |
| V10 | Image request on a node | pass | 1.2 s | "Image generation isn't available on this server", with an offer to describe it in words |

Result: **15/15**.

## 2. Fallback hierarchy (run 3)

| Step | Result | Time |
|---|---|---|
| New question, local model | grounded, 5 passages, 1 cited | 20.0 s |
| The same question again: answer cache | grounded | 0.008 s |
| Ollama stopped. New question: passages only | `generation_unavailable`, 5 passages | **20.0 s** (in run 1: an error after 120 s) |
| Ollama stopped. Repeated question: answer cache | grounded | 0.010 s |
| Ollama stopped. v0 | "NEXA's answer model is not responding. Please try again in a minute." | — |
| Ollama restarted | grounded, 5 passages, 2 cited | 16.3 s |

## 3. Model switch and rollback, by configuration only (run 3)

| Step | Gateway reports (`nexa-chat-precise`) | Answer |
|---|---|---|
| Before | llama3.1-8b-instruct-q5_K_M | — |
| Switched (`NEXA_MODEL_CONFIG`, gateway restart) | llama3.1-8b-instruct-q4_K_M | grounded, 25.9 s |
| Rolled back | llama3.1-8b-instruct-q5_K_M | grounded, 36.5 s |

## 4. Defects found offline and fixed

| Run | Found | Fix |
|---|---|---|
| 1 | Web search invented "recent reports" with no internet | v0 says there is no internet (`internet_available`) |
| 1 | A pasted link was "summarised" from memory without being opened | Links in the message are read like the globe button's link; offline, v0 says it cannot open them |
| 1 | An image request showed "Generating image..." and nothing came | `NEXA_IMAGES=off` on nodes; v0 says images are not available |
| 1 | "Romeo" was spell-corrected to "Homeo", giving a wrong answer | A capitalised word inside a question that is close only to a short term is not corrected |
| 1 | With Ollama stopped, a new question failed after 120 s | On a node, keyword search finds the passages, and the answer is the passages with their citations |
| 1 | v0 told the user to "rephrase" when the model was down | It names the stopped model |
| 2 | "What did I just ask?" was answered "You asked me what we were discussing" | It quotes the previous question |
| 2 | The passages-only answer still took 120 s | A node waits at most 20 s for the embedding model (`NEXA_EDGE_EMBED_WAIT_S`) |
