#!/usr/bin/env bash
# FanManager — Installation script
# Idempotent: safe to run multiple times
set -euo pipefail

APP_NAME="fanmanager"
INSTALL_PREFIX="/opt/fanmanager"
DATA_DIR="/var/lib/fanmanager"
CONFIG_DIR="/etc/fanmanager"
RUN_DIR="/run/fanmanager"
VENV_DIR="$INSTALL_PREFIX/venv"
SERVICE_USER="fanmanager"
WEB_PORT="${FANMANAGER_PORT:-8095}"

echo "=== FanManager Installer ==="
echo "Install prefix: $INSTALL_PREFIX"
echo "Web port: $WEB_PORT"

# Create user
if ! id "$SERVICE_USER" &>/dev/null; then
    useradd --system --home-dir "$DATA_DIR" --shell /usr/sbin/nologin "$SERVICE_USER"
    echo "Created user: $SERVICE_USER"
fi

# Create directories
mkdir -p "$INSTALL_PREFIX" "$DATA_DIR" "$CONFIG_DIR" "$RUN_DIR"
chown "$SERVICE_USER":"$SERVICE_USER" "$DATA_DIR"
chmod 2770 "$DATA_DIR"

# Pre-create the shared SQLite DB owned by the web user (the only writer).
# The root control daemon only reads it, so this avoids a root-owned,
# read-only DB that the unprivileged web service cannot initialize.
touch "$DATA_DIR/fanmanager.db"
chown "$SERVICE_USER":"$SERVICE_USER" "$DATA_DIR/fanmanager.db"
chmod 664 "$DATA_DIR/fanmanager.db"

# Install backend
SCRIPT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cp -r "$SCRIPT_DIR/backend/src" "$INSTALL_PREFIX/"
echo "Backend installed to $INSTALL_PREFIX/src"

# Require python3 with venv support so dependencies stay isolated from the host
if ! command -v python3 &>/dev/null; then
    echo "ERROR: python3 not found. Install it: apt-get install -y python3 python3-venv"
    exit 1
fi
if ! python3 -m venv --help &>/dev/null; then
    echo "ERROR: the python3 'venv' module is unavailable."
    echo "Install the one required host package, then re-run this script:"
    echo "    apt-get install -y python3-venv"
    exit 1
fi

# Isolated virtualenv — all Python dependencies live here, never in system Python
python3 -m venv "$VENV_DIR"
"$VENV_DIR/bin/pip" install --upgrade pip >/dev/null
"$VENV_DIR/bin/pip" install "$SCRIPT_DIR/backend"
echo "Python dependencies installed into $VENV_DIR"

# Frontend is prebuilt and shipped in the repo — no Node/npm needed on this host
if [ -d "$SCRIPT_DIR/frontend/dist" ]; then
    rm -rf "$INSTALL_PREFIX/frontend"
    cp -r "$SCRIPT_DIR/frontend/dist" "$INSTALL_PREFIX/frontend"
    echo "Frontend copied to $INSTALL_PREFIX/frontend"
else
    echo "WARNING: frontend/dist not found in the repo; the web UI will not be served."
fi

# Install config
if [ ! -f "$CONFIG_DIR/config.env" ]; then
    cat > "$CONFIG_DIR/config.env" <<EOF
FANMANAGER_HOST=0.0.0.0
FANMANAGER_PORT=$WEB_PORT
FANMANAGER_DB_PATH=$DATA_DIR/fanmanager.db
FANMANAGER_CTRL_SOCKET=$RUN_DIR/ctrl.sock
FANMANAGER_STATIC_DIR=$INSTALL_PREFIX/frontend
FANMANAGER_LOG_LEVEL=INFO
FANMANAGER_JWT_SECRET=$(head -c 32 /dev/urandom | xxd -p)
EOF
    echo "Config written to $CONFIG_DIR/config.env"
fi

# Config holds the JWT secret + admin password hash: root-owned, readable by
# the web service group only.
chown root:"$SERVICE_USER" "$CONFIG_DIR/config.env"
chmod 640 "$CONFIG_DIR/config.env"

# Admin CLI on PATH, then set an initial password if none exists (printed once).
ln -sf "$VENV_DIR/bin/fanmanager-passwd" /usr/local/sbin/fanmanager-passwd
"$VENV_DIR/bin/fanmanager-passwd" --config "$CONFIG_DIR/config.env" --if-unset --generate

# Install systemd services
cp "$SCRIPT_DIR/systemd/fanmanager-ctrl.service" /etc/systemd/system/
cp "$SCRIPT_DIR/systemd/fanmanager-web.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable fanmanager-ctrl.service
systemctl enable fanmanager-web.service
echo "Systemd services installed and enabled"

# Start services
systemctl start fanmanager-ctrl.service
systemctl start fanmanager-web.service
echo "Services started"

echo ""
echo "=== Installation complete ==="
echo "Dashboard: http://$(hostname):$WEB_PORT"
echo "API docs:  http://$(hostname):$WEB_PORT/api/docs"
echo "Login: admin / (the password printed above). Change it with: fanmanager-passwd"