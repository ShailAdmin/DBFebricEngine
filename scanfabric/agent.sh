#!/bin/sh
# Compliance and Security: looks at this Linux server and sends what it finds to your organisation. It changes no setting.
# It sends: names and versions of packages with security updates, SSH and kernel settings, open ports, and account names.
# It never sends passwords, keys, files or logs.
#
#   sudo sh scan-fabric.sh TOKEN              look now, and every night from now on
#   sudo sh scan-fabric.sh TOKEN --once       look now only
#   sudo sh scan-fabric.sh TOKEN --print      show what would be sent, and send nothing
#   sudo sh scan-fabric.sh --remove           stop looking every night, and delete the script
set -u
export LC_ALL=C PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH"
SERVICE="@@ADDRESS@@"
HOME_FILE=/usr/local/sbin/scan-fabric.sh TOKEN_FILE=/etc/scan-fabric.token CRON=/etc/cron.d/scan-fabric

[ "$(id -u)" = 0 ] || { echo "Run this with sudo." >&2; exit 1; }
[ "$(uname -s)" = Linux ] || { echo "This script is for Linux servers." >&2; exit 1; }
if [ "${1:-}" = --remove ]; then
  rm -f "$HOME_FILE" "$TOKEN_FILE" "$CRON"
  echo "Removed. Also delete the server on the Platforms page."
  exit 0
fi
MODE="${2:-}"
if [ "${1:-}" = --nightly ]; then TOKEN="$(cat "$TOKEN_FILE")"; MODE=--once; else TOKEN="${1:-}"; fi
case "$TOKEN" in sft_*) ;; *) echo "The token is missing. Copy the whole command from the Platforms page." >&2; exit 2 ;; esac

OUT="$(mktemp -d)" || exit 1
trap 'rm -rf "$OUT"' EXIT
part() { printf '\n=== %s\n' "$1"; }
have() { command -v "$1" >/dev/null 2>&1; }

{
  part version; echo 1
  part host; hostname
  part machine; cat /etc/machine-id 2>/dev/null
  part os; cat /etc/os-release 2>/dev/null
  part kernel; uname -r
  part uptime; cut -d. -f1 /proc/uptime

  # Security updates, as the system's own package manager knows them.
  if have apt-get; then
    part apt
    if timeout 180 apt-get update -qq >/dev/null 2>&1; then echo fresh; else echo stale; fi
    timeout 120 apt-get -s -o Debug::NoLocking=true dist-upgrade 2>/dev/null | grep '^Inst '
    part apt-auto; apt-config dump APT::Periodic::Unattended-Upgrade 2>/dev/null
  elif have dnf || have yum; then
    M=dnf; have dnf || M=yum
    part rpm
    if timeout 240 "$M" -q updateinfo list --security > "$OUT/updates" 2>/dev/null; then echo fresh; else echo stale; fi
    cat "$OUT/updates"
    part rpm-auto; for t in dnf-automatic.timer dnf-automatic-install.timer dnf5-automatic.timer yum-cron.service; do systemctl is-enabled "$t" 2>/dev/null; done
  elif have zypper; then
    part zypper
    if timeout 240 zypper -q --non-interactive list-patches --category security > "$OUT/updates" 2>/dev/null; then echo fresh; else echo stale; fi
    cat "$OUT/updates"
  fi
  part reboot; [ -e /var/run/reboot-required ] && echo yes; have needs-restarting && { needs-restarting -r >/dev/null 2>&1; [ $? = 1 ] && echo yes; }

  part sshd; have sshd && sshd -T 2>/dev/null | grep -Ei '^(port|permitrootlogin|passwordauthentication|kbdinteractiveauthentication|permitemptypasswords|x11forwarding|maxauthtries|ciphers|macs) '
  part sysctl; for k in net.ipv4.conf.all.accept_redirects net.ipv4.conf.all.accept_source_route net.ipv4.tcp_syncookies kernel.randomize_va_space fs.protected_symlinks fs.protected_hardlinks kernel.dmesg_restrict; do echo "$k=$(sysctl -n "$k" 2>/dev/null)"; done
  part listen; have ss && ss -Hltnp 2>/dev/null | sed -E 's/,fd=[0-9]+//g; s/pid=[0-9]+//g'
  part firewall
  have ufw && ufw status 2>/dev/null | head -1
  have firewall-cmd && firewall-cmd --state 2>/dev/null
  have nft && echo "nft-rules $(nft list ruleset 2>/dev/null | grep -Ec '(hook input|policy drop| drop| reject)')"
  have iptables && echo "iptables-input $(iptables -S INPUT 2>/dev/null | grep -Ec '(-P INPUT DROP|-j (DROP|REJECT))')"

  part uid0; awk -F: '$3==0{print $1}' /etc/passwd
  part empty; awk -F: '$2==""{print $1}' /etc/shadow 2>/dev/null
  part weakhash; awk -F: '$2 ~ /^\$1\$/ || ($2 !~ /^[$!*]/ && length($2)==13){print $1}' /etc/shadow 2>/dev/null
  part sudo; grep -rhEs '^[^#]*NOPASSWD' /etc/sudoers /etc/sudoers.d | sed -E 's/[[:space:]]+/ /g' | head -50
  part modes; for f in /etc/passwd /etc/shadow /etc/group /etc/gshadow /etc/ssh/sshd_config /etc/crontab; do [ -e "$f" ] && stat -c '%a %U %n' "$f"; done
  part worldwrite; timeout 60 find /etc /usr/local /opt /root -xdev -type f -perm -0002 2>/dev/null | head -50
  part time; for s in chronyd chrony systemd-timesyncd ntpd ntp ntpsec; do systemctl is-active "$s" 2>/dev/null; done
  part audit; systemctl is-active auditd 2>/dev/null
  part mac; have getenforce && echo "selinux $(getenforce 2>/dev/null)"; [ -r /sys/kernel/security/apparmor/profiles ] && echo "apparmor $(grep -c '(enforce)' /sys/kernel/security/apparmor/profiles)"
  part disk; lsblk -rno TYPE 2>/dev/null | sort -u
  part docker; [ -S /var/run/docker.sock ] && stat -c '%a' /var/run/docker.sock; getent group docker | cut -d: -f4
  part end
} > "$OUT/report" 2>/dev/null

if [ "$MODE" = --print ]; then cat "$OUT/report"; exit 0; fi

send() {
  if have curl; then
    # The token goes in through a file, so that other users of this server cannot see it in the list of programs.
    printf 'header = "Authorization: Bearer %s"\n' "$TOKEN" > "$OUT/auth"
    curl -sS --max-time 60 -K "$OUT/auth" -H 'Content-Type: text/plain' --data-binary "@$OUT/report" "$SERVICE/agent/report"
  elif have wget; then
    printf 'header = Authorization: Bearer %s\n' "$TOKEN" > "$OUT/auth"
    WGETRC="$OUT/auth" wget -qO- --content-on-error --timeout=60 --header='Content-Type: text/plain' --post-file="$OUT/report" "$SERVICE/agent/report"
  else
    echo "curl or wget is needed." >&2; return 1
  fi
}
ANSWER="$(send)" || { echo "The report could not be sent to $SERVICE." >&2; exit 1; }
echo "$ANSWER"
case "$ANSWER" in Thanks*) ;; *) exit 1 ;; esac

if [ "$MODE" != --once ]; then
  # A copy of this file runs every night. When it was piped into sh there is no file, so it is fetched again.
  if [ -f "$0" ] && grep -q '^SERVICE=' "$0" 2>/dev/null; then cp "$0" "$OUT/copy"; elif have curl; then curl -fsS "$SERVICE/agent.sh" -o "$OUT/copy"; else wget -qO "$OUT/copy" "$SERVICE/agent.sh"; fi
  [ -s "$OUT/copy" ] || { echo "The nightly look could not be set up." >&2; exit 1; }
  install -m 700 "$OUT/copy" "$HOME_FILE"
  (umask 077; printf '%s\n' "$TOKEN" > "$TOKEN_FILE")
  if [ -d /etc/cron.d ]; then
    printf 'PATH=/usr/sbin:/usr/bin:/sbin:/bin\n%s %s * * * root %s --nightly >/dev/null 2>&1\n' "$(($(cksum < /etc/machine-id | cut -d' ' -f1) % 60))" "$(($(cksum < /etc/machine-id | cut -d' ' -f1) % 5 + 1))" "$HOME_FILE" > "$CRON"
    echo "This server reports every night from now on. To stop: sudo sh $HOME_FILE --remove"
  else
    echo "cron is not installed, so this server reports only when you run: sudo sh $HOME_FILE --nightly"
  fi
fi
