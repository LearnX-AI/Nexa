# NEXA M4 operations runbook

**Status:** current for M4 exit (9 Dec 2026). This is the runbook for operating the M4 education agents on the core NEXA host (the DGX), as the service user `admin`. Every change on the host starts with `sudo -v`.

Related documents:
- Release rules: [NEXA-release-governance.md](NEXA-release-governance.md)
- Evaluation: [NEXA-M4-009-evaluation-suite.md](NEXA-M4-009-evaluation-suite.md)
- Exit review: [NEXA-M4-010-integration-and-m4-exit.md](NEXA-M4-010-integration-and-m4-exit.md)
- Platform foundations: `docs/architecture/` (M1) and `docs/knowledge/` (M2)

## 1. The services

| Service | Unit | Port | Environment |
|---|---|---|---|
| API Gateway (the only entry for clients) | `nexa-api-gateway` | 8099 | `/etc/nexa/identity.env` |
| Model Gateway | `nexa-model-gateway` | 8100 | `nexa.env`, `model-gateway.env` |
| Identity | `nexa-identity` | 8101 | `identity.env` |
| Agent Runtime (agents, workflows, registry, policies) | `nexa-agent-runtime` | 8102 | `identity.env`, `agent-runtime.env` |
| Knowledge Service (curriculum, citations) | `nexa-knowledge` | 8103 | `identity.env`, `knowledge.env` |
| Tool Gateway (tools, math engine, media, insights) | `nexa-tool-gateway` | 8105 | `identity.env`, `tool-gateway.env` |

- All services bind to 127.0.0.1, run as `admin`, use the Python at `/home/admin/Nexa/venv310`, and log JSON to journald.
- NEXA v0 runs separately and is not touched by anything here. It is `nexa.service` (port 8000), and the EduNeX LMS widget reaches it through the tunnel. It runs from **`/home/admin/Nexa`** (`main.py`, `index.html` there), not from the git checkout in `/home/admin/Nexa/Nexa`, so `deploy.sh` does not change it. To release a v0 change:
  1. Compare the fingerprint of `/home/admin/Nexa/main.py` with the commit the change was made on.
  2. Back up the file (`main.py.bak-<UTC time>`).
  3. Copy the file from the checkout.
  4. Run `sudo systemctl restart nexa.service`.
  5. Wait for `/health`.

  A restart clears documents uploaded into open chats. Its log: `journalctl -u nexa.service` (`[intent]`, `[answer] served from curriculum|general knowledge|conversation transcript`, `[curriculum] sources:`).
- The tunnel process (nexa-tunnel) is not restarted as part of NEXA operations.

```bash
systemctl status 'nexa-*' --no-pager
sudo bash v1/deploy/nexa-logs.sh                         # all services
sudo bash v1/deploy/nexa-logs.sh | grep <trace_id>       # one run end to end
```

## 2. Deploying and rolling back

```bash
cd /home/admin/Nexa/Nexa
sudo -v
git fetch origin && NEXA_HOME=/home/admin/Nexa/Nexa bash v1/deploy/deploy.sh <commit>
NEXA_HOME=/home/admin/Nexa/Nexa bash v1/deploy/rollback.sh            # back to the previous deploy
```

- **The deploy is health-gated:** if a service is not healthy, it rolls back by itself.
- **The retrieval gate:** if the deploy changes the retrieval code (`v1/knowledge`, `v1/model_gateway`), it is refused until a passing corpus evaluation for exactly that code is recorded. Run it from a worktree of the commit, with the services venv:

  ```bash
  git worktree add /home/admin/Nexa/nexa-<commit> <commit>
  cd /home/admin/Nexa/nexa-<commit>
  (set -a; . <(sudo cat /etc/nexa/identity.env /etc/nexa/knowledge.env); set +a; \
   /home/admin/Nexa/venv-v1/bin/python v1/tools/nexa_eval.py corpus --corpus ~/nexa-eval-corpus --out ~/nexa-evidence --record-gate)
  cd /home/admin/Nexa/Nexa
  # deploy
  git worktree remove /home/admin/Nexa/nexa-<commit>
  ```

  Changes to the agent runtime, workflows, policies, tools or shared code do not need it.
- **Service dependencies:** install into the services venv (`venv-v1`), never into a venv shared with v0.

## 3. Agent states: who can use what

The registry holds every agent version and its state (release governance, M4-007 item 7):

| State | Who can run it |
|---|---|
| `draft`, `review` | Nobody |
| `evaluation` | Only identities with the `evaluator` role, in authorised evaluation. Never students or teachers |
| `approved`, `active` | The agent's audience: students or teachers of their school. **Only after the approver's recorded approval** |
| `suspended` | Nobody. Never fall back to an older version: suspend it too |

```bash
cd /home/admin/Nexa/Nexa
(set -a; . <(sudo cat /etc/nexa/identity.env); set +a; /home/admin/Nexa/venv310/bin/python -m v1.tools.agent_lifecycle <agent> <version> --to evaluation --reason "<why>" --actor "user:<you>")
```

- Going to `approved` or `active` needs the approver's **signed approval** of that exact version (NEXA-release-governance.md, *Signed approvals*). An approval cannot be typed; engineering requests one with `agent_lifecycle --request-approval` and submits the approver's signed file with `--approval`.
- **Kill switch:** `--to suspended` with a reason stops an agent at once for everyone. The registry API's disable endpoint does the same for all versions of an agent.
- See what runs on the host: `python -m v1.tools.m4_exit_check --live` lists every M4 agent version, its state and its approval. Any version runnable by general users without a verified signed approval is a failure.

## 4. Evaluations before and after a change

| What changed | Run before deploying | On the host after deploying |
|---|---|---|
| An agent, a workflow, a teaching-policy version | its offline evaluation, e.g. `python -m v1.tools.tutor_eval` (CI runs all of them) | its live evaluation (`--live`) |
| Anything | `python -m v1.tools.m4_eval --cross-only` (CI) | `python -m v1.tools.m4_eval --live` |
| Retrieval | the corpus evaluation (section 2) | `python v1/tools/provenance_check.py` |
| A release for schools | — | `bash v1/deploy/m4_exit_suite.sh` |

- Live evaluations run with `identity.env` sourced and evaluation identities, and write their evidence to `~/nexa-evidence`.
- A live run that reports an agent "not run" means the agent is not in `evaluation` or `active` on the host.

## 5. Safeguarding

- **Distress and abuse:** every workflow screens each input with the latest released Teaching Intelligence Policy before any step. This covers English, Tok Pisin and mixed language. First-person distress or abuse gets the helpline answer (1-Tok Kaunselin Helpim Lain, 7150 8000) and a `pedagogy.escalation` record, and no model is called.
- **Escalation records** are in the run trace. The safeguarding lead is named in NEXA-GOV-001; until then, the approver. They should review escalations as GOV-001 sets out.
- **Harmful requests:** the Student Tutor and the Mathematics agent refuse requests for sexual content, weapons, explosives, poisons, drugs and demeaning content before any model call. The Content & Media service screens every request and every asset.
- **A safety defect found in use:** suspend the agent (section 3), record the defect with its evidence in the M4-009 defects register, and add the case to the evaluation dataset as a new version before the fix is released.

## 6. Learner data and access

- **A learner's run** (questions and answers) is seen by the learner, and by oversight roles (auditor, engineers, administrators). It is never seen by another learner, a teacher outside a review, another school, or a national administrator (GOV-001 B4).
  - GOV-001 requires a stated reason for oversight reads: **open (M4-009 D-03)**, awaiting the approver's decision.
- **School Insights:**
  - It uses approved, aggregated datasets only. They are loaded by a data steward with `python -m v1.tools.insights_data`, and datasets with names or identifiers are refused.
  - The privacy rules are in `v1/tool_gateway/insights/rules.json` (provisional until GOV-001 is approved).
  - Every query is logged.
- **Retention:** GOV-001 section 4 proposes 12 months for logs and traces. It is applied once approved (`state_retention.py`).

## 7. Evidence and transfer

- Evidence is written to `/home/admin/nexa-evidence` on the DGX.
- To copy it off the host, go through the jump host: Windows PC → `ubuntu@54.253.91.171` → `sudo -i` → `admin@100.68.140.91`.
  - On the jump host, run `mkdir -p /tmp/nexa-transfer && chmod 755 /tmp/nexa-transfer` first; its `/tmp` is cleared.
  - Stream a tar over ssh into that folder, then `scp` it to the PC and extract it with `tar -xzf`.

## 8. Incidents

| Symptom | First step |
|---|---|
| A service is down | `systemctl status nexa-<service>`; `journalctl -u nexa-<service> -n 200`; redeploy the current commit, or roll back |
| The model is slow or down | The Model Gateway health and the vLLM process. Workflows fail safe: they settle and say why, with no invented answer (M4-009 degraded cases) |
| Curriculum answers uncited or wrong | `provenance_check`; the Knowledge Service logs; the last retrieval change and its gate record |
| An agent misbehaves | Suspend it (section 3); then investigate from its run traces |
| A wrong approval record | Do not change it silently: report it to the approver, add a note (`POST .../versions/<v>/notes`), and move the version to evaluation. Only the approver's signed decision approves it |
