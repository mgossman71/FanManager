#!/usr/bin/env bash
# FanManager — Upgrade script
set -euo pipefail

INSTALL_PREFIX="/opt/fanmanager"
SCRIPT_DIR="$(cd "$(dirname "$0")/.." && pwd)"

echo "=== Upgrading FanManager ==="

# Stop services
systemctl stop fanmanager-web.service 2>/dev/null || true
systemctl stop fanmanager-ctrl.service 2>/dev/null || true

# Backup database
DB="/var/lib/fanmanager/fanmanager.db"
if [ -f "$DB" ]; then
    cp "$DB" "${DB}.bak.$(date +%s)"
    echo "Database backed up"
fi

# Reinstall
rm -rf "$INSTALL_PREFIX/src"
cp -r "$SCRIPT_DIR/backend/src" "$INSTALL_PREFIX/"
pip3 install --break-system-packages "$INSTALL_PREFIX/src" 2>/dev/null || pip3 install "$INSTALL_PREFIX/src"

# Rebuild frontend
if command -v npm &>/dev/null && [ -d "$SCRIPT_DIR/frontend" ]; then
    cd "$SCRIPT_DIR/frontend"
    npm ci && npm run build
    rm -rf "$INSTALL_PREFIX/frontend-dist"
    cp -r dist "$INSTALL_PREFIX/frontend-dist"
fi

# Restart
systemctl start fanmanager-ctrl.service
systemctl start fanmanager-web.service

echo "=== Upgrade complete ==="