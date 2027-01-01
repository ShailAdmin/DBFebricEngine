#!/usr/bin/env bash
# Installs or updates DB Fabric Engine on a Linux VM with systemd.
# Usage: sudo deploy/install.sh [--saas [--test]] [--host 0.0.0.0] [--port 8080]
# --saas sets up the hosted service for many customer organisations, next to the app for your own company.
# --test lets people open the service without a domain and sign up without a mail account, to try it out.
# The two have separate users, data and ports. An update of either one updates both.
set -euo pipefail

HOST="" PORT="" SAAS="" TEST=""
while [ $# -gt 0 ]; do
  case "$1" in
    --saas) SAAS=1; shift ;;
    --test) TEST=1; shift ;;
    --host) HOST="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    *) echo "Unknown option: $1. Usage: sudo deploy/install.sh [--saas [--test]] [--host ADDRESS] [--port NUMBER]" >&2; exit 2 ;;
  esac
done
[ "$(id -u)" = 0 ] || { echo "Run this with sudo." >&2; exit 1; }
SRC="$(cd "$(dirname "$0")/.." && pwd)"
[ -z "$TEST" ] || [ -n "$SAAS" ] || { echo "--test goes together with --saas." >&2; exit 1; }
APP=/opt/dbfabric NAME=dbfabric${SAAS:+-saas}
DATA=/var/lib/$NAME CONF=/etc/$NAME.env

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

id "$NAME" >/dev/null 2>&1 || useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin "$NAME"
install -d -m 755 "$APP"
install -d -m 700 -o "$NAME" -g "$NAME" "$DATA"
if [ -n "$SAAS" ] && ! command -v nft >/dev/null; then
  echo "Installing nftables, which keeps customers' connections away from this server's own network..."
  if command -v apt-get >/dev/null; then apt-get update -qq && apt-get install -y -qq nftables >/dev/null || true
  elif command -v dnf >/dev/null; then dnf install -y -q nftables || true; fi
fi

echo "Installing the app and the database drivers with $PY..."
[ -x "$APP/venv/bin/python" ] || "$PY" -m venv "$APP/venv"
"$APP/venv/bin/python" -m pip install --quiet --disable-pip-version-check -r "$SRC/requirements.txt"
rm -rf "$APP/dbfabric.new"
cp -r "$SRC/dbfabric" "$APP/dbfabric.new"
find "$APP/dbfabric.new" -name __pycache__ -prune -exec rm -rf {} +
rm -rf "$APP/dbfabric"
mv "$APP/dbfabric.new" "$APP/dbfabric"
install -m 755 "$SRC/deploy/firewall.sh" "$APP/firewall.sh"
chmod -R a+rX "$APP"

# Keep earlier settings on an update unless new ones were given.
[ -f "$CONF" ] && . "$CONF"
[ -z "$TEST" ] || { HOST="${HOST:-0.0.0.0}"; DBFABRIC_TEST=1; }
cat > "$CONF" <<CONF
DBFABRIC_DATA=$DATA
DBFABRIC_HOST=${HOST:-${DBFABRIC_HOST:-$([ -n "$SAAS" ] && echo 127.0.0.1 || echo 0.0.0.0)}}
DBFABRIC_PORT=${PORT:-${DBFABRIC_PORT:-$([ -n "$SAAS" ] && echo 8090 || echo 8080)}}
CONF
if [ -n "$SAAS" ]; then cat >> "$CONF" <<CONF
DBFABRIC_MODE=cloud
# 1: until an operator saves the service settings, anybody can sign up and no email address is confirmed
DBFABRIC_TEST=${DBFABRIC_TEST:-0}
# Migrations that run at the same time, for all organisations together
DBFABRIC_JOBS=${DBFABRIC_JOBS:-8}
# Internal networks the service may reach anyway, such as 127.0.0.1/32 for a mail server here. Separate them with commas.
DBFABRIC_ALLOW_NETWORKS=${DBFABRIC_ALLOW_NETWORKS:-}
CONF
fi
. "$CONF"
bash "$SRC/deploy/link.sh" "$PY" "$NAME"

if [ -d /run/systemd/system ]; then
  install -m 644 "$SRC/deploy/$NAME.service" "/etc/systemd/system/$NAME.service"
  systemctl daemon-reload
  systemctl enable --quiet "$NAME"
  systemctl restart "$NAME"
  for _ in $(seq 30); do
    "$PY" -c "import urllib.request as u; u.urlopen('http://127.0.0.1:$DBFABRIC_PORT/health', timeout=2)" 2>/dev/null && break
    sleep 1
  done
  systemctl is-active --quiet "$NAME" || { echo "The service did not start. See: journalctl -u $NAME" >&2; exit 1; }
  # Both share the program, so the other one has to start again with the new version.
  OTHER=dbfabric$([ -n "$SAAS" ] || echo -saas)
  if systemctl is-active --quiet "$OTHER"; then
    [ "$OTHER" = dbfabric ] || install -m 644 "$SRC/deploy/$OTHER.service" "/etc/systemd/system/$OTHER.service"
    systemctl daemon-reload
    systemctl restart "$OTHER"
  fi
else
  echo "systemd is not running here, so no service was set up. Start the app by hand with:"
  echo "  set -a; . $CONF; set +a; cd $APP && runuser -u $NAME -- venv/bin/python -m dbfabric serve"
fi

CODE="$(cd "$APP" && DBFABRIC_DATA=$DATA DBFABRIC_MODE=${SAAS:+cloud} runuser -u "$NAME" -- venv/bin/python -m dbfabric setup-code)"
IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo
if [ -n "$SAAS" ]; then
  echo "The hosted service of DB Fabric Engine by Info Solution Pvt Ltd is installed."
  if [ "$DBFABRIC_HOST" = 0.0.0.0 ]; then
    echo "Open port $DBFABRIC_PORT in the server's firewall (on AWS: the security group), then use this server's public address:"
    echo "  Customers sign up:  http://PUBLIC-ADDRESS:$DBFABRIC_PORT/signup"
    echo "  Customers sign in:  http://PUBLIC-ADDRESS:$DBFABRIC_PORT/"
    echo "  You, the operator:  http://PUBLIC-ADDRESS:$DBFABRIC_PORT/operator"
    echo "Setup code for the operator page: $CODE"
    echo "This is plain HTTP and only for a test. Before real customers use it, see \"Sell it as a service\" in README.md."
    exit 0
  fi
  echo "It listens on $DBFABRIC_HOST:$DBFABRIC_PORT. Put HTTPS in front with deploy/nginx-saas.conf: see \"Sell it as a service\" in README.md."
  echo "Then open https://YOUR-ADDRESS/operator"
  echo "Setup code: $CODE"
  exit 0
fi
echo "DB Fabric Engine by Info Solution Pvt Ltd is installed."
echo "Open:       http://${IP:-SERVER-ADDRESS}:$DBFABRIC_PORT"
echo "Setup code: $CODE"
echo
echo "This is plain HTTP. Before using it over the internet, put HTTPS in front: see \"Turn on HTTPS\" in README.md."
