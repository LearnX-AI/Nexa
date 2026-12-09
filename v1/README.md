# NEXA v1 Core

This folder holds the NEXA v1 platform services. It is additive: NEXA v0 keeps
running from its own files and is not modified by anything here.

Milestone: M1, Core Platform Foundation (API Gateway, Model Gateway, Identity
and policy, Agent Runtime skeleton, Observability).

Milestone: M2, Knowledge, RAG and Curriculum Intelligence (exit evidence
complete; submitted for approval on 17 Nov 2026).
NEXA-M2-001 (source metadata standard), NEXA-M2-002 (ingestion, parsing and
OCR) and NEXA-M2-003 (semantic chunking) are in `knowledge/`; see
`docs/knowledge/`.

Milestone: M3, Agent Platform (agent contract, registry, orchestration, tools,
messaging, state, permissions, observability, resilience): exit suite passed
12/12 on the DGX on 24 Nov 2026, submitted for approval; see `docs/agents/NEXA-M3-010-v0-orchestrator-migration-m3-exit.md`.

Milestone: M4, Education Agents: the Teaching Intelligence Policy (M4-001) and
the Student Tutor, Teacher Assistant, Curriculum Intelligence, Assessment &
Feedback, Mathematics & STEM, Content & Media and School Insights agents
(M4-002 to M4-008), evaluated together by the M4-009 suite. The M4 exit review
is NEXA-M4-010: `docs/agents/NEXA-M4-010-integration-and-m4-exit.md`.
Operating the agents: `docs/agents/NEXA-M4-operations-runbook.md`.

Gate rule (NEXA-DEV-001 section 15): do not build future-phase work here. M3
agents and later only start after their prior gate passes.

## Services

- `model_gateway/`  The NEXA Model Gateway (ADR-0001). One OpenAI-compatible
  entry to every approved model. First service of M1.

- `identity/`  Identity, tokens and role-based access (port 8101).
- `api_gateway/`  The single entry for clients (port 8099).
- `agent_runtime/`  Agents, the registry, workflows, policies, sessions and the
  Teaching Intelligence Policy (port 8102).
- `tool_gateway/`  Tools under contract: calculator, math engine, curriculum
  map, teaching documents, media, school insights (port 8105).
- `shared/`  Code shared by services (science checks, genetics).
- `tools/`  Checks, evaluations and the exit suites; `deploy/`  deploy,
  rollback, systemd units and the M2, M3 and M4 exit suites.

- `knowledge/`  The Knowledge Service (ADR-0004): source metadata contract,
  controlled ingestion and OCR, semantic chunking, access-filtered retrieval.

## Governing documents

- NEXA-ARCH-001 Master Architecture and Engineering Baseline
- NEXA-MIG-001 v0 to v1 Migration Plan
- NEXA-GOV-001 Governance, Safety, Data and Trust Framework
- NEXA-ADR-0001 Model Gateway and Inference Abstraction
- NEXA-ADR-0002 Primary data and vector platform
- NEXA-ADR-0004 Knowledge and RAG
