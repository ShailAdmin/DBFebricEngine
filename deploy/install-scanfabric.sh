#!/usr/bin/env bash
# Installs or updates Compliance and Security (service scanfabric) on a Linux VM with systemd.
# Usage: sudo deploy/install-scanfabric.sh [--host 0.0.0.0] [--port 8100]
# It is an application of its own: DB Fabric is not needed, and is not changed if it runs here too, except that
# its hosted service and this one are linked for sign-up (deploy/link.sh).
set -euo pipefail

HOST="" PORT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --host) HOST="${2:?}"; shift 2 ;;
    --port) PORT="${2:?}"; shift 2 ;;
    *) echo "Unknown option: $1. Usage: sudo deploy/install-scanfabric.sh [--host ADDRESS] [--port NUMBER]" >&2; exit 2 ;;
  esac
done
[ "$(id -u)" = 0 ] || { echo "Run this with sudo." >&2; exit 1; }
SRC="$(cd "$(dirname "$0")/.." && pwd)"
NAME=scanfabric APP=/opt/scanfabric DATA=/var/lib/scanfabric CONF=/etc/scanfabric.env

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

# Keep earlier settings on an update unless new ones were given.
[ ! -f "$CONF" ] || . "$CONF"
HOST="${HOST:-${SCANFABRIC_HOST:-0.0.0.0}}" PORT="${PORT:-${SCANFABRIC_PORT:-8100}}"
RUNNING=""; [ ! -d /run/systemd/system ] || ! systemctl is-active --quiet "$NAME" || RUNNING=1
if { [ -z "$RUNNING" ] || [ "$PORT" != "${SCANFABRIC_PORT:-}" ]; } && ! "$PY" -c "import socket,sys; s=socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind(('', int(sys.argv[1])))" "$PORT" 2>/dev/null; then
  echo "Port $PORT is used by another program. Choose another one with --port NUMBER." >&2; exit 1
fi

id "$NAME" >/dev/null 2>&1 || useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin "$NAME"
install -d -m 755 "$APP"
install -d -m 700 -o "$NAME" -g "$NAME" "$DATA"

echo "Installing the app with $PY..."
[ -x "$APP/venv/bin/python" ] || "$PY" -m venv "$APP/venv"
"$APP/venv/bin/python" -m pip install --quiet --disable-pip-version-check -r "$SRC/scanfabric/requirements.txt"
rm -rf "$APP/scanfabric.new"
cp -r "$SRC/scanfabric" "$APP/scanfabric.new"
find "$APP/scanfabric.new" -name __pycache__ -prune -exec rm -rf {} +
# Which version this is, for the console. Git refuses a folder of another user unless it is told that the folder is fine.
git -c safe.directory="$SRC" -C "$SRC" log -1 --format='%h, %cs' > "$APP/scanfabric.new/BUILD" 2>/dev/null || rm -f "$APP/scanfabric.new/BUILD"
rm -rf "$APP/scanfabric"
mv "$APP/scanfabric.new" "$APP/scanfabric"
chmod -R a+rX "$APP"

# A scan of a large AWS account needs about 350 MB with 8 regions at a time, so small servers do fewer.
MEMORY="$(awk '/^MemTotal/{print int($2/1024)}' /proc/meminfo)"
SMALL=""; [ "${MEMORY:-0}" -ge 1900 ] || SMALL=1
cat > "$CONF" <<CONF
SCANFABRIC_DATA=$DATA
SCANFABRIC_HOST=$HOST
SCANFABRIC_PORT=$PORT
# Scans that run at the same time, for all customers together, and regions looked at together in each scan
SCANFABRIC_JOBS=${SCANFABRIC_JOBS:-$([ -n "$SMALL" ] && echo 1 || echo 2)}
SCANFABRIC_THREADS=${SCANFABRIC_THREADS:-$([ -n "$SMALL" ] && echo 3 || echo 8)}
CONF
bash "$SRC/deploy/link.sh" "$PY" "$NAME"

if [ -d /run/systemd/system ]; then
  install -m 644 "$SRC/deploy/scanfabric.service" /etc/systemd/system/scanfabric.service
  systemctl daemon-reload
  systemctl enable --quiet "$NAME"
  systemctl restart "$NAME"
  UP=""
  for _ in $(seq 30); do
    "$PY" -c "import sys, urllib.request as u; u.urlopen('http://%s:$PORT/health' % ('127.0.0.1' if '$HOST' == '0.0.0.0' else '$HOST'), timeout=2)" 2>/dev/null && { UP=1; break; }
    sleep 1
  done
  [ -n "$UP" ] || { echo "The service did not start. See: journalctl -u $NAME -n 50" >&2; exit 1; }
else
  echo "systemd is not running here, so no service was set up. Start the app by hand with:"
  echo "  set -a; . $CONF; set +a; cd $APP && runuser -u $NAME -- venv/bin/python -m scanfabric serve"
fi

CODE="$(cd "$APP" && SCANFABRIC_DATA=$DATA runuser -u "$NAME" -- venv/bin/python -m scanfabric setup-code)"
IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo
echo "Compliance and Security by Info Solution Pvt Ltd is installed.$([ ! -f "$APP/scanfabric/BUILD" ] || echo " Version: $(cat "$APP/scanfabric/BUILD")")"
echo "Open:       http://${IP:-SERVER-ADDRESS}:$PORT  (from outside, use the server's public address)"
echo "Setup code: $CODE"
echo
echo "Open port $PORT in the firewall (on AWS: the security group), only for addresses you trust."
echo "This is plain HTTP. Before customers use it, put HTTPS in front: see \"Compliance and Security\" in README.md."
