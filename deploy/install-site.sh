#!/usr/bin/env bash
# Builds the company website from site/ and serves it with nginx. Run it again to update.
# Usage: sudo deploy/install-site.sh [--port 8008]
# In the test version (site/settings.json has "test": true) the site answers on its own port at the server's address.
# Otherwise it answers on port 80 for the domain in site/settings.json.
set -euo pipefail

PORT=8008
while [ $# -gt 0 ]; do
  case "$1" in
    --port) PORT="$2"; shift 2 ;;
    *) echo "Unknown option: $1. Usage: sudo deploy/install-site.sh [--port NUMBER]" >&2; exit 2 ;;
  esac
done
[ "$(id -u)" = 0 ] || { echo "Run this with sudo." >&2; exit 1; }
[[ "$PORT" =~ ^[0-9]+$ ]] || { echo "The port must be a number." >&2; exit 2; }
SRC="$(cd "$(dirname "$0")/.." && pwd)"
WEB=/var/www/info-solution CONF=/etc/nginx/conf.d/info-solution.conf

PY="$(command -v python3 || true)"
[ -n "$PY" ] || PY=/opt/dbfabric/venv/bin/python
[ -x "$PY" ] || { echo "Python 3 is needed. Install python3 and run this again." >&2; exit 1; }
setting() { "$PY" -c 'import json, sys; v = json.load(open(sys.argv[1], encoding="utf-8"))[sys.argv[2]]; print(v if isinstance(v, str) else json.dumps(v))' "$SRC/site/settings.json" "$1"; }

# Without a domain, the links open each app on its own port of this server. The apps note their port in an
# env file. For DB Fabric, the service for customers (install.sh --saas) comes before the single-organisation app.
# "Create an account" opens an app only when that app says it takes sign-ups.
ARGS=() NOTES=()
find_app() {  # name, env file, prefix of its settings, prefix of the options for build.py, key in settings.json, installer
  local name="$1" env="$2" port host mode=""
  read_env() { sed -n "s/^$1=//p" "$env" 2>/dev/null | tail -1 || true; }
  port="$(read_env "$3_PORT")" host="$(read_env "$3_HOST")"
  [[ "$port" =~ ^[0-9]+$ ]] || port=""
  if [ -n "$port" ] && [ "$env" != /etc/dbfabric.env ]; then
    mode="$("$PY" -c 'import json, sys, urllib.request as u; print(json.load(u.urlopen(f"http://127.0.0.1:{sys.argv[1]}/platform/info", timeout=5)).get("mode", ""))' "$port" 2>/dev/null || true)"
  fi
  if [ "$(setting test)" = true ]; then
    case "$host" in
      127.*|localhost|::1) NOTES+=("$name: it only answers through nginx here. Enter its address as $5 in site/settings.json and run this again, or the links do not open it.") ;;
      *) if [ -n "$port" ]; then ARGS+=("--$4port" "$port"); NOTES+=("$name: \"Sign in\" opens http://SERVER-ADDRESS:$port")
         else NOTES+=("$name: not found on this server, so \"Sign in\" does not open it. Run $6 first, then this again."); fi ;;
    esac
  fi
  case "$mode" in
    open|approval) ARGS+=("--$4signup"); NOTES+=("$name: \"Create an account\" opens its sign-up page.") ;;
    *) NOTES+=("$name: \"Create an account\" says that sign-up is not open yet, because the app does not take sign-ups now. Run this again when it does.") ;;
  esac
}
APP_ENV=/etc/dbfabric-saas.env
[ -f "$APP_ENV" ] || APP_ENV=/etc/dbfabric.env
find_app "DB Fabric" "$APP_ENV" DBFABRIC app- app_url deploy/install.sh
find_app "Compliance and Security" /etc/scanfabric.env SCANFABRIC scan- "app_url under scanner" deploy/install-scanfabric.sh

install -d -m 755 /var/www
rm -rf "$WEB.new"
"$PY" "$SRC/site/build.py" ${ARGS[@]+"${ARGS[@]}"} "$WEB.new"   # stops here if test details are left in a real site

if ! command -v nginx >/dev/null; then
  echo "Installing nginx..."
  if command -v apt-get >/dev/null; then apt-get update -qq && apt-get install -y -qq nginx >/dev/null
  else dnf install -y -q nginx; fi
fi

DOMAIN="$(setting domain)" TEST="$(setting test)"
[[ "$DOMAIN" =~ ^[A-Za-z0-9.-]+$ ]] || { echo "The domain in site/settings.json is not valid: $DOMAIN" >&2; exit 1; }
if [ "$TEST" = true ]; then LISTEN=$PORT NAMES=_; else LISTEN=80 NAMES="$DOMAIN www.$DOMAIN"; fi
MARK="# Made by deploy/install-site.sh for: $LISTEN $NAMES"

rm -rf "$WEB.old"
[ ! -d "$WEB" ] || mv "$WEB" "$WEB.old"
mv "$WEB.new" "$WEB"
chmod -R a+rX "$WEB"
rm -rf "$WEB.old"
if command -v restorecon >/dev/null; then restorecon -R "$WEB"; fi

# The file is only written again when the address changes, so what certbot added for HTTPS stays.
if ! grep -qxF "$MARK" "$CONF" 2>/dev/null; then
  [ ! -f "$CONF" ] || cp "$CONF" "$CONF.bak"
  cat > "$CONF" <<NGINX
$MARK
server {
    listen $LISTEN;
    server_name $NAMES;
    root $WEB;
    error_page 404 /404.html;
    add_header X-Content-Type-Options nosniff;
    add_header X-Frame-Options DENY;
    add_header Referrer-Policy strict-origin-when-cross-origin;
    add_header Cache-Control no-cache;
    gzip on;
    gzip_types text/css application/javascript text/javascript image/svg+xml;
    location / { try_files \$uri \$uri/ =404; }
}
NGINX
# Sites installed before this line existed get it too: browsers then ask for the newest page each time.
elif ! grep -q "Cache-Control" "$CONF"; then
  cp "$CONF" "$CONF.bak"
  sed -i 's/^\( *\)add_header Referrer-Policy .*/&\n\1add_header Cache-Control no-cache;/' "$CONF"
fi
if ! nginx -t 2>/tmp/info-solution-nginx.log; then
  cat /tmp/info-solution-nginx.log >&2
  if [ -f "$CONF.bak" ]; then mv "$CONF.bak" "$CONF"; else rm -f "$CONF"; fi
  echo "nginx did not accept the settings, so they were put back." >&2; exit 1
fi
if [ -d /run/systemd/system ]; then systemctl enable --quiet nginx; systemctl reload-or-restart nginx
else nginx -s reload 2>/dev/null || nginx; fi

echo
if [ "$TEST" = true ]; then
  echo "The test version of the website is at http://SERVER-ADDRESS:$PORT"
  echo "Allow port $PORT in the firewall or security group, for your own address only."
elif grep -q "listen 443" "$CONF"; then echo "The website is at https://$DOMAIN"
else
  echo "The website is at http://$DOMAIN"
  echo "Turn on HTTPS with: sudo certbot --nginx -d $DOMAIN -d www.$DOMAIN"
fi
printf '%s\n' "${NOTES[@]}"
