#!/usr/bin/env bash
# Installs or updates DB Fabric Engine on a Linux VM with systemd.
# Usage: sudo deploy/install.sh [--host 0.0.0.0] [--port 8080]
set -euo pipefail

HOST="" PORT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --host) HOST="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    *) echo "Unknown option: $1. Usage: sudo deploy/install.sh [--host ADDRESS] [--port NUMBER]" >&2; exit 2 ;;
  esac
done
[ "$(id -u)" = 0 ] || { echo "Run this with sudo." >&2; exit 1; }
SRC="$(cd "$(dirname "$0")/.." && pwd)"
APP=/opt/dbfabric DATA=/var/lib/dbfabric CONF=/etc/dbfabric.env

find_python() {
  for p in python3.13 python3.12 python3.11 python3; do
    if command -v "$p" >/dev/null && "$p" -c 'import sys, ensurepip, venv; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
      command -v "$p"; return
    fi
  done
}
PY="$(find_python || true)"
if [ -z "$PY" ]; then
  echo "Installing Python 3.11 or later..."
  if command -v apt-get >/dev/null; then
    apt-get update -qq
    apt-get install -y -qq python3 python3-venv ca-certificates >/dev/null
    [ -n "$(find_python || true)" ] || apt-get install -y -qq python3.11 python3.11-venv >/dev/null
  elif command -v dnf >/dev/null; then
    dnf install -y -q python3.12 || dnf install -y -q python3.11
  fi
  PY="$(find_python || true)"
  [ -n "$PY" ] || { echo "Python 3.11 or later is needed and could not be installed. Install it and run this again." >&2; exit 1; }
fi

id dbfabric >/dev/null 2>&1 || useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin dbfabric
install -d -m 755 "$APP"
install -d -m 700 -o dbfabric -g dbfabric "$DATA"

echo "Installing the app and the database drivers with $PY..."
[ -x "$APP/venv/bin/python" ] || "$PY" -m venv "$APP/venv"
"$APP/venv/bin/python" -m pip install --quiet --disable-pip-version-check -r "$SRC/requirements.txt"
rm -rf "$APP/dbfabric.new"
cp -r "$SRC/dbfabric" "$APP/dbfabric.new"
find "$APP/dbfabric.new" -name __pycache__ -prune -exec rm -rf {} +
rm -rf "$APP/dbfabric"
mv "$APP/dbfabric.new" "$APP/dbfabric"
chmod -R a+rX "$APP"

# Keep earlier settings on an update unless new ones were given.
[ -f "$CONF" ] && . "$CONF"
cat > "$CONF" <<CONF
DBFABRIC_DATA=$DATA
DBFABRIC_HOST=${HOST:-${DBFABRIC_HOST:-0.0.0.0}}
DBFABRIC_PORT=${PORT:-${DBFABRIC_PORT:-8080}}
CONF
. "$CONF"

if [ -d /run/systemd/system ]; then
  install -m 644 "$SRC/deploy/dbfabric.service" /etc/systemd/system/dbfabric.service
  systemctl daemon-reload
  systemctl enable --quiet dbfabric
  systemctl restart dbfabric
  for _ in $(seq 30); do
    "$PY" -c "import urllib.request as u; u.urlopen('http://127.0.0.1:$DBFABRIC_PORT/health', timeout=2)" 2>/dev/null && break
    sleep 1
  done
  systemctl is-active --quiet dbfabric || { echo "The service did not start. See: journalctl -u dbfabric" >&2; exit 1; }
else
  echo "systemd is not running here, so no service was set up. Start the app by hand with:"
  echo "  set -a; . $CONF; set +a; cd $APP && runuser -u dbfabric -- venv/bin/python -m dbfabric serve"
fi

CODE="$(cd "$APP" && DBFABRIC_DATA=$DATA runuser -u dbfabric -- venv/bin/python -m dbfabric setup-code)"
IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo
echo "DB Fabric Engine by Info Solution Pvt Ltd is installed."
echo "Open:       http://${IP:-SERVER-ADDRESS}:$DBFABRIC_PORT"
echo "Setup code: $CODE"
echo
echo "This is plain HTTP. Before using it over the internet, put HTTPS in front: see \"Turn on HTTPS\" in README.md."
