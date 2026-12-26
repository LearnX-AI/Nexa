#!/usr/bin/env bash
# NEXA-M5-007: harden a school edge node. Shows its plan unless --apply is given.
#
#   sudo bash harden.sh basics             # show what would change
#   sudo bash harden.sh basics --apply     # logs, unused services, SSH, permissions, security updates
#   sudo bash harden.sh firewall           # show the rules
#   sudo bash harden.sh firewall --apply   # turn the firewall on; it turns itself OFF after 5 minutes...
#   sudo bash harden.sh firewall-confirm   # ...unless you confirm here that the chat and SSH still work
#   sudo bash harden.sh tunnel [--apply]   # move the core tunnel from the admin account to nexa-edge
#
# Settings (environment), with the Hutjena defaults:
#   ADMIN_SOURCES  where SSH may come from            "10.10.50.10"   (space-separated IPs or CIDRs)
#   CHAT_SOURCES   who may reach the chat (8000)      "10.10.50.0/24" (the LAN, incl. the Cloudflare connector)
#   LMS_SOURCES    who may reach knowledge (8103)     "10.10.50.10"   (the school LMS server)
#   ADMIN_USERS    accounts allowed to log in by SSH  members of the sudo group
#   KEYS_ONLY=yes  also turn SSH passwords off (only if every ADMIN_USER has an authorized key)
set -u
CMD=${1:-help}; APPLY=no; [ "${2:-}" = "--apply" ] && APPLY=yes
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 2; }
# Settings from the last apply on this node (NEXA-M5-009: kept in the node profile at core, so a rebuild
# restores them); the environment overrides them.
SAVED=/etc/nexa-edge/harden.env
for k in ADMIN_SOURCES CHAT_SOURCES LMS_SOURCES ADMIN_USERS KEYS_ONLY; do
  if [ -z "${!k:-}" ] && [ -f "$SAVED" ]; then v=$(sed -n "s/^$k=\"\{0,1\}\([^\"]*\)\"\{0,1\}$/\1/p" "$SAVED" | tail -1); [ -n "$v" ] && export "$k=$v"; fi
done
ADMIN_SOURCES=${ADMIN_SOURCES:-10.10.50.10}
CHAT_SOURCES=${CHAT_SOURCES:-10.10.50.0/24}
LMS_SOURCES=${LMS_SOURCES:-10.10.50.10}
ADMIN_USERS=${ADMIN_USERS:-$(getent group sudo | cut -d: -f4 | tr ',' ' ')}
EDGE_HOME=${EDGE_HOME:-/var/lib/nexa-edge}
V0_HOME=${V0_HOME:-/opt/nexa-v0}
ROLLBACK_S=${ROLLBACK_S:-300}

do_() {  # do_ DESCRIPTION COMMAND...: print, and run when applying
  echo "  - $1"
  if [ "$APPLY" = yes ]; then shift; "$@" || { echo "    FAILED: $*"; return 1; }; fi
}

basics() {
  echo "== H9.1 keep logs across reboots (journal capped at 500 MB)"
  do_ "journald: Storage=persistent, SystemMaxUse=500M" bash -c '
    mkdir -p /etc/systemd/journald.conf.d /var/log/journal
    printf "[Journal]\nStorage=persistent\nSystemMaxUse=500M\n" > /etc/systemd/journald.conf.d/60-nexa.conf
    systemd-tmpfiles --create --prefix /var/log/journal && systemctl restart systemd-journald'

  echo "== H4.2 stop network services a NEXA node does not use"
  for u in cups.service cups-browsed.service cups.socket cups.path rpcbind.service rpcbind.socket; do
    systemctl list-unit-files "$u" >/dev/null 2>&1 && systemctl list-unit-files "$u" | grep -q "$u" || continue
    do_ "stop, disable and mask $u" bash -c "systemctl stop '$u' 2>/dev/null; systemctl disable '$u' 2>/dev/null; systemctl mask '$u'"
  done

  echo "== H3 SSH: no root login, no X11, 3 tries, only: ${ADMIN_USERS:-?}"
  [ -n "$ADMIN_USERS" ] || { echo "  ADMIN_USERS is empty: refusing to limit SSH logins"; return 1; }
  pw="# PasswordAuthentication unchanged (set KEYS_ONLY=yes once every admin has a key)"
  if [ "${KEYS_ONLY:-no}" = yes ]; then
    for u in $ADMIN_USERS; do
      h=$(getent passwd "$u" | cut -d: -f6)
      [ -s "$h/.ssh/authorized_keys" ] || { echo "  KEYS_ONLY refused: $u has no authorized key (you would be locked out)"; return 1; }
    done
    pw="PasswordAuthentication no"
  fi
  # 01- so it is read before other drop-ins: for sshd the first value given wins.
  conf="PermitRootLogin no
X11Forwarding no
MaxAuthTries 3
AllowUsers $ADMIN_USERS
$pw"
  do_ "write /etc/ssh/sshd_config.d/01-nexa-hardening.conf, test it, reload sshd (open sessions stay)" bash -c "
    printf '%s\n' \"$conf\" > /etc/ssh/sshd_config.d/01-nexa-hardening.conf.new
    mv /etc/ssh/sshd_config.d/01-nexa-hardening.conf.new /etc/ssh/sshd_config.d/01-nexa-hardening.conf
    if sshd -t; then systemctl reload ssh; else rm -f /etc/ssh/sshd_config.d/01-nexa-hardening.conf; echo 'sshd -t failed: change removed'; exit 1; fi"

  echo "== H5.2/H5.7 data readable only by its service (the chat may still open revocations.json)"
  do_ "$EDGE_HOME and its identity folder: traverse only for others (711)" bash -c "
    chmod 711 '$EDGE_HOME'; [ -d '$EDGE_HOME/identity' ] && chmod 711 '$EDGE_HOME/identity'; true"
  do_ "files under $EDGE_HOME: no access for others (except revocations.json and packages)" bash -c "
    find '$EDGE_HOME' -xdev -type f ! -name revocations.json ! -path '*/packages/*' -perm /o+rwx -exec chmod o-rwx {} +"
  do_ "$V0_HOME/uploads: only the chat's account (750, files o-rwx)" bash -c "
    [ -d '$V0_HOME/uploads' ] && chmod 750 '$V0_HOME/uploads' && find '$V0_HOME/uploads' -type f -perm /o+rwx -exec chmod o-rwx {} +; true"

  echo "== H1.3 automatic Ubuntu security updates (no automatic reboot; NVIDIA L4T packages not included)"
  do_ "install unattended-upgrades if missing, enable daily security updates" bash -c '
    dpkg -s unattended-upgrades >/dev/null 2>&1 || DEBIAN_FRONTEND=noninteractive apt-get install -y -q unattended-upgrades
    printf "APT::Periodic::Update-Package-Lists \"1\";\nAPT::Periodic::Unattended-Upgrade \"1\";\n" > /etc/apt/apt.conf.d/20auto-upgrades
    systemctl enable --now unattended-upgrades
    # The daily timers trigger the updates; some images (Jetson) ship with them masked or disabled.
    systemctl unmask apt-daily.timer apt-daily-upgrade.timer apt-daily.service apt-daily-upgrade.service
    systemctl enable --now apt-daily.timer apt-daily-upgrade.timer'
  [ "$APPLY" = yes ] && echo "done. Re-run security_audit.sh to check." || echo "plan only: add --apply to make these changes"
}

firewall() {
  have_ts=no; ip link show tailscale0 >/dev/null 2>&1 && have_ts=yes
  echo "== H4.1/H4.3 firewall: deny incoming by default, allow only:"
  for s in $ADMIN_SOURCES; do echo "  - SSH 22 from $s"; done
  [ "$have_ts" = yes ] && echo "  - SSH 22 over the tailnet (tailscale0)"
  for s in $CHAT_SOURCES; do echo "  - chat 8000 from $s"; done
  for s in $LMS_SOURCES; do echo "  - knowledge 8103 from $s"; done
  echo "  (Ollama 11434, model gateway 8100, MariaDB 3306 and the core tunnel 18103 listen on this node only;"
  echo "   outgoing traffic is not restricted, so sync, updates and the core tunnel keep working)"
  [ "$APPLY" = yes ] || { echo "plan only: add --apply. The firewall then turns itself off after ${ROLLBACK_S}s unless confirmed."; return 0; }
  command -v ufw >/dev/null || DEBIAN_FRONTEND=noninteractive apt-get install -y -q ufw
  ufw --force reset >/dev/null
  ufw default deny incoming >/dev/null; ufw default allow outgoing >/dev/null
  for s in $ADMIN_SOURCES; do ufw allow proto tcp from "$s" to any port 22 comment 'NEXA admin SSH' >/dev/null; done
  [ "$have_ts" = yes ] && ufw allow in on tailscale0 proto tcp to any port 22 comment 'NEXA admin SSH (tailnet)' >/dev/null
  for s in $CHAT_SOURCES; do ufw allow proto tcp from "$s" to any port 8000 comment 'NEXA chat' >/dev/null; done
  for s in $LMS_SOURCES; do ufw allow proto tcp from "$s" to any port 8103 comment 'NEXA knowledge (LMS)' >/dev/null; done
  systemctl stop nexa-fw-rollback.timer nexa-fw-rollback.service 2>/dev/null
  systemd-run --quiet --on-active="$ROLLBACK_S" --unit=nexa-fw-rollback /usr/sbin/ufw --force disable
  ufw --force enable >/dev/null
  ufw status numbered
  echo
  echo "FIREWALL ON. It turns itself OFF in ${ROLLBACK_S}s unless you confirm."
  echo "Now check from another window: a new SSH login works, and the chat answers in the LMS."
  echo "Then: sudo bash harden.sh firewall-confirm"
}

tunnel() {
  # Move nexa-core-tunnel from an admin account (as set up by hand in M5-004) to the service account, with the
  # key and SSH settings in /etc/nexa-edge/tunnel. Values are read from the old account's ~/.ssh/config.
  FROM=${TUNNEL_FROM:-$(systemctl show -p User --value nexa-core-tunnel 2>/dev/null)}
  TO=${NEXA_EDGE_USER:-nexa-edge}
  D=/etc/nexa-edge/tunnel
  [ "$FROM" = "$TO" ] && [ -f "$D/ssh_config" ] && { echo "tunnel already runs as $TO from $D"; return 0; }
  id "$TO" >/dev/null 2>&1 || { echo "account $TO does not exist yet: run install.sh first"; return 1; }
  H=$(getent passwd "$FROM" | cut -d: -f6); C="$H/.ssh/config"
  [ -n "$FROM" ] && [ -r "$C" ] || { echo "no tunnel settings found (account '${FROM:-?}', $C)"; return 1; }
  hv() {  # hv HOST KEY: value from the old ssh config
    awk -v h="$1" -v k="$2" 'tolower($1)=="host"{inh=($2==h)} inh && tolower($1)==tolower(k){print $2; exit}' "$C"
  }
  JH=$(hv nexa-jump HostName); JU=$(hv nexa-jump User); CH=$(hv nexa-core HostName); CU=$(hv nexa-core User)
  KEY=$(hv nexa-core IdentityFile); KEY=${KEY/#\~/$H}
  for v in JH JU CH CU KEY; do [ -n "${!v}" ] || { echo "missing $v in $C"; return 1; }; done
  [ -f "$KEY" ] && [ -f "$H/.ssh/known_hosts" ] || { echo "key or known_hosts missing for $FROM"; return 1; }
  echo "== tunnel: $FROM -> $TO, settings to $D (jump $JU@$JH, core $CU@$CH)"
  echo "  - copy the tunnel key and known hosts to $D (root:$TO 640; the service can use, not change them)"
  echo "  - install the sandboxed unit (User=$TO); restore the old unit if the tunnel is not up within 60 s"
  [ "$APPLY" = yes ] || { echo "plan only: add --apply"; return 0; }
  install -d -m 750 -o root -g "$TO" "$D"
  install -m 640 -o root -g "$TO" "$KEY" "$D/id_tunnel"
  install -m 640 -o root -g "$TO" "$H/.ssh/known_hosts" "$D/known_hosts"
  cat > "$D/ssh_config" <<CONF
# NEXA core tunnel (M5-004), written by harden.sh tunnel. Read-only for the service account.
Host *
  IdentitiesOnly yes
  IdentityFile $D/id_tunnel
  UserKnownHostsFile $D/known_hosts
  StrictHostKeyChecking yes
  UpdateHostKeys no
  BatchMode yes
Host nexa-jump
  HostName $JH
  User $JU
Host nexa-core
  HostName $CH
  User $CU
  ProxyCommand /usr/bin/ssh -F $D/ssh_config -W %h:%p nexa-jump
  ServerAliveInterval 15
  ServerAliveCountMax 3
  ExitOnForwardFailure yes
CONF
  chown root:"$TO" "$D/ssh_config"; chmod 640 "$D/ssh_config"
  U=/etc/systemd/system/nexa-core-tunnel.service
  cp -p "$U" "$U.bak-m5-007"
  install -m 644 "$(dirname "$0")/nexa-core-tunnel.service" "$U"
  sed -i "s/^User=.*/User=$TO/" "$U"
  systemctl daemon-reload && systemctl restart nexa-core-tunnel
  for _ in $(seq 1 12); do
    sleep 5
    if curl -s -m 5 http://127.0.0.1:18103/health >/dev/null; then echo "tunnel up as $TO"; systemctl show -p User,ActiveState nexa-core-tunnel; return 0; fi
  done
  echo "tunnel did not come up as $TO: restoring the old unit (journalctl -u nexa-core-tunnel -n 30)"
  mv "$U.bak-m5-007" "$U"; systemctl daemon-reload && systemctl restart nexa-core-tunnel
  return 1
}

save_settings() {
  [ "$APPLY" = yes ] || return 0
  mkdir -p /etc/nexa-edge
  printf 'ADMIN_SOURCES="%s"\nCHAT_SOURCES="%s"\nLMS_SOURCES="%s"\nADMIN_USERS="%s"\nKEYS_ONLY="%s"\n' \
    "$ADMIN_SOURCES" "$CHAT_SOURCES" "$LMS_SOURCES" "$ADMIN_USERS" "${KEYS_ONLY:-no}" > "$SAVED"
  chmod 644 "$SAVED"
}

case "$CMD" in
  basics) basics && save_settings ;;
  firewall) firewall && save_settings ;;
  tunnel) tunnel ;;
  firewall-confirm)
    systemctl stop nexa-fw-rollback.timer 2>/dev/null && echo "confirmed: the firewall stays on" || echo "no pending undo (already confirmed, or it already switched off)"
    ufw status | head -1 ;;
  *) sed -n '2,19p' "$0" ;;
esac
