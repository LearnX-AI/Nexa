#!/usr/bin/env bash
# NEXA-M5-009: rebuild a school node (new hardware or a factory-fresh one) to a known-good state.
#
#   sudo bash rebuild.sh <school> <step> [--profile expected-profile.json]
#
# Steps, in order (each can be re-run; each checks before it changes anything):
#   preflight  platform, network, disk: stops on anything that must be fixed by hand first
#   packages   operating-system packages
#   ollama     the pinned Ollama, its settings, and the models in models.json (digests checked)
#   edge       the NEXA edge services (install.sh) from the release this script came from
#   enrol      one-time code from core -> this node's core token and sync key (never typed, never shown)
#   tunnel     a NEW tunnel key made here; prints only the public key and where to add it
#   package    the school's signed knowledge package from core
#   v0         the school chat: code, pinned packages, database, settings (local secrets made here)
#   key        the school identity key, read from the school's Moodle over SSH, never shown
#   lessons    the school's lessons from the package into the chat's index
#   harden     firewall and SSH settings (from the profile when given)
#   validate   validate_restore.sh: prints RESULT known-good or the failures
#
# The profile is this node's configuration as core last received it (no secrets):
#   on core:  nexa profile --school <school> > <school>-profile.json   then copy it to the new node.
# Secrets are never copied from the old node: each is made again here, issued by core (enrol), or read
# from the school's Moodle over SSH straight into the settings file (key). See
# docs/architecture/NEXA-M5-009-backup-recovery-rebuild.md.
set -euo pipefail
SCHOOL=${1:?usage: sudo bash rebuild.sh <school> <step> [--profile file]}
STEP=${2:?step: preflight packages ollama edge enrol tunnel package v0 key lessons harden validate}
PROFILE=""
[ "${3:-}" = "--profile" ] && PROFILE=${4:?--profile needs a file}
[ "$(id -u)" = 0 ] || { echo "run as root (sudo)"; exit 1; }
case "$SCHOOL" in *[!a-z0-9_-]*|"") echo "bad school id"; exit 1;; esac

HERE=$(cd "$(dirname "$0")" && pwd)
SRC=$(cd "$HERE/../../.." && pwd)                    # release directory holding v1/ (and the v0 files)
APP=/opt/nexa-edge/app
EDGE_ENV=/etc/nexa-edge/edge.env
V0=/opt/nexa-v0
V0_ENV=/etc/nexa-v0/v0.env
TUN=/etc/nexa-edge/tunnel
L4T_EXPECTED="R36 (release), REVISION: 4.3"
CLI() { (set -a; . "$EDGE_ENV"; set +a; cd "$APP" && sudo -E -u nexa-edge /opt/nexa-edge/venv/bin/python -m v1.edge.cli "$@"); }
pf() { [ -n "$PROFILE" ] && jq -er "$1 // empty" "$PROFILE" 2>/dev/null || true; }
setenv() {  # setenv FILE KEY VALUE: replace or add one line, keeping owner and mode; the value is never printed
  local f=$1 k=$2 v=$3 t
  t=$(mktemp "$f.XXXX"); chmod --reference="$f" "$t"; chown --reference="$f" "$t"
  { grep -v "^$k=" "$f" || true; printf '%s=%s\n' "$k" "$v"; } > "$t"; mv "$t" "$f"
}
rand_hex() { head -c "$1" /dev/urandom | od -An -tx1 | tr -d ' \n'; }

case "$STEP" in
preflight)
  echo "== platform"; head -1 /etc/nv_tegra_release 2>/dev/null || echo "not a Jetson"
  if ! grep -qF "$L4T_EXPECTED" /etc/nv_tegra_release 2>/dev/null; then
    echo "WARNING: expected L4T $L4T_EXPECTED (JetPack 6.2.1). Flash that image first (runbook section 6.1)."
  fi
  echo "== network"
  ip route | grep '^default ' || { echo "FAIL: no gateway. Set the address first:"; \
    echo "  nmcli con mod '<connection>' ipv4.method manual ipv4.addresses $(pf .network.addresses) ipv4.gateway $(pf .network.gateway) ipv4.dns $(pf .network.dns)"; exit 2; }
  [ -n "$PROFILE" ] && echo "expected: $(jq -c .network "$PROFILE")"
  echo "== disk"; df -h / | tail -1
  [ "$(df --output=avail -k / | tail -1)" -gt 80000000 ] || { echo "FAIL: under 80 GB free"; exit 2; }
  echo "== time"; timedatectl show -p NTPSynchronized --value; timedatectl show -p Timezone --value
  [ "$(timedatectl show -p Timezone --value)" = Pacific/Port_Moresby ] || echo "set it: timedatectl set-timezone Pacific/Port_Moresby"
  echo "preflight done";;

packages)
  # python3-pip is not needed (each venv brings its own pip) and pulls python3-dev, which must match the exact
  # libexpat1 version: at Sogeri (28 Dec) the mirror listed a version it no longer had (404). Retry once with a
  # fresh list for the same reason.
  PKGS="mariadb-server openssh-client ufw jq curl git python3-venv sqlite3"
  apt-get update -q
  DEBIAN_FRONTEND=noninteractive apt-get install -y -q $PKGS || { sleep 60; apt-get update -q; \
    DEBIAN_FRONTEND=noninteractive apt-get install -y -q --fix-missing $PKGS; }
  apt-mark hold 'nvidia-l4t-*' >/dev/null      # L4T is updated only with a new JetPack image (NEXA-M5-007)
  echo "packages done";;

ollama)
  WANT=$(jq -r .ollama_version "$HERE/models.json")
  HAVE=$(ollama --version 2>/dev/null | awk '{print $NF}' || true)
  if [ "$HAVE" != "$WANT" ]; then curl -fsSL https://ollama.com/install.sh | OLLAMA_VERSION="$WANT" sh; fi
  install -d /etc/systemd/system/ollama.service.d
  install -m 644 "$HERE/ollama-nexa-edge.conf" /etc/systemd/system/ollama.service.d/nexa-edge.conf
  systemctl daemon-reload; systemctl enable --now ollama; systemctl restart ollama; sleep 5
  bad=0
  while read -r name digest; do
    got=$(ollama list | awk -v n="$name" '$1==n {print $2}')
    [ -n "$got" ] || { ollama pull "$name"; got=$(ollama list | awk -v n="$name" '$1==n {print $2}'); }
    if [ "$got" = "$digest" ]; then echo "PASS $name $got"; else echo "FAIL $name is $got, expected $digest"; bad=1; fi
  done < <(jq -r '.models[] | "\(.name) \(.digest)"' "$HERE/models.json")
  [ $bad = 0 ] || { echo "A model differs from the approved one: stop and ask (runbook section 6.4)."; exit 1; }
  echo "ollama done";;

edge)
  [ -f "$SRC/v1/edge/deploy/install.sh" ] || { echo "run from an unpacked release"; exit 1; }
  NEXA_RELEASE=${NEXA_RELEASE:-$(jq -r '.versions.code.release // empty' "${PROFILE:-/dev/null}" 2>/dev/null || true)} \
    bash "$SRC/v1/edge/deploy/install.sh" "$SCHOOL"
  echo "edge done";;

enrol)
  # The operator makes the code on core:  nexa enroll-code --school <school> --node <hostname>
  # It is typed here, not echoed, and is useless once used or after its time limit.
  grep -q '^NEXA_EDGE_CORE_URL=http' "$EDGE_ENV" || setenv "$EDGE_ENV" NEXA_EDGE_CORE_URL http://127.0.0.1:18103
  read -rsp "enrolment code: " CODE; echo
  (set -a; . "$EDGE_ENV"; set +a; cd "$APP" && /opt/nexa-edge/venv/bin/python -m v1.edge.cli enroll --code "$CODE" --env "$EDGE_ENV")
  unset CODE
  systemctl restart nexa-edge-gateway nexa-edge-knowledge
  echo "enrol done";;

tunnel)
  install -d -m 750 -o root -g nexa-edge "$TUN"
  if [ ! -f "$TUN/id_tunnel" ]; then
    ssh-keygen -q -t ed25519 -N '' -C "nexa-tunnel@$SCHOOL-$(hostname)" -f "$TUN/id_tunnel"
  fi
  chown nexa-edge:nexa-edge "$TUN/id_tunnel"; chmod 600 "$TUN/id_tunnel"
  JUMP=$(pf '.tunnel["nexa-jump"].hostname'); JUSER=$(pf '.tunnel["nexa-jump"].user')
  CORE=$(pf '.tunnel["nexa-core"].hostname'); CUSER=$(pf '.tunnel["nexa-core"].user')
  JUMP=${JUMP:-${NEXA_JUMP_HOST:?give --profile or NEXA_JUMP_HOST}}; JUSER=${JUSER:-${NEXA_JUMP_USER:-ubuntu}}
  CORE=${CORE:-${NEXA_CORE_HOST:?give --profile or NEXA_CORE_HOST}}; CUSER=${CUSER:-${NEXA_CORE_USER:-admin}}
  cat > "$TUN/ssh_config" <<EOF
Host nexa-jump
  HostName $JUMP
  User $JUSER
Host nexa-core
  HostName $CORE
  User $CUSER
  ProxyJump nexa-jump
Host *
  IdentityFile $TUN/id_tunnel
  IdentitiesOnly yes
  UserKnownHostsFile $TUN/known_hosts
  StrictHostKeyChecking yes
  ExitOnForwardFailure yes
  ServerAliveInterval 30
  ServerAliveCountMax 3
EOF
  chmod 644 "$TUN/ssh_config"
  if [ ! -s "$TUN/known_hosts" ]; then
    ssh-keyscan -t ed25519 "$JUMP" 2>/dev/null > "$TUN/known_hosts.new" || true
    echo "Host keys found (compare with runbook section 5 or the profile before trusting them):"
    ssh-keygen -lf "$TUN/known_hosts.new" || true
    [ -n "$PROFILE" ] && echo "profile: $(jq -c .tunnel.trusted_hosts "$PROFILE")"
    echo "The core host key is read through the jump host: add it with"
    echo "  ssh -J $JUSER@$JUMP -o UserKnownHostsFile=$TUN/known_hosts.new $CUSER@$CORE true   (answer yes only if the fingerprint matches)"
    echo "then: mv $TUN/known_hosts.new $TUN/known_hosts && chmod 644 $TUN/known_hosts"
  fi
  echo
  echo "== add this PUBLIC key (one line each; nothing secret leaves this node)"
  PUB=$(cat "$TUN/id_tunnel.pub")
  echo "jump host ($JUSER@$JUMP) ~/.ssh/authorized_keys:"
  echo "  restrict,port-forwarding,permitopen=\"$CORE:22\" $PUB"
  echo "core ($CUSER@$CORE) ~/.ssh/authorized_keys:"
  echo "  restrict,port-forwarding,permitopen=\"127.0.0.1:8103\" $PUB"
  install -m 644 "$HERE/nexa-core-tunnel.service" /etc/systemd/system/nexa-core-tunnel.service
  systemctl daemon-reload
  echo "and REMOVE the old node's line for $SCHOOL from both (if any). Then: systemctl enable --now nexa-core-tunnel"
  echo "tunnel done";;

package)
  CLI pull
  echo "package done";;

v0)
  [ -f "$HERE/v0-requirements.lock" ] || { echo "v0-requirements.lock missing from this release"; exit 1; }
  id nexa >/dev/null 2>&1 || useradd --system --create-home --home-dir /var/lib/nexa-v0 --shell /usr/sbin/nologin nexa
  install -d -o nexa -g nexa "$V0" "$V0/assets"
  for f in main.py index.html requirements.txt nexa_mysql_setup.sql; do install -o nexa -g nexa -m 644 "$SRC/$f" "$V0/$f"; done
  for f in "$SRC"/*.pdf; do install -o nexa -g nexa -m 644 "$f" "$V0/"; done          # national curriculum PDFs
  [ -x "$V0/venv/bin/python" ] || sudo -u nexa python3 -m venv "$V0/venv"
  sudo -u nexa "$V0/venv/bin/pip" install -q --no-deps -r "$HERE/v0-requirements.lock"   # exactly the locked set
  install -d -m 750 -o root -g nexa /etc/nexa-v0
  if [ ! -f "$V0_ENV" ]; then
    install -m 640 -o root -g nexa /dev/null "$V0_ENV"
    # A school whose Moodle does not sign sign-ins yet starts in legacy mode (NEXA_IDENTITY_MODE=legacy) and is
    # switched to assertion once it does (M5-005 section 10).
    printf 'NEXA_DB_HOST=127.0.0.1\nNEXA_IMAGES=off\nNEXA_IDENTITY_MODE=%s\nNEXA_SCHOOL_ID=%s\nNEXA_REVOCATIONS_FILE=/var/lib/nexa-edge/identity/revocations.json\n' "${NEXA_IDENTITY_MODE:-assertion}" "$SCHOOL" > "$V0_ENV"
  fi
  # Settings from the profile (non-secret values only; the profile has no secrets).
  if [ -n "$PROFILE" ]; then
    while IFS=$'\t' read -r k v; do setenv "$V0_ENV" "$k" "$v"; done < <(jq -r '.v0_env // {} | to_entries[] | "\(.key)\t\(.value)"' "$PROFILE")
  fi
  # Local secrets: made here, never copied. The chat history database starts empty (learner chats stay local; RPO).
  grep -q '^NEXA_DB_PASSWORD=' "$V0_ENV" || setenv "$V0_ENV" NEXA_DB_PASSWORD "$(rand_hex 24)"
  grep -q '^NEXA_INGEST_TOKEN=' "$V0_ENV" || setenv "$V0_ENV" NEXA_INGEST_TOKEN "$(rand_hex 32)"
  systemctl enable --now mariadb
  mysql -e "CREATE DATABASE IF NOT EXISTS nexa_ai CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
  ( set +x; PW=$(sed -n 's/^NEXA_DB_PASSWORD=//p' "$V0_ENV")
    mysql <<SQL
CREATE USER IF NOT EXISTS 'nexa_user'@'localhost' IDENTIFIED BY '$PW';
ALTER USER 'nexa_user'@'localhost' IDENTIFIED BY '$PW';
GRANT ALL PRIVILEGES ON nexa_ai.* TO 'nexa_user'@'localhost';
FLUSH PRIVILEGES;
SQL
  )
  mysql nexa_ai < "$V0/nexa_mysql_setup.sql"
  install -m 644 "$HERE/nexa-v0.service" /etc/systemd/system/nexa.service
  systemctl daemon-reload; systemctl enable nexa
  if grep -Eq '^(NEXA_ASSERTION_KEY=.|NEXA_IDENTITY_MODE=legacy)' "$V0_ENV"; then systemctl restart nexa
  else echo "next: the key step, then the chat starts"; fi
  echo "v0 done (the chat builds its curriculum index from the PDFs on first start: allow ~20 min)";;

key)
  # The school identity key lives in the school's Moodle (local_nexa_integration/assertion_key). It is read
  # over SSH and written straight into both settings files: never displayed, never in a file elsewhere.
  #   NEXA_LMS=hutjena@10.10.50.10 NEXA_MOODLE=/var/www/html/moodle3 sudo -E bash rebuild.sh hutjena key
  # NEXA_KEY_ROTATE=1 makes a NEW key here and sets it in Moodle instead (stolen or lost node: runbook 6.6).
  LMS=${NEXA_LMS:?NEXA_LMS=user@lms-host}; MOODLE=${NEXA_MOODLE:?NEXA_MOODLE=moodle directory on the LMS}
  CFG="sudo -S -p '' -u www-data php $MOODLE/admin/cli/cfg.php --component=local_nexa_integration --name=assertion_key"
  read -rsp "sudo password on $LMS (not shown, not kept): " PW; echo
  if [ "${NEXA_KEY_ROTATE:-0}" = 1 ]; then
    K=$(rand_hex 32)
    printf '%s\n%s\n' "$PW" "$K" | ssh -o BatchMode=no "$LMS" "read -r P; read -r K; printf '%s\n' \"\$P\" | $CFG --set=\"\$K\" >/dev/null"
  else
    K=$(printf '%s\n' "$PW" | ssh -o BatchMode=no "$LMS" "$CFG" | tr -d '\r\n ')
  fi
  unset PW
  [[ "$K" =~ ^[0-9a-f]{64}$ ]] || { unset K; echo "FAIL: did not get a valid key from Moodle (nothing changed)"; exit 1; }
  setenv "$V0_ENV" NEXA_ASSERTION_KEY "$K"; setenv "$EDGE_ENV" NEXA_ASSERTION_KEY "$K"; unset K
  systemctl restart nexa nexa-edge-gateway nexa-edge-knowledge
  echo "key done: written to both settings files (not shown)";;

lessons)
  python3 "$APP/v1/tools/edge_lessons_to_v0.py" --apply
  echo "lessons done";;

harden)
  # harden.sh's built-in defaults are Hutjena's addresses: a school without a profile must give its own.
  if [ -z "$PROFILE" ] && { [ -z "${ADMIN_SOURCES:-}" ] || [ -z "${CHAT_SOURCES:-}" ] || [ -z "${LMS_SOURCES:-}" ]; }; then
    echo "no profile: set ADMIN_SOURCES, CHAT_SOURCES and LMS_SOURCES for this school (runbook section 5)"; exit 1
  fi
  if [ -n "$PROFILE" ]; then
    while IFS=$'\t' read -r k v; do export "$k=$v"; done < <(jq -r '.firewall.settings // {} | to_entries[] | "\(.key)\t\(.value)"' "$PROFILE")
  fi
  bash "$APP/v1/edge/deploy/harden.sh" basics --apply
  bash "$APP/v1/edge/deploy/harden.sh" firewall --apply
  echo "Check from another machine that the chat and SSH still work, then within 5 minutes:"
  echo "  sudo bash $APP/v1/edge/deploy/harden.sh firewall-confirm"
  echo "harden done";;

validate)
  bash "$APP/v1/edge/deploy/validate_restore.sh" ${PROFILE:+"$PROFILE"};;

*) echo "unknown step $STEP"; exit 1;;
esac
