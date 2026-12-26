#!/usr/bin/env bash
# NEXA-M5-004 on a school edge node: store-and-forward through repeated
# disconnect/reconnect cycles. Run as root on the node:
#
#   sudo bash /opt/nexa-edge/app/v1/edge/deploy/outbox_check.sh [cycles] [records_per_step]
#
# Only the connection to core NEXA is cut (a firewall rule for the core's
# address and port), alternately refused (REJECT) and silently dropped (DROP),
# and once in the middle of a throttled send. The school, the internet and SSH
# stay open. Every rule is removed at the end, and after 30 minutes even if the
# script is interrupted. Students are not affected: answers never wait on core.
#
# Afterwards, compare with core NEXA (printed at the end): the core must hold
# exactly the records this node created, each once, in order.
set -uo pipefail
CYCLES="${1:-5}"; PER="${2:-20}"
RUN_AS="${NEXA_EDGE_USER:-$(systemctl show -p User --value nexa-edge-knowledge 2>/dev/null || true)}"; RUN_AS=${RUN_AS:-nexa-edge}
APP=/opt/nexa-edge/app
PY=/opt/nexa-edge/venv/bin/python
# Reports stay private to the service account and root (NEXA-M5-007 H5.7).
umask 027
OUT="$(getent passwd "$RUN_AS" | cut -d: -f6 || echo "/home/$RUN_AS")/nexa-evidence"
exec 9>/run/nexa-outbox-check.lock
flock -n 9 || { echo "an outbox check is already running"; exit 2; }
mkdir -p "$OUT" && chown "$RUN_AS": "$OUT"
log() { echo "[$(date -u +%H:%M:%S)] $*" | tee -a "$REPORT"; }
as_user() { sudo -u "$RUN_AS" bash -c "set -a; . /etc/nexa-edge/edge.env; set +a; cd $APP && $*"; }
STAMP=$(date -u +%Y%m%d-%H%M%S); RUN="m5-004-$STAMP"
REPORT="$OUT/nexa-outbox-check-$STAMP.md"; : > "$REPORT"; chown "$RUN_AS": "$REPORT"

CORE_URL=$(set -a; . /etc/nexa-edge/edge.env; set +a; echo "${NEXA_EDGE_CORE_URL:-}")
[ -n "$CORE_URL" ] || { echo "NEXA_EDGE_CORE_URL is not set in /etc/nexa-edge/edge.env"; exit 2; }
read -r HOST PORT < <($PY -c 'import sys,urllib.parse as u; p=u.urlparse(sys.argv[1]); print(p.hostname, p.port or (443 if p.scheme=="https" else 80))' "$CORE_URL")
IPS=$(getent ahostsv4 "$HOST" | awk '{print $1}' | sort -u | paste -sd' ')
[ -n "$IPS" ] || { echo "cannot resolve $HOST"; exit 2; }
cut_core() { for ip in $IPS; do iptables -I OUTPUT -d "$ip" -p tcp --dport "$PORT" -j "$1"; done; }
restore_core() { for ip in $IPS; do for m in REJECT DROP; do while iptables -D OUTPUT -d "$ip" -p tcp --dport "$PORT" -j $m 2>/dev/null; do :; done; done; done; }
( exec 9>&-; sleep 1800; for ip in $IPS; do for m in REJECT DROP; do iptables -D OUTPUT -d "$ip" -p tcp --dport "$PORT" -j $m 2>/dev/null; done; done ) >/dev/null 2>&1 &
SAFETY=$!
trap 'restore_core; pkill -P "$SAFETY" 2>/dev/null; kill "$SAFETY" 2>/dev/null' EXIT

send() { as_user "$PY -m v1.edge.cli outbox send" | head -1; }
probes() { as_user "$PY -m v1.edge.cli outbox enqueue-probe --count $1 --run $RUN-$2" >/dev/null; }
summary() { as_user "$PY -m v1.edge.cli outbox status" | sed -n 2p; }

log "# NEXA-M5-004 outbox check, $(hostname), run $RUN"
log "core: $CORE_URL ($IPS, port $PORT); cycles $CYCLES, $PER records per step"
log "start: $(send)"
log "start: $(summary)"
for c in $(seq 1 "$CYCLES"); do
  mode=$([ $((c % 2)) -eq 1 ] && echo REJECT || echo DROP)
  log "== cycle $c: core link cut ($mode)"
  cut_core "$mode"
  probes "$PER" "c$c-offline"
  log "  offline send: $(send)"
  restore_core
  log "  link restored; $PER more records"
  probes "$PER" "c$c-online"
  log "  cut in the middle of a throttled send"
  as_user "NEXA_EDGE_SYNC_MAX_KBPS=1 NEXA_EDGE_OUTBOX_BATCH=5 $PY -m v1.edge.cli outbox send" > /tmp/nexa-outbox-mid.txt 2>&1 &
  BG=$!; sleep 3; cut_core REJECT; wait "$BG"; restore_core
  log "  mid-send result: $(head -1 /tmp/nexa-outbox-mid.txt)"
  log "  after reconnect: $(send)"
  log "  $(summary)"
done
for i in 1 2 3; do send >/dev/null; done
log "== final: $(summary)"
cat > /tmp/nexa-outbox-result.py <<'PY'
import json, os, sqlite3
from v1.knowledge import config
db = sqlite3.connect(os.path.join(config.EDGE_HOME, "outbox.sqlite"))
epoch = db.execute("SELECT value FROM meta WHERE key='epoch'").fetchone()[0]
run = os.environ["RUN"]
rows = db.execute("SELECT seq, state, payload FROM outbox WHERE stream='probe' ORDER BY seq").fetchall()
mine = [st for _, st, p in rows if json.loads(p).get("run", "").startswith(run)]
states = {st: mine.count(st) for st in set(mine)}
streams = {s: dict(db.execute("SELECT state, COUNT(*) FROM outbox WHERE stream=? GROUP BY state", (s,)).fetchall())
           for (s,) in db.execute("SELECT DISTINCT stream FROM outbox")}
print(json.dumps({"run": run, "epoch": epoch, "school": config.EDGE_SCHOOL_ID, "probe_records_this_run": len(mine),
                  "states": states, "probe_stream_last_seq": rows[-1][0] if rows else 0, "all_streams": streams}))
PY
chmod 644 /tmp/nexa-outbox-result.py
as_user "RUN=$RUN PYTHONPATH=$APP $PY /tmp/nexa-outbox-result.py"   # run from /tmp: the app must be on the path | tee /tmp/nexa-outbox-result.json | tee -a "$REPORT"
cp /tmp/nexa-outbox-result.json "$OUT/nexa-outbox-check-$STAMP.json"; chown "$RUN_AS": "$OUT/nexa-outbox-check-$STAMP.json"
EP=$($PY -c 'import json;print(json.load(open("/tmp/nexa-outbox-result.json"))["epoch"])')
LAST=$($PY -c 'import json;print(json.load(open("/tmp/nexa-outbox-result.json"))["probe_stream_last_seq"])')
log ""
log "On core NEXA, check that stream 'probe' of epoch ${EP:0:8} has committed exactly $LAST records, each once:"
log "  cd ~/Nexa/Nexa && (set -a; . <(sudo cat /etc/nexa/knowledge.env); set +a; /home/admin/Nexa/venv-v1/bin/python -m v1.edge.cli outbox inbox --epoch $EP)"
log "  (every stream must show \"exactly_once_in_order\": true; probe \"committed\": $LAST)"
log "report: $REPORT"
