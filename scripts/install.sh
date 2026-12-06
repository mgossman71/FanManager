#!/usr/bin/env bash
# FanManager — Installation script
# Idempotent: safe to run multiple times
set -euo pipefail

APP_NAME="fanmanager"
INSTALL_PREFIX="/opt/fanmanager"
DATA_DIR="/var/lib/fanmanager"
CONFIG_DIR="/etc/fanmanager"
RUN_DIR="/run/fanmanager"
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
chmod 750 "$DATA_DIR"

# Install backend
SCRIPT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cp -r "$SCRIPT_DIR/backend/src" "$INSTALL_PREFIX/"
echo "Backend installed to $INSTALL_PREFIX/src"

# Install Python dependencies
pip3 install --break-system-packages \
    "$INSTALL_PREFIX/src" 2>/dev/null || pip3 install \
    "$INSTALL_PREFIX/src"

# Build frontend
if command -v npm &>/dev/null && [ -d "$SCRIPT_DIR/frontend" ]; then
    cd "$SCRIPT_DIR/frontend"
    npm ci
    npm run build
    cp -r dist "$INSTALL_PREFIX/frontend-dist"
    echo "Frontend built to $INSTALL_PREFIX/frontend-dist"
fi

# Install config
if [ ! -f "$CONFIG_DIR/config.env" ]; then
    cat > "$CONFIG_DIR/config.env" <<EOF
FANMANAGER_HOST=0.0.0.0
FANMANAGER_PORT=$WEB_PORT
FANMANAGER_DB_PATH=$DATA_DIR/fanmanager.db
FANMANAGER_CTRL_SOCKET=$RUN_DIR/ctrl.sock
FANMANAGER_LOG_LEVEL=INFO
FANMANAGER_JWT_SECRET=$(head -c 32 /dev/urandom | xxd -p)
EOF
    echo "Config written to $CONFIG_DIR/config.env"
fi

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
echo "Default login: admin / admin (CHANGE THIS!)"