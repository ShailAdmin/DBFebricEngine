#!/usr/bin/env bash
# Links the hosted service of DB Fabric and Compliance and Security when both are on this server, so that people
# can choose either or both when they sign up. Both installers run it. It does nothing while one of them is missing.
# Usage: link.sh PYTHON SERVICE      (SERVICE is the one being installed, which starts by itself afterwards)
# The addresses are for customers' browsers. ":8100" means that port of the address they use already. To set them by
# hand, for example with the apps on two servers, write the same file on both, with FIXED=1 in it.
set -euo pipefail

PY="$1" OWN="$2"
SRC="$(cd "$(dirname "$0")/.." && pwd)"
FABRIC=/etc/dbfabric-saas.env SCAN=/etc/scanfabric.env LINK=/etc/info-solution-link.env
[ -f "$FABRIC" ] && [ -f "$SCAN" ] || exit 0
value() { sed -n "s/^$2=//p" "$1" 2>/dev/null | tail -1 || true; }
[ "$(value "$LINK" FIXED)" != 1 ] || exit 0

address() {  # env file, prefix of its settings, name of the saved address, which app in the website's settings
  local real
  real="$("$PY" -c 'import json, sys; s = json.load(open(sys.argv[1], encoding="utf-8")); print("" if s["test"] else s["scanner"]["app_url"] if sys.argv[2] == "scanner" else s["app_url"])' "$SRC/site/settings.json" "$4" 2>/dev/null || true)"
  if [ -n "$real" ]; then echo "$real"; return; fi
  case "$(value "$1" "$2_HOST")" in
    127.*|localhost|::1) value "$LINK" "$3" ;;  # only reachable through nginx, whose address is not known here
    *) echo ":$(value "$1" "$2_PORT")" ;;
  esac
}
F="$(address "$FABRIC" DBFABRIC LINK_FABRIC_URL app)"
S="$(address "$SCAN" SCANFABRIC LINK_SCAN_URL scanner)"
if [ -z "$F" ] || [ -z "$S" ]; then
  echo "DB Fabric and Compliance and Security are not linked for sign-up yet, because the address of one is not known. Enter the addresses in site/settings.json, set \"test\" to false there, and run this again."
  exit 0
fi
KEY="$(value "$LINK" LINK_KEY)"
KEY="${KEY:-$("$PY" -c 'import secrets; print(secrets.token_hex(32))')}"
NEW="$(printf 'LINK_KEY=%s\nLINK_FABRIC_URL=%s\nLINK_SCAN_URL=%s' "$KEY" "$F" "$S")"
[ "$NEW" != "$(cat "$LINK" 2>/dev/null || true)" ] || exit 0
(umask 077; printf '%s\n' "$NEW" > "$LINK.new")
mv "$LINK.new" "$LINK"
echo "DB Fabric and Compliance and Security are linked: people who sign up can choose either or both."
if [ -d /run/systemd/system ]; then
  for s in dbfabric-saas scanfabric; do [ "$s" = "$OWN" ] || systemctl try-restart "$s" || true; done
fi
