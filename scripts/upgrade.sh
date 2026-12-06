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
# Reinstall into the isolated virtualenv (no system Python changes)
"$INSTALL_PREFIX/venv/bin/pip" install "$SCRIPT_DIR/backend"

# Refresh the prebuilt frontend (no Node/npm needed on this host)
if [ -d "$SCRIPT_DIR/frontend/dist" ]; then
    rm -rf "$INSTALL_PREFIX/frontend"
    cp -r "$SCRIPT_DIR/frontend/dist" "$INSTALL_PREFIX/frontend"
fi

# Restart
systemctl start fanmanager-ctrl.service
systemctl start fanmanager-web.service

echo "=== Upgrade complete ==="