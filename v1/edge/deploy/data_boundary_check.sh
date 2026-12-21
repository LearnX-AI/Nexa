#!/usr/bin/env bash
# NEXA-M5-006: check a school node keeps learner data inside the school.
# Read-only. Prints setting names and PASS/FAIL, never a secret's value.
#
#   sudo bash data_boundary_check.sh
#
# Checks the defaults in docs/architecture/NEXA-M5-006-learner-data-boundaries.md:
#   X1  no OpenAI key for the chat (learner questions would go abroad)
#   X4  images off (prompts would go to the core image server)
#   E6  answers served locally, unless the owner approved core_first
#   L1  sign-in by the school's signed identity (M5-005), so chats belong to real users
#   L1-L3 retention report: counts only
set -u
V0_ENV=${V0_ENV:-/etc/nexa-v0/v0.env}
EDGE_ENV=${EDGE_ENV:-/etc/nexa-edge/edge.env}
V0_HOME=${V0_HOME:-/opt/nexa-v0}
APP=${APP:-/opt/nexa-edge/app}
PY=${PY:-/opt/nexa-edge/venv/bin/python}
# The retention report reads the chat's MariaDB with the chat's own driver, so it runs with the
# chat service's Python (read from its unit; nothing is installed into that environment).
V0_PY=${V0_PY:-$(systemctl show -p ExecStart --value nexa 2>/dev/null | sed -n 's/.*path=\([^ ;]*\).*/\1/p')}
APPROVED_CORE_FIRST=${APPROVED_CORE_FIRST:-no}   # yes only with the owner's recorded approval
fail=0

val() {  # val FILE NAME -> the value (not printed by callers for secrets)
  awk -F= -v k="$2" '$1==k{print substr($0,index($0,"=")+1)}' "$1" 2>/dev/null | tail -1 | tr -d '"'"'"
}
check() {  # check ID DESCRIPTION CONDITION(0/1)
  if [ "$3" = 0 ]; then echo "PASS $1  $2"; else echo "FAIL $1  $2"; fail=1; fi
}

[ -r "$V0_ENV" ] && [ -r "$EDGE_ENV" ] || { echo "run with sudo (cannot read $V0_ENV / $EDGE_ENV)"; exit 2; }

k=$(val "$V0_ENV" OPENAI_API_KEY)
check X1 "chat has no OpenAI key" "$([ -z "$k" ] && echo 0 || echo 1)"
img=$(val "$V0_ENV" NEXA_IMAGES)
check X4 "images off (NEXA_IMAGES=${img:-unset})" "$([ "$img" = off ] && echo 0 || echo 1)"
route=$(val "$EDGE_ENV" NEXA_EDGE_ANSWER_ROUTE); route=${route:-local}
if [ "$route" = local ] || { [ "$route" = core_first ] && [ "$APPROVED_CORE_FIRST" = yes ]; }; then r=0; else r=1; fi
check E6 "answers route=$route (core_first needs approval)" "$r"
mode=$(val "$V0_ENV" NEXA_IDENTITY_MODE)
check L1 "signed school identity (NEXA_IDENTITY_MODE=${mode:-unset})" "$([ "$mode" = assertion ] && echo 0 || echo 1)"

if [ -f "$APP/v1/tools/v0_retention.py" ]; then
  echo "-- retention (counts only)"
  RPY=${V0_PY:-$PY}
  # ExecStart may be the venv's uvicorn or gunicorn: use the python beside it.
  case "$(basename "$RPY")" in python*) ;; *) [ -x "$(dirname "$RPY")/python" ] && RPY="$(dirname "$RPY")/python" || RPY=$PY ;; esac
  # v0_retention.py uses only the standard library and mysql.connector: no v1 imports, no PYTHONPATH.
  (set -a; . "$V0_ENV"; set +a; cd /tmp && "$RPY" -I "$APP/v1/tools/v0_retention.py" --home "$V0_HOME" report) \
    || echo "WARN retention report unavailable (python: $RPY)"
fi
[ "$fail" = 0 ] && echo "RESULT data boundary PASS" || echo "RESULT data boundary FAIL"
exit "$fail"
