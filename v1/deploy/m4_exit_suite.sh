#!/usr/bin/env bash
# NEXA M4 exit suite (NEXA-M4-010), core NEXA (DGX). Run from the deployed
# checkout as the service user:
#
#   cd /home/admin/Nexa/Nexa && bash v1/deploy/m4_exit_suite.sh
#
# Runs every M4 exit check that produces evidence, against the deployed services
# and the code in this checkout, each into its own log, and writes SUMMARY.md
# with the result line of each. It continues past a failure, so one failing
# check never hides the others. Asks for the sudo password once (to read
# /etc/nexa/*.env); nothing secret is printed or written.
#
#    1  contracts: manifests, workflows, agent policies, tools                  (M3, applied to M4)
#    2  M4 exit checks C1-C9, with agent states and approvals on this host      m4_exit_check   (M4-010)
#    3  the Teaching Intelligence Policy, live                                  teaching_policy_check (M4-001)
#    4  citation provenance, live (M2 Knowledge Service)                        provenance_check (M2-006)
#    5  agent authorization and trust                                           security_check  (M3-007)
#    6  observability, tracing and audit                                        observability_check (M3-008)
#    7  the M4 evaluation suite, offline (every agent evaluation + cross-agent) m4_eval         (M4-009)
#    8  the M4 evaluation suite, live (real model and curriculum)               m4_eval --live  (M4-009)
#    9  the integrated demonstration: student and teacher workflows             m4_demo         (M4-010)
#
# The exit checks (2) read the M4-009 scorecards that 7 and 8 write, so they run
# again at the end (2b) against this run's evidence.
set -uo pipefail
HERE="$(cd "$(dirname "$0")/../.." && pwd)"
PY="${NEXA_PY:-/home/admin/Nexa/venv310/bin/python}"
OUT="${NEXA_EXIT_OUT:-$HOME/nexa-evidence/m4-exit-$(date -u +%Y%m%d-%H%M%S)}"
mkdir -p "$OUT"
SUM="$OUT/SUMMARY.md"

sudo -v || exit 2
( while sleep 60; do sudo -n -v 2>/dev/null || exit; done ) &
KEEP=$!
trap 'kill "$KEEP" 2>/dev/null' EXIT
set -a
# shellcheck disable=SC1090
. <(sudo cat /etc/nexa/identity.env /etc/nexa/agent-runtime.env)
set +a
cd "$HERE" || exit 2

{
  echo "# NEXA M4 exit suite, $(date -u +%FT%TZ)"
  echo
  echo "Code: \`$(git log --oneline -1)\`; deployed: \`$(tail -1 "$HERE/.nexa_deploy_history" 2>/dev/null | cut -c1-12)\`."
  echo
  echo "| # | Check | Result | Log |"
  echo "|---|---|---|---|"
} > "$SUM"

PASSED=0
FAILED=0
step() {  # $1 number, $2 name, $3 log file, rest: command
  local n="$1" name="$2" log="$3"; shift 3
  echo "[$(date -u +%H:%M:%S)] $n $name"
  "$@" > "$OUT/$log" 2>&1
  local rc=$?
  local line
  line="$(grep -E 'checks passed|NEXA-M4-009 \((offline|live)\)|exit checks: |demonstration: |PASS|FAIL|^ok ' "$OUT/$log" \
          | tail -1 | tr -d '*|' | cut -c1-110)"
  [ -z "$line" ] && line="exit code $rc"
  if [ $rc -eq 0 ]; then PASSED=$((PASSED + 1)); else FAILED=$((FAILED + 1)); fi
  echo "| $n | $name | $([ $rc -eq 0 ] && echo pass || echo "**fail**") ($line) | $log |" >> "$SUM"
  echo "    $([ $rc -eq 0 ] && echo pass || echo FAIL): $line"
}

contracts() {
  "$PY" -m v1.agent_runtime.manifest validate &&
  "$PY" -m v1.agent_runtime.orchestration.workflow validate &&
  "$PY" -m v1.agent_runtime.policy validate &&
  "$PY" -m v1.agent_runtime.pedagogy validate &&
  "$PY" -c "from v1.tool_gateway import contract as ct, handlers as h; t, c = ct.load(handlers=set(h.HANDLERS)); print('ok tools', sorted(t))"
}
provenance() {
  "$PY" v1/tools/provenance_check.py --base-url http://127.0.0.1:8103 --out "$OUT"
}

step 1 "Contracts: manifests, workflows, agent policies, teaching policy, tools" contracts.log contracts
step 2 "M4 exit checks C1-C9 (before this run's evaluations)" exit-checks-before.log \
  "$PY" -m v1.tools.m4_exit_check --live --out "$OUT" --evidence "$HOME/nexa-evidence"
step 3 "Teaching Intelligence Policy, live" teaching-policy.log "$PY" -m v1.tools.teaching_policy_check
step 4 "Citation provenance, live (M2 Knowledge Service)" provenance.log provenance
step 5 "Agent authorization and trust" security.log "$PY" -m v1.tools.security_check
step 6 "Observability, tracing and audit" observability.log "$PY" -m v1.tools.observability_check
step 7 "M4 evaluation suite, offline" m4-eval-offline.log "$PY" -m v1.tools.m4_eval --out "$OUT"
step 8 "M4 evaluation suite, live" m4-eval-live.log "$PY" -m v1.tools.m4_eval --live --out "$OUT"
step 9 "Integrated demonstration: student and teacher workflows" demo.log "$PY" -m v1.tools.m4_demo --out "$OUT"
step 2b "M4 exit checks C1-C9 (on this run's evaluations)" exit-checks.log \
  "$PY" -m v1.tools.m4_exit_check --live --out "$OUT" --evidence "$OUT"

{
  echo
  echo "**$PASSED passed, $FAILED failed.** Evidence folder: \`$OUT\`."
  echo
  echo "The exit checks report READY, READY WITH CONDITIONS or NOT READY; conditions are approvals"
  echo "and decisions for the approver (docs/agents/NEXA-M4-010-integration-and-m4-exit.md)."
} >> "$SUM"
echo
cat "$SUM"
[ "$FAILED" -eq 0 ]
