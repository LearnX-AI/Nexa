#!/usr/bin/env bash
# NEXA-M5-009: is this school node in a known-good state? Run after any restore, repair or rebuild.
#
#   sudo bash validate_restore.sh [expected-profile.json]
#
# The expected profile is the node's last profile kept at core (edge.cli profile --school <school> there):
# without it, the node is checked on its own; with it, also against what it was before. Read-only except
# for asking one curriculum question; prints no secrets. Exit 0 = known-good.
set -u
EXPECT="${1:-}"
APP=/opt/nexa-edge/app
PY=/opt/nexa-edge/venv/bin/python
D=$APP/v1/edge/deploy
RUN_AS="$(systemctl show -p User --value nexa-edge-knowledge 2>/dev/null || true)"; RUN_AS=${RUN_AS:-nexa-edge}
fail=0
r() { printf '%-4s %-26s %s\n' "$1" "$2" "$3"; [ "$1" = FAIL ] && fail=$((fail+1)); return 0; }
as_user() { sudo -u "$RUN_AS" bash -c "set -a; . /etc/nexa-edge/edge.env; set +a; cd $APP && $*"; }
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 2; }

echo "== services"
for u in nexa nexa-edge-gateway nexa-edge-knowledge nexa-core-tunnel ollama ufw nexa-edge-admin.timer mariadb; do
  s=$(systemctl is-active "$u" 2>/dev/null); [ "$s" = active ] && r PASS "service $u" "$s" || r FAIL "service $u" "${s:-missing}"
done

echo "== local state"
out=$(as_user "$PY -m v1.edge.cli recover check" 2>&1); rc=$?
while read -r st item rest; do
  case "$st" in OK) r PASS "$item" "$rest";; BAD) r FAIL "$item" "$rest";; esac
done <<< "$out"
[ $rc -eq 0 ] || [ $rc -eq 1 ] || r FAIL "recover check" "could not run: $(echo "$out" | tail -1)"

echo "== answers"
T=$(as_user "$PY -c 'from v1.identity.tokens import issue_token as t; print(t(\"user:validate-restore\", [\"student\"], \"user\", 300))'" 2>/dev/null)
a=$(curl -s -m 300 -X POST http://127.0.0.1:8103/v1/knowledge/answer -H "Authorization: Bearer $T" \
    -H "Content-Type: application/json" -d '{"question": "What is photosynthesis?", "audience": "student"}' \
    | $PY -c 'import sys,json; d=json.load(sys.stdin); c=d.get("citations",[]); print(d.get("status"), len(c))' 2>/dev/null)
case "$a" in grounded*|partial*) r PASS "curriculum answer" "$a (status, citations)";; *) r FAIL "curriculum answer" "${a:-no answer}";; esac
code=$(curl -s -m 10 -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/)
[ "$code" = 200 ] && r PASS "chat (v0) page" "HTTP $code" || r FAIL "chat (v0) page" "HTTP $code"

echo "== link to core"
h=$(curl -s -m 10 http://127.0.0.1:18103/health | $PY -c 'import sys,json; print(json.load(sys.stdin).get("status"))' 2>/dev/null)
[ "$h" = ok ] && r PASS "core through tunnel" "ok" || r FAIL "core through tunnel" "${h:-unreachable}"
ob=$(as_user "$PY -m v1.edge.cli outbox send" 2>&1 | tail -1)
case "$ob" in *'"error"'*|*Traceback*|*401*|*403*) r FAIL "outbox to core" "$(echo "$ob" | cut -c1-90)";; *) r PASS "outbox to core" "sent (token accepted)";; esac

echo "== security and data boundaries"
s=$(bash "$D/security_audit.sh" --summary 2>/dev/null | grep '^RESULT')
case "$s" in "RESULT 0 FAIL"*) r PASS "security audit" "${s#RESULT }";; *) r FAIL "security audit" "${s:-did not run}";; esac
b=$(bash "$D/data_boundary_check.sh" 2>/dev/null | grep '^RESULT')
case "$b" in *PASS) r PASS "data boundaries" "pass";; *) r FAIL "data boundaries" "${b:-did not run}";; esac

if [ -n "$EXPECT" ]; then
  echo "== against the expected profile ($EXPECT)"
  NOW=$(mktemp); CMP=$(mktemp); trap 'rm -f "$NOW" "$CMP"' EXIT
  if (cd "$APP" && "$PY" -c "import json; from v1.edge.profile import collect; print(json.dumps(collect('/var/lib/nexa-edge', '')))" > "$NOW") 2>/dev/null; then
    "$PY" - "$EXPECT" "$NOW" > "$CMP" <<'PYEOF'
import json, sys
exp, now = (json.load(open(p)) for p in sys.argv[1:3])
def v(p, *ks):
    for k in ks:
        p = (p or {}).get(k) if isinstance(p, dict) else None
    return p
def show(ok, what, detail):
    print(f"{'PASS' if ok else 'FAIL'} {what:26} {detail}")
checks = [
    ("school", v(exp, "edge_env", "NEXA_EDGE_SCHOOL_ID"), v(now, "edge_env", "NEXA_EDGE_SCHOOL_ID")),
    ("code release", v(exp, "versions", "code", "release"), v(now, "versions", "code", "release")),
    ("curriculum package", v(exp, "versions", "package"), v(now, "versions", "package")),
    ("chat version", v(exp, "versions", "chat"), v(now, "versions", "chat")),
    ("network", exp.get("network"), now.get("network")),
    ("firewall settings", v(exp, "firewall", "settings"), v(now, "firewall", "settings")),
    ("ssh hardening", v(exp, "ssh", "hardening"), v(now, "ssh", "hardening")),
    ("maintenance window", v(exp, "admin", "windows"), v(now, "admin", "windows")),
    ("edge settings", exp.get("edge_env"), now.get("edge_env")),
    ("chat settings", exp.get("v0_env"), now.get("v0_env")),
]
for what, e, n in checks:
    show(e == n, what, "as before" if e == n else f"expected {json.dumps(e)[:60]}, now {json.dumps(n)[:60]}")
em = {m["name"]: m["digest"] for m in exp.get("models") or []}
nm = {m["name"]: m["digest"] for m in now.get("models") or []}
bad = sorted(k for k in em if nm.get(k) != em[k])
show(not bad, "models", "same models and digests" if not bad else f"missing or changed: {bad}")
PYEOF
    cat "$CMP"
    fail=$((fail + $(grep -c '^FAIL' "$CMP")))
  else
    r FAIL "profile" "could not read this node's profile"
  fi
fi

echo
if [ "$fail" -eq 0 ]; then echo "RESULT known-good"; exit 0; fi
echo "RESULT $fail FAIL: not yet known-good"; exit 1
