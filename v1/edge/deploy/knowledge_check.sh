#!/usr/bin/env bash
# NEXA-M5-003 on a school edge node: offline retrieval with provenance, determinism,
# and reconnecting without corrupting or silently replacing the served content.
# Run as root on the node, out of hours:
#
#   sudo bash /opt/nexa-edge/app/v1/edge/deploy/knowledge_check.sh <installed full bundle>
#
# The bundle is the package file this node installed (for Hutjena:
# ~nvidia/nexa-edge/hutjena/v1/nexa-edge-hutjena-v1-full.tar.gz). It is only read:
# the checks offer it again, and an altered copy of it, and expect both refused.
# The internet is cut as in offline_check.sh (school network and SSH stay open;
# the rule removes itself after 30 minutes) and restored at the end.
set -uo pipefail
BUNDLE="${1:?usage: knowledge_check.sh <installed full bundle>}"
RUN_AS="${NEXA_EDGE_USER:-$(systemctl show -p User --value nexa-edge-knowledge 2>/dev/null || true)}"; RUN_AS=${RUN_AS:-nexa-edge}
APP=/opt/nexa-edge/app
PY=/opt/nexa-edge/venv/bin/python
# Reports stay private to the service account and root (NEXA-M5-007 H5.7).
umask 027
OUT="$(getent passwd "$RUN_AS" | cut -d: -f6 || echo "/home/$RUN_AS")/nexa-evidence"; mkdir -p "$OUT"; chown "$RUN_AS": "$OUT"
W=$(mktemp -d /tmp/nexa-kc-XXXX); chown "$RUN_AS": "$W"
exec 9>/run/nexa-knowledge-check.lock
flock -n 9 || { echo "a knowledge check is already running"; exit 2; }
log() { echo "[$(date -u +%H:%M:%S)] $*"; }
as_user() { sudo -u "$RUN_AS" bash -c "set -a; . /etc/nexa-edge/edge.env; set +a; cd $APP && $*"; }
snap() { as_user "$PY -m v1.tools.edge_knowledge_snapshot --out $W/$1.json"; }
same() { as_user "$PY -m v1.tools.edge_knowledge_snapshot --compare $W/$1.json $W/$2.json"; }
cli() { as_user "$PY -m v1.edge.cli $*"; }
wait_up() { for _ in $(seq 1 60); do curl -sf -m 3 http://127.0.0.1:8103/health >/dev/null && return 0; sleep 2; done; return 1; }

RULES=("-d 127.0.0.0/8 -j ACCEPT" "-d 10.0.0.0/8 -j ACCEPT" "-d 100.64.0.0/10 -j ACCEPT" "-d 172.16.0.0/12 -j ACCEPT" "-j REJECT")
undo_net() { for r in "${RULES[@]}"; do iptables -D OUTPUT $r 2>/dev/null; done; }
for ((i=${#RULES[@]}-1; i>=0; i--)); do iptables -I OUTPUT ${RULES[$i]}; done
( exec 9>&-; sleep 1800; for r in "${RULES[@]}"; do iptables -D OUTPUT $r 2>/dev/null; done ) >/dev/null 2>&1 &
SAFETY=$!
trap 'undo_net; pkill -P $SAFETY 2>/dev/null; kill $SAFETY 2>/dev/null; rm -rf "$W"' EXIT
curl -s -m 5 -o /dev/null https://github.com && { log "internet still reachable: stopping"; exit 2; }
log "internet cut; school network and SSH open"
log "status: $(cli status | head -2 | paste -sd' ')"
log "disk: $(df -h /var/lib/nexa-edge | awk 'NR==2{print $4" free of "$2}'), packages: $(du -sh /var/lib/nexa-edge 2>/dev/null | cut -f1), models: $(du -sh /usr/share/ollama/.ollama/models 2>/dev/null | cut -f1)"

log "== 1. offline retrieval with provenance"
snap a

log "== 2. deterministic: the same queries again, then after a restart of the knowledge service"
snap b; log "repeat:          $(same a b)"
systemctl restart nexa-edge-knowledge; wait_up
snap c; log "after restart:   $(same a c)"

log "== 3. reconnecting does not corrupt or silently replace the served content"
log "the same release offered again (as a reconnect would): $(cli install "$BUNDLE" 2>&1 | tail -1)"
snap d; log "unchanged:       $(same a d)"
sudo -u "$RUN_AS" cp "$BUNDLE" "$W/altered.tar.gz" && printf '\xff' | dd of="$W/altered.tar.gz" bs=1 seek=$(( $(stat -c %s "$BUNDLE") / 2 )) conv=notrunc status=none
log "an altered copy of it: $(cli install "$W/altered.tar.gz" 2>&1 | tail -1)"
snap e; log "unchanged:       $(same a e)"
log "a pull with the core unreachable: $(as_user "NEXA_EDGE_CORE_URL=https://core.nexa.invalid NEXA_EDGE_CORE_TOKEN=x $PY -m v1.edge.cli pull" 2>&1 | tail -1)"
snap f; log "unchanged:       $(same a f)"
log "sync log (latest): $(tail -4 /var/lib/nexa-edge/sync-log.jsonl | cut -c1-160 | paste -sd'|')"

log "== 4. stale-content state"
T=$(as_user "$PY -c 'from v1.identity.tokens import issue_token as t; print(t(\"user:knowledge-check\", [\"student\"], \"user\", 300))'")
curl -s -m 10 -H "Authorization: Bearer $T" http://127.0.0.1:8103/v1/edge/status | $PY -c 'import sys,json; p=json.load(sys.stdin)["package"]; print("package v%s built %s, %s days old, stale: %s" % (p.get("version"), p.get("built"), p.get("age_days"), p.get("stale")))'

cp "$W"/a.json "$OUT/nexa-knowledge-snapshot-$(date -u +%Y%m%d-%H%M%S).json" 2>/dev/null
undo_net; pkill -P $SAFETY 2>/dev/null; kill $SAFETY 2>/dev/null
log "internet restored. done."
