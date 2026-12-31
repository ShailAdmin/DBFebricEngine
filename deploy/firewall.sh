#!/usr/bin/env bash
# Keeps the hosted service (user dbfabric-saas) away from this server's own network, whatever a driver does.
# systemd runs it as root before each start of dbfabric-saas. Replies to visitors and DNS keep working.
set -u
command -v nft >/dev/null || { echo "nftables is not installed, so only the app's own checks protect the internal network." >&2; exit 0; }
USER_ID="$(id -u dbfabric-saas)" || exit 1
ALLOW4="" ALLOW6=""
IFS=', ' read -ra NETS <<<"${DBFABRIC_ALLOW_NETWORKS:-}"
for n in "${NETS[@]}"; do
  case "$n" in "") ;; *:*) ALLOW6+="ip6 daddr $n accept;" ;; *) ALLOW4+="ip daddr $n accept;" ;; esac
done
nft -f - <<NFT || echo "The firewall rule could not be set, so only the app's own checks protect the internal network." >&2
table inet dbfabric_saas
delete table inet dbfabric_saas
table inet dbfabric_saas {
  chain output {
    type filter hook output priority 0; policy accept;
    meta skuid != $USER_ID accept
    ct state established,related accept
    meta l4proto { tcp, udp } th dport 53 accept
    $ALLOW4
    $ALLOW6
    ip daddr { 0.0.0.0/8, 10.0.0.0/8, 100.64.0.0/10, 127.0.0.0/8, 169.254.0.0/16, 172.16.0.0/12, 192.0.0.0/24, 192.168.0.0/16, 198.18.0.0/15, 224.0.0.0/3 } reject
    ip6 daddr { ::1, ::ffff:0:0/96, 64:ff9b::/96, 2002::/16, fc00::/7, fe80::/10, ff00::/8 } reject
  }
}
NFT
