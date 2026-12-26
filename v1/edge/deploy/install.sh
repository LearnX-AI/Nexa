#!/usr/bin/env bash
# Install or update the NEXA school edge services (NEXA-M2-009) on a school
# server. Run from the unpacked release directory (the one holding v1/):
#
#   sudo bash v1/edge/deploy/install.sh pomnsoe
#
# Leaves anything else on the machine alone (for example a v0 nexa.service on
# port 8000). Re-running updates the code and keeps the settings and packages.
set -euo pipefail
SCHOOL="${1:?usage: install.sh <school_id>}"
SRC="$(cd "$(dirname "$0")/../../.." && pwd)"
APP=/opt/nexa-edge/app
VENV=/opt/nexa-edge/venv
ENVF=/etc/nexa-edge/edge.env
HOME_DIR=/var/lib/nexa-edge
# The services run as their own system account: no login, no sudo, and no write access to their own code
# (NEXA-M5-007 F-01). NEXA_EDGE_USER=nvidia keeps the old behaviour.
RUN_AS="${NEXA_EDGE_USER:-nexa-edge}"

echo "== network (NEXA-M5-001 section 7)"
# A school node needs a fixed address and a gateway. Sogeri (14 Dec 2026): a DHCP-only connection with no
# DHCP server restarted itself over 100 times and dropped the node off the network; with no gateway the node
# could not answer anyone outside its own subnet.
ROUTES=$(ip route 2>/dev/null || true)
if ! printf '%s\n' "$ROUTES" | grep '^default ' >/dev/null; then
  echo "This node has no default route (gateway). Set a static address, gateway and DNS first, for example:"
  echo "  sudo nmcli con mod \"<connection>\" ipv4.method manual ipv4.addresses <ip>/24 ipv4.gateway <gateway> ipv4.dns <dns>"
  if [ "${NEXA_EDGE_ALLOW_NO_GATEWAY:-0}" != 1 ]; then echo "Stopping (NEXA_EDGE_ALLOW_NO_GATEWAY=1 to install anyway)."; exit 2; fi
fi
if command -v nmcli >/dev/null; then
  # No early 'exit' in awk: under pipefail the writer's SIGPIPE would end the installer silently.
  DEV=$(printf '%s\n' "$ROUTES" | awk '/^default / && !f {print $5; f=1}')
  CON=$(nmcli -t -f NAME,DEVICE con show --active 2>/dev/null | awk -F: -v d="$DEV" '$2==d && !f {print $1; f=1}' || true)
  if [ -n "$CON" ] && [ "$(nmcli -g ipv4.method con show "$CON" 2>/dev/null || true)" != manual ]; then
    echo "WARNING: connection '$CON' gets its address by DHCP. School networks often have no DHCP server for the"
    echo "         node: set ipv4.method manual with a fixed address, gateway and DNS (NEXA-M5-001 section 7)."
  fi
fi

echo "== service account $RUN_AS"
if ! id "$RUN_AS" >/dev/null 2>&1; then
  useradd --system --home-dir "$HOME_DIR" --no-create-home --shell /usr/sbin/nologin "$RUN_AS"
  echo "created system account $RUN_AS (no login, no sudo)"
fi

echo "== code -> $APP"
mkdir -p "$APP" "$HOME_DIR" /etc/nexa-edge
tree_of() { (cd "$1" && find v1 -type f ! -name '*.pyc' -print0 | sort -z | xargs -0 sha256sum | sha256sum | cut -c1-16); }
TREE=$(tree_of "$SRC")
case "$(readlink -f "$SRC")" in "$(readlink -f "$APP")"*) echo "refusing to install from inside $APP"; exit 1;; esac
# Keep the code being replaced, for rollback (NEXA-M5-008); reinstalling the same code keeps the older copy.
OLD_TREE=$(sed -n 's/.*"tree": "\([0-9a-f]*\)".*/\1/p' "$APP/RELEASE.json" 2>/dev/null || true)
if [ -d "$APP/v1" ] && [ "$OLD_TREE" != "$TREE" ]; then
  rm -rf "$APP/prev.new" && mkdir -p "$APP/prev.new" && cp -a "$APP/v1" "$APP/prev.new/v1"
  [ -f "$APP/RELEASE.json" ] && cp -p "$APP/RELEASE.json" "$APP/prev.new/"
  rm -rf "$APP/prev" && mv "$APP/prev.new" "$APP/prev"
  echo "previous code kept in $APP/prev ($(sed -n 's/.*"release": "\([^"]*\)".*/\1/p' "$APP/prev/RELEASE.json" 2>/dev/null || echo unknown))"
fi
rm -rf "$APP/v1.new" && cp -a "$SRC/v1" "$APP/v1.new" && rm -rf "$APP/v1" && mv "$APP/v1.new" "$APP/v1"
# What was installed (NEXA-M5-008): the release named by the operator, and a fingerprint of the code itself.
printf '{"release": "%s", "tree": "%s", "installed_at": "%s"}\n' "${NEXA_RELEASE:-unknown}" "$TREE" \
  "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$APP/RELEASE.json"
# Code and Python environment belong to root, so a compromised service cannot change what it runs.
chown -R root:root /opt/nexa-edge && chmod -R go-w /opt/nexa-edge
# Data belongs to the service. Others may traverse (the school chat opens identity/revocations.json by path).
chown -R "$RUN_AS": "$HOME_DIR" && chmod 711 "$HOME_DIR"

echo "== python environment"
if [ ! -x "$VENV/bin/python" ]; then python3 -m venv "$VENV"; fi
"$VENV/bin/pip" install -q --upgrade pip
"$VENV/bin/pip" install -q -r "$APP/v1/knowledge/requirements.txt" -r "$APP/v1/edge/requirements.txt" \
  -r "$APP/v1/model_gateway/requirements.txt" -r "$APP/v1/identity/requirements.txt"

if [ ! -f "$ENVF" ]; then
  echo "== settings $ENVF (new; secrets generated here, never printed)"
  SECRET=$(python3 -c 'import secrets;print(secrets.token_hex(32))')
  umask 077
  cat > "$ENVF" <<CONF
NEXA_IDENTITY_SECRET=$SECRET
NEXA_KNOWLEDGE_STORE=edge
NEXA_EDGE_MODE=true
NEXA_EDGE_HOME=$HOME_DIR
NEXA_EDGE_SCHOOL_ID=$SCHOOL
NEXA_EDGE_ANSWER_ROUTE=local
# Answer queue: match Ollama's OLLAMA_NUM_PARALLEL (see loadtest.sh results)
NEXA_GENERATION_CONCURRENCY=2
NEXA_GENERATION_QUEUE_TIMEOUT_S=600
NEXA_ANSWER_TIMEOUT=300
NEXA_GATEWAY_TIMEOUT=300
# Ride out a short Ollama restart instead of failing the queued questions
NEXA_GENERATION_OUTAGE_WAIT_S=120
# General answers from the local model (no external model on a school server)
NEXA_GENERAL_MODEL=nexa-chat-precise
NEXA_GENERAL_ANSWERS=llm
NEXA_KNOWLEDGE_REGISTRY=sqlite:///$HOME_DIR/registry.db
NEXA_GATEWAY_URL=http://127.0.0.1:8100
# From core NEXA: python -m v1.edge.cli school-key --school $SCHOOL --out <file>
NEXA_EDGE_SYNC_KEY=
# When this school can reach core NEXA (for example a named tunnel):
NEXA_EDGE_CORE_URL=
NEXA_EDGE_CORE_TOKEN=
CONF
  TOKEN=$(cd "$APP" && NEXA_IDENTITY_SECRET=$SECRET "$VENV/bin/python" -m v1.identity.cli \
          --subject "service:edge-knowledge-$SCHOOL" --roles service --ttl 315360000)
  echo "NEXA_KNOWLEDGE_GATEWAY_TOKEN=$TOKEN" >> "$ENVF"
fi
# Every run: settings readable by root and the service account only (also when the account changes).
chown root:"$RUN_AS" "$ENVF"; chmod 640 "$ENVF"

echo "== services"
install -m 644 "$APP/v1/edge/deploy/nexa-edge-gateway.service" /etc/systemd/system/
install -m 644 "$APP/v1/edge/deploy/nexa-edge-knowledge.service" /etc/systemd/system/
sed -i "s/^User=.*/User=$RUN_AS/" /etc/systemd/system/nexa-edge-*.service
for u in nexa-edge-gateway nexa-edge-knowledge; do
  mkdir -p "/etc/systemd/system/$u.service.d"
  install -m 644 "$APP/v1/edge/deploy/nexa-edge-hardening.conf" "/etc/systemd/system/$u.service.d/60-hardening.conf"
done
systemctl daemon-reload
systemctl enable --now nexa-edge-gateway nexa-edge-knowledge
systemctl restart nexa-edge-gateway nexa-edge-knowledge

# Remote administration (NEXA-M5-008): a root agent runs only commands signed by an approved operator.
install -m 644 "$APP/v1/edge/deploy/nexa-edge-admin.service" "$APP/v1/edge/deploy/nexa-edge-admin.timer" /etc/systemd/system/
if [ -f "$APP/v1/edge/deploy/admin_signers" ]; then
  install -m 644 -o root -g root "$APP/v1/edge/deploy/admin_signers" /etc/nexa-edge/admin_signers
fi
[ -f /etc/nexa-edge/admin.json ] || printf '{"signers": "/etc/nexa-edge/admin_signers", "windows": ["Mon-Fri 18:00-06:00", "Sat-Sun 00:00-24:00"], "timezone": "Pacific/Port_Moresby"}\n' > /etc/nexa-edge/admin.json
chmod 644 /etc/nexa-edge/admin.json
install -d -m 700 /var/lib/nexa-edge-admin
install -d -m 750 -o "$RUN_AS" -g "$RUN_AS" "$HOME_DIR/admin" "$HOME_DIR/admin/inbox" "$HOME_DIR/admin/results" "$HOME_DIR/admin/releases"
systemctl daemon-reload
systemctl enable --now nexa-edge-admin.timer

healthy() {
  for _ in $(seq 1 20); do
    if curl -s -m 5 http://127.0.0.1:8103/health >/dev/null && curl -s -m 5 http://127.0.0.1:8100/health >/dev/null; then return 0; fi
    sleep 3
  done
  return 1
}
if healthy; then
  echo "services healthy as $RUN_AS, sandboxed (NEXA-M5-007)"
else
  echo "WARNING: services not healthy with the sandbox; removing it and restarting (check: journalctl -u nexa-edge-knowledge)"
  rm -f /etc/systemd/system/nexa-edge-*.service.d/60-hardening.conf
  systemctl daemon-reload && systemctl restart nexa-edge-gateway nexa-edge-knowledge
  healthy || echo "ERROR: services still not healthy: journalctl -u nexa-edge-gateway -u nexa-edge-knowledge"
fi
curl -s -m 5 http://127.0.0.1:8103/health && echo
echo "done. Next: set NEXA_EDGE_SYNC_KEY in $ENVF, then install a package:"
echo "  sudo -u $RUN_AS bash -c 'set -a; . $ENVF; set +a; cd $APP && $VENV/bin/python -m v1.edge.cli install <bundle.tar>'"
