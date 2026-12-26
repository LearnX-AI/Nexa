#!/usr/bin/env bash
# NEXA-M5-007: read-only security audit of a school edge node.
#
#   sudo bash security_audit.sh            # full report
#   sudo bash security_audit.sh --summary  # PASS/WARN/FAIL lines only
#
# Changes nothing. Prints settings, owners, modes and counts, never a secret's
# value. Each line is "PASS|WARN|FAIL|INFO <check-id> <text>"; the ids match
# the checklist in docs/architecture/NEXA-M5-007-edge-security.md.
set -u
SUMMARY=no; [ "${1:-}" = "--summary" ] && SUMMARY=yes
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 2; }
EDGE_ENV=${EDGE_ENV:-/etc/nexa-edge/edge.env}
V0_ENV=${V0_ENV:-/etc/nexa-v0/v0.env}
EDGE_HOME=${EDGE_HOME:-/var/lib/nexa-edge}
V0_HOME=${V0_HOME:-/opt/nexa-v0}
UNITS="nexa nexa-edge-gateway nexa-edge-knowledge ollama nexa-core-tunnel"
nfail=0; nwarn=0

r() {  # r LEVEL ID TEXT
  case "$1" in FAIL) nfail=$((nfail+1));; WARN) nwarn=$((nwarn+1));; esac
  if [ "$SUMMARY" = no ] || [ "$1" != INFO ]; then printf '%-4s %-6s %s\n' "$1" "$2" "$3"; fi
}
have() { command -v "$1" >/dev/null 2>&1; }
section() { [ "$SUMMARY" = no ] && printf '\n== %s\n' "$1"; return 0; }

section "node"
r INFO N0 "host $(hostname) | $(. /etc/os-release; echo "$PRETTY_NAME") | kernel $(uname -r) | model $( (tr -d '\0' </proc/device-tree/model) 2>/dev/null || echo n/a)"

section "OS updates (H1)"
if [ -f /var/run/reboot-required ]; then r WARN H1.1 "reboot required (kernel or library updates pending activation)"; else r PASS H1.1 "no reboot pending"; fi
up=$(apt list --upgradable 2>/dev/null | grep -c upgradable || true)
sec=$(apt list --upgradable 2>/dev/null | grep -ci -- '-security' || true)
if [ "${sec:-0}" -gt 0 ]; then r FAIL H1.2 "$sec security updates pending ($up updates in all)"; elif [ "${up:-0}" -gt 0 ]; then r WARN H1.2 "$up updates pending (none marked security)"; else r PASS H1.2 "packages up to date"; fi
if ! systemctl is-enabled -q unattended-upgrades 2>/dev/null || ! grep -qs 'Unattended-Upgrade "1"' /etc/apt/apt.conf.d/20auto-upgrades; then
  r WARN H1.3 "unattended security upgrades not enabled"
elif ! systemctl is-active -q apt-daily-upgrade.timer 2>/dev/null; then
  # Hutjena, 26 Dec 2026: enabled in apt, but the daily timer was off, so nothing ever ran.
  r FAIL H1.3 "unattended upgrades configured, but apt-daily-upgrade.timer is not running: they never trigger"
else r PASS H1.3 "unattended security upgrades enabled and scheduled"; fi
if grep -rqs 'trusted=yes' /etc/apt/sources.list /etc/apt/sources.list.d/; then r FAIL H1.4 "an apt source is marked trusted=yes (unsigned packages accepted)"; else r PASS H1.4 "all apt sources are signature-checked"; fi

section "accounts and admin boundary (H2)"
shells=$(awk -F: '$3>=1000 && $3<60000 && $7 !~ /(nologin|false)$/ {print $1}' /etc/passwd | tr '\n' ' ')
r INFO H2.0 "login accounts: ${shells:-none}"
sudoers=$(getent group sudo | cut -d: -f4)
r INFO H2.1 "sudo group: ${sudoers:-none}"
if grep -rhqs '^[^#].*NOPASSWD' /etc/sudoers /etc/sudoers.d/; then r WARN H2.2 "NOPASSWD sudo rule present in: $(grep -ls '^[^#].*NOPASSWD' /etc/sudoers /etc/sudoers.d/* 2>/dev/null | tr '\n' ' ')"; else r PASS H2.2 "no NOPASSWD sudo rules"; fi
case "$(passwd -S root 2>/dev/null | awk '{print $2}')" in L|LK) r PASS H2.3 "root password locked";; *) r WARN H2.3 "root has a usable password";; esac
for u in $UNITS; do
  systemctl cat "$u" >/dev/null 2>&1 || continue
  usr=$(systemctl show -p User --value "$u"); usr=${usr:-root}
  if [ "$usr" = root ]; then lvl=WARN; elif id -nG "$usr" 2>/dev/null | grep -qw sudo; then lvl=FAIL; else lvl=PASS; fi
  shell=$(getent passwd "$usr" | cut -d: -f7)
  case "$shell" in */nologin|*/false) ;; *) [ "$lvl" = PASS ] && lvl=WARN;; esac
  r "$lvl" H2.4 "service $u runs as $usr (shell ${shell:-?}$(id -nG "$usr" 2>/dev/null | grep -qw sudo && echo ', in sudo group'))"
done

# H2.5: system folders must belong to root and not be writable by a group or others; otherwise an
# ordinary account can replace system programs (Hutjena, 26 Dec 2026: /etc, /usr, /usr/sbin, /usr/lib and the
# kernel modules belonged to the 'nvidia' account).
bad=""
for d in /etc /etc/init.d /etc/systemd/system /usr /usr/bin /usr/sbin /usr/lib /usr/local /usr/local/bin /boot /opt; do
  [ -e "$d" ] || continue
  o=$(stat -c '%U' "$d"); m=$(stat -c '%a' "$d")
  if [ -L "$d" ]; then continue; fi
  if [ "$o" != root ] || [ $((0$m & 022)) -ne 0 ]; then bad="$bad $d($o:$m)"; fi
done
km=$(find /usr/lib/modules /lib/modules -xdev ! -user root 2>/dev/null | wc -l)
[ "$km" -gt 0 ] && bad="$bad kernel-modules($km not root)"
kb=$(find /boot -xdev ! -user root 2>/dev/null | wc -l)
[ "$kb" -gt 0 ] && bad="$bad boot-files($kb not root: kernel and boot settings)"
[ -n "$bad" ] && r FAIL H2.5 "system folders not owned by root or writable by others:$bad" || r PASS H2.5 "system folders and kernel modules belong to root"
# H2.6: a service that starts as root must not run a program that another account can change. Only the program
# itself (symbolic links followed: /bin, /sbin and /usr/bin/python3 are links) and its folder are checked.
for u in $(systemctl list-unit-files --type=service --state=enabled --no-legend 2>/dev/null | awk '{print $1}'); do
  [ -z "$(systemctl show -p User --value "$u" 2>/dev/null)" ] || continue
  for f in $(systemctl show -p ExecStart --value "$u" 2>/dev/null | sed -n 's/.*path=\([^ ;]*\).*/\1/p' | sort -u); do
    f=$(readlink -f "$f" 2>/dev/null) || continue
    [ -e "$f" ] || continue
    for x in "$f" "$(dirname "$f")"; do
      o=$(stat -c '%U' "$x"); m=$(stat -c '%a' "$x")
      if [ "$o" != root ] || [ $((0$m & 022)) -ne 0 ]; then r FAIL H2.6 "$u runs as root from $x, which $o or others can change ($o $m)"; fi
    done
  done
done
r INFO H2.6 "checked the files root services start from"

section "SSH (H3)"
if have sshd; then
  T=$(sshd -T 2>/dev/null)
  v() { echo "$T" | awk -v k="$1" '$1==k{print $2; exit}'; }
  [ "$(v permitrootlogin)" = no ] && r PASS H3.1 "root login over SSH disabled" || r FAIL H3.1 "PermitRootLogin $(v permitrootlogin)"
  [ "$(v passwordauthentication)" = no ] && r PASS H3.2 "password login disabled (keys only)" || r WARN H3.2 "password login enabled"
  [ "$(v kbdinteractiveauthentication)" = no ] && r PASS H3.3 "keyboard-interactive login disabled" || r WARN H3.3 "keyboard-interactive login enabled"
  [ "$(v x11forwarding)" = no ] && r PASS H3.4 "X11 forwarding off" || r WARN H3.4 "X11 forwarding on"
  mat=$(v maxauthtries); [ "${mat:-6}" -le 4 ] && r PASS H3.5 "MaxAuthTries $mat" || r WARN H3.5 "MaxAuthTries ${mat:-6} (4 or fewer recommended)"
  al=$(echo "$T" | awk '$1=="allowusers"||$1=="allowgroups"{print $1"="$2}' | tr '\n' ' ')
  [ -n "$al" ] && r PASS H3.6 "SSH limited to: $al" || r WARN H3.6 "no AllowUsers/AllowGroups: any account with a key or password may log in"
  for h in $(awk -F: '$3>=1000 && $3<60000 {print $6}' /etc/passwd) /root; do
    f="$h/.ssh/authorized_keys"; [ -f "$f" ] || continue
    r INFO H3.7 "$f: $(grep -cvE '^\s*(#|$)' "$f") keys, $(stat -c '%U %a' "$f")"
  done
else r INFO H3.0 "sshd not installed"; fi

section "network exposure and firewall (H4)"
if have ufw && ufw status 2>/dev/null | grep -q 'Status: active'; then
  r PASS H4.1 "ufw active: $(ufw status | grep -c ALLOW) allow rules, default $(ufw status verbose | awk -F': ' '/Default/{print $2}')"
elif have nft && [ "$(nft list ruleset 2>/dev/null | grep -c 'policy drop')" -gt 0 ]; then r PASS H4.1 "nftables with a drop policy"
else r FAIL H4.1 "no host firewall active (ufw inactive, no nftables drop policy)"; fi
ss -H -tlnp 2>/dev/null | while read -r _ _ _ addr _ proc; do
  p=$(echo "$proc" | sed -n 's/.*(("\([^"]*\)".*/\1/p')
  case "$addr" in
    127.*|'[::1]'*|localhost*) [ "$SUMMARY" = no ] && printf '%-4s %-6s %s\n' INFO H4.2 "local only: $addr ($p)";;
    *) printf '%-4s %-6s %s\n' WARN H4.2 "listens on the network: $addr ($p)";;
  esac
done
nexp=$(ss -H -tlnp 2>/dev/null | awk '{print $4}' | grep -vcE '^(127\.|\[::1\])' || true)
r INFO H4.3 "$nexp TCP ports reachable from the network (firewall rules decide who can reach them)"

section "secrets at rest (H5)"
chk() {  # chk FILE MAXMODE: must exist, not world-readable, owned by root
  f=$1; [ -e "$f" ] || { r INFO H5.0 "$f not present"; return; }
  m=$(stat -c '%a' "$f"); o=$(stat -c '%U:%G' "$f")
  if [ $((0$m & 07)) -ne 0 ]; then r FAIL H5.1 "$f is world-accessible ($o $m)"
  elif [ "${o%%:*}" != root ]; then r WARN H5.1 "$f owned by ${o%%:*}, not root ($o $m)"
  else r PASS H5.1 "$f $o $m"; fi
}
chk "$EDGE_ENV"; chk "$V0_ENV"
for f in /etc/nexa/*.env /etc/nexa-edge/*.env /etc/nexa-v0/*.env; do [ -e "$f" ] && [ "$f" != "$EDGE_ENV" ] && [ "$f" != "$V0_ENV" ] && chk "$f"; done
for d in "$EDGE_HOME/identity" "$EDGE_HOME" "$V0_HOME/uploads"; do
  # Others may traverse (x: the chat opens revocations.json by path) but not list or read (r) or write (w).
  [ -d "$d" ] && { m=$(stat -c '%a' "$d"); [ $((0$m & 06)) -ne 0 ] && r WARN H5.2 "$d is world-readable ($(stat -c '%U:%G %a' "$d"))" || r PASS H5.2 "$d $(stat -c '%U:%G %a' "$d")"; }
done
for h in $(awk -F: '$3>=1000 && $3<60000 {print $6}' /etc/passwd) /root; do
  for k in "$h"/.ssh/id_* "$h"/.ssh/nexa_*; do
    [ -f "$k" ] || continue; case "$k" in *.pub) continue;; esac
    m=$(stat -c '%a' "$k"); [ $((0$m & 077)) -ne 0 ] && r FAIL H5.3 "private key $k readable by others ($m)" || r PASS H5.3 "private key $k $(stat -c '%U %a' "$k")"
    head -c 200 "$k" | grep -q ENCRYPTED && r INFO H5.3 "$k has a passphrase" || r INFO H5.3 "$k has no passphrase (needed for unattended use; protect by file mode and disk encryption)"
  done
done
hist=0
for h in $(awk -F: '$3>=1000 && $3<60000 {print $6}' /etc/passwd) /root; do
  for f in "$h"/.bash_history "$h"/.python_history; do
    [ -f "$f" ] && hist=$((hist + $(grep -cE '(KEY|TOKEN|SECRET|PASSWORD)[A-Z_]*=[^[:space:]$]{12,}|sk-[A-Za-z0-9_-]{20,}' "$f" 2>/dev/null || true)))
  done
done
[ "$hist" -gt 0 ] && r WARN H5.4 "$hist shell-history lines look like a secret typed on the command line (values not shown)" || r PASS H5.4 "no secrets found in shell history"
left=$(find /tmp /var/tmp -maxdepth 2 \( -name 'nexa-rel*' -o -name 'nexa-transfer*' -o -name '*.env' -o -name '*bundle*.tar' \) 2>/dev/null | wc -l)
[ "$left" -gt 0 ] && r WARN H5.5 "$left NEXA release/transfer leftovers in /tmp or /var/tmp" || r PASS H5.5 "no release or transfer leftovers in /tmp"
wr=$(find "$EDGE_HOME" "$V0_HOME/uploads" -xdev -type f -perm -o+r ! -name revocations.json ! -path '*/packages/*' 2>/dev/null | wc -l)
[ "$wr" -gt 0 ] && r WARN H5.7 "$wr data files readable by every account (outbox, inbox, identity, uploads)" || r PASS H5.7 "data files readable only by their service"
ww=$(find /etc/nexa* /opt/nexa* "$EDGE_HOME" -xdev -perm -o+w ! -type l 2>/dev/null | wc -l)
[ "$ww" -gt 0 ] && r FAIL H5.6 "$ww world-writable files or directories under NEXA paths" || r PASS H5.6 "no world-writable NEXA files"

section "disk and data protection (H6)"
if lsblk -o FSTYPE 2>/dev/null | grep -q crypto_LUKS; then r PASS H6.1 "LUKS-encrypted volume present"
else r WARN H6.1 "no encrypted volume: a stolen node's disk can be read (learner chats, keys)"; fi
sw=$(swapon --show=NAME --noheadings 2>/dev/null | tr '\n' ' ')
r INFO H6.2 "swap: ${sw:-none}"
r INFO H6.3 "data: edge $(du -sh "$EDGE_HOME" 2>/dev/null | cut -f1), v0 uploads $(du -sh "$V0_HOME/uploads" 2>/dev/null | cut -f1)"

section "boot integrity (H7)"
if have mokutil; then st=$(mokutil --sb-state 2>/dev/null | head -1); r INFO H7.1 "UEFI Secure Boot: ${st:-unknown}"
elif [ -e /proc/device-tree/model ]; then r INFO H7.1 "Jetson: secure boot is set by fusing at the factory or by NVIDIA tools; record its state in the checklist"
else r INFO H7.1 "secure boot state unknown"; fi
grep -qs 'GRUB_PASSWORD\|password_pbkdf2' /etc/grub.d/* /boot/grub/grub.cfg 2>/dev/null && r PASS H7.2 "bootloader password set" || r INFO H7.2 "no bootloader password (physical access can change boot options)"

section "service sandboxing (H8)"
for u in nexa nexa-edge-gateway nexa-edge-knowledge; do
  systemctl cat "$u" >/dev/null 2>&1 || continue
  s=$(systemd-analyze security "$u" 2>/dev/null | awk '/Overall exposure level/{print $(NF-1), $NF}')
  case "$s" in *UNSAFE*|*EXPOSED*) r WARN H8.1 "$u exposure: $s";; "") r INFO H8.1 "$u exposure: n/a";; *) r PASS H8.1 "$u exposure: $s";; esac
done

section "logging and time (H9)"
[ -d /var/log/journal ] && r PASS H9.1 "journal is persistent (survives reboot)" || r WARN H9.1 "journal is in memory only: logs are lost on reboot"
r INFO H9.2 "journal size $(journalctl --disk-usage 2>/dev/null | grep -o '[0-9.]*[KMG]' | head -1)"
systemctl is-active -q auditd 2>/dev/null && r PASS H9.3 "auditd running" || r INFO H9.3 "auditd not running (optional; journal records sudo and SSH logins)"
fl=$(journalctl -q --since "-7 days" _COMM=sshd 2>/dev/null | grep -c 'Failed password\|Invalid user' || true)
r INFO H9.4 "failed SSH logins in 7 days: $fl"
su7=$(journalctl -q --since "-7 days" _COMM=sudo 2>/dev/null | grep -c 'COMMAND=' || true)
r INFO H9.5 "sudo commands in 7 days: $su7"
[ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" = yes ] && r PASS H9.6 "clock synchronised (sign-in tokens depend on it)" || r WARN H9.6 "clock not NTP-synchronised"

section "recovery (H10)"
[ -f "$EDGE_HOME/identity/revocations.json" ] && r PASS H10.1 "revocations file present" || r INFO H10.1 "no revocations file yet"
ls "$EDGE_HOME"/packages 2>/dev/null | grep -q . && r PASS H10.2 "knowledge packages kept locally for reinstall" || r INFO H10.2 "no local package store found"

echo
echo "RESULT $nfail FAIL, $nwarn WARN"
