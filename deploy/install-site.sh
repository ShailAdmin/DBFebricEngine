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

install -d -m 755 /var/www
rm -rf "$WEB.new"
"$PY" "$SRC/site/build.py" "$WEB.new"   # stops here if test details are left in a real site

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
    gzip on;
    gzip_types text/css application/javascript text/javascript image/svg+xml;
    location / { try_files \$uri \$uri/ =404; }
}
NGINX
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
