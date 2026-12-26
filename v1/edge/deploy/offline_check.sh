#!/usr/bin/env bash
# NEXA-M5-002 on a school edge node: cut the internet, check every offline
# capability, then test the fallback hierarchy and a model upgrade and
# rollback. Run as root on the node:
#
#   sudo bash /opt/nexa-edge/app/v1/edge/deploy/offline_check.sh
#
# The internet is cut with a firewall rule that still allows the school
# network (10.0.0.0/8), the tailnet (100.64.0.0/10), Docker (172.16.0.0/12)
# and the node itself, so SSH stays open. The rule removes itself after 30
# minutes even if this script is interrupted. Every change is undone at the end.
# Students using the node during the run would be affected: run it out of hours.
set -uo pipefail
RUN_AS="${NEXA_EDGE_USER:-$(systemctl show -p User --value nexa-edge-knowledge 2>/dev/null || true)}"; RUN_AS=${RUN_AS:-nexa-edge}
APP=/opt/nexa-edge/app
PY=/opt/nexa-edge/venv/bin/python
# Reports stay private to the service account and root (NEXA-M5-007 H5.7).
umask 027
OUT="$(getent passwd "$RUN_AS" | cut -d: -f6 || echo "/home/$RUN_AS")/nexa-evidence"
GD=/etc/systemd/system/nexa-edge-gateway.service.d
exec 9>/run/nexa-offline-check.lock
flock -n 9 || { echo "an offline check is already running"; exit 2; }
mkdir -p "$OUT" && chown "$RUN_AS": "$OUT"
log() { echo "[$(date -u +%H:%M:%S)] $*"; }
as_user() { sudo -u "$RUN_AS" bash -c "set -a; . /etc/nexa-edge/edge.env; set +a; cd $APP && $*"; }
token() { as_user "$PY -c 'from v1.identity.tokens import issue_token as t; print(t(\"$1\", [\"$2\"], \"$3\", 900))'"; }
ask() {  # $1 = question; prints status and seconds
  local T; T=$(token user:offline-check student user)
  curl -s -m 400 -o /tmp/nexa-ask.json -w "%{time_total}" -X POST http://127.0.0.1:8103/v1/knowledge/answer \
    -H "Authorization: Bearer $T" -H "Content-Type: application/json" -d "{\"question\": \"$1\", \"audience\": \"student\"}" \
    > /tmp/nexa-ask.time
  echo "status=$($PY -c 'import json;d=json.load(open("/tmp/nexa-ask.json"));c=d.get("citations",[]);print(d.get("status"), "passages", len(c), "cited", sum(1 for x in c if x.get("used")))' 2>/dev/null) seconds=$(cat /tmp/nexa-ask.time)"
}

# ---- cut the internet (school network, tailnet and local traffic stay open)
RULES=("-d 127.0.0.0/8 -j ACCEPT" "-d 10.0.0.0/8 -j ACCEPT" "-d 100.64.0.0/10 -j ACCEPT" "-d 172.16.0.0/12 -j ACCEPT" "-j REJECT")
undo_net() { for r in "${RULES[@]}"; do iptables -D OUTPUT $r 2>/dev/null; done; }
for ((i=${#RULES[@]}-1; i>=0; i--)); do iptables -I OUTPUT ${RULES[$i]}; done
# The safety timer must not hold the run lock (fd 9), or the next run is refused for 30 minutes.
( exec 9>&-; sleep 1800; for r in "${RULES[@]}"; do iptables -D OUTPUT $r 2>/dev/null; done ) >/dev/null 2>&1 &
SAFETY=$!
stop_safety() { pkill -P "$SAFETY" 2>/dev/null; kill "$SAFETY" 2>/dev/null; }
trap 'undo_net; stop_safety; rm -f $GD/zz-m5-002.conf /etc/nexa-edge/models-m5-002.json; systemctl daemon-reload; systemctl start ollama; systemctl restart nexa-edge-gateway' EXIT
curl -s -m 5 -o /dev/null https://github.com && { log "internet still reachable: stopping"; exit 2; }
log "internet cut (github unreachable); school network and SSH open"
log "system: $(tr -d '\0' < /proc/device-tree/model 2>/dev/null), $(nvpmodel -q 2>/dev/null | head -1), models: $(ollama list 2>/dev/null | awk 'NR>1{print $1}' | paste -sd' ')"

# ---- 1. capability matrix, offline
log "== 1. offline capability matrix"
as_user "$PY -m v1.tools.edge_offline_check --label offline"

# ---- 2. fallback hierarchy
log "== 2. fallback: answer cache, then local model, then passages only"
log "warm question (local model): $(ask 'What is homeostasis?')"
log "same question again (answer cache): $(ask 'What is homeostasis?')"
log "stopping Ollama: the answer model is gone"
systemctl stop ollama
log "new question with no model (expect generation_unavailable with its passages): $(ask 'What does a ribosome do?')"
log "repeated question with no model (expect the cached answer): $(ask 'What is homeostasis?')"
code=$(curl -s -m 200 -o /tmp/nexa-v0.json -w "%{http_code}" -X POST http://127.0.0.1:8000/chat -H "Content-Type: application/json" \
  -d '{"message":"What does a ribosome do?","user_email":"offline.check@stu.edunex.edu.pg","user_name":"Offline Check","session_id":"offline-check-nomodel"}')
log "v0 with no model: HTTP $code, reply: $(head -c 200 /tmp/nexa-v0.json)"
systemctl start ollama; sleep 8
log "Ollama back: $(ask 'What does a ribosome do?')"

# ---- 3. model upgrade and rollback, by configuration only (no code change)
log "== 3. model version change and rollback"
G=$(token service:offline-check service service)
models_now() { curl -s -m 30 -H "Authorization: Bearer $G" http://127.0.0.1:8100/v1/models | $PY -c 'import sys,json; print(", ".join(m["id"]+"="+m["version"] for m in json.load(sys.stdin)["data"] if m["capability"]=="chat"))'; }
log "before: $(models_now)"
if ollama list 2>/dev/null | grep "llama3.1:8b-instruct-q4_K_M" >/dev/null; then
  cat > /etc/nexa-edge/models-m5-002.json <<'JSON'
{"models": [
 {"logical": "nexa-chat-precise", "runtime": "ollama", "backend_model": "llama3.1:8b-instruct-q4_K_M", "version": "llama3.1-8b-instruct-q4_K_M", "capability": "chat", "default_temperature": 0.1},
 {"logical": "nexa-chat-default", "runtime": "ollama", "backend_model": "llama3.1:8b-instruct-q4_K_M", "version": "llama3.1-8b-instruct-q4_K_M", "capability": "chat", "default_temperature": 0.4},
 {"logical": "nexa-embed-default", "runtime": "ollama", "backend_model": "nomic-embed-text", "version": "nomic-embed-text", "capability": "embedding", "default_temperature": 0.0}
]}
JSON
  chmod 644 /etc/nexa-edge/models-m5-002.json
  mkdir -p "$GD" && printf '[Service]\nEnvironment=NEXA_MODEL_CONFIG=/etc/nexa-edge/models-m5-002.json\n' > "$GD/zz-m5-002.conf"
  systemctl daemon-reload && systemctl restart nexa-edge-gateway && sleep 4
  log "upgraded to q4 by configuration: $(models_now)"
  log "answer on q4: $(ask 'What does a ribosome do in a cell?')"
  rm -f "$GD/zz-m5-002.conf" /etc/nexa-edge/models-m5-002.json; systemctl daemon-reload && systemctl restart nexa-edge-gateway && sleep 4
  log "rolled back: $(models_now)"
  log "answer after rollback: $(ask 'What does a ribosome do in a cell?')"
else
  log "no second model on this node (llama3.1:8b-instruct-q4_K_M): upgrade test skipped"
fi

# ---- restore
undo_net; stop_safety
curl -s -m 8 -o /dev/null -w "" https://github.com && log "internet restored"
log "done. Reports: ls -t $OUT/nexa-offline-*.md"
