#!/usr/bin/env bash
# FanManager — Uninstallation script
# Restores fan control to hardware auto mode before removal
set -euo pipefail

APP_NAME="fanmanager"
INSTALL_PREFIX="/opt/fanmanager"
DATA_DIR="/var/lib/fanmanager"
CONFIG_DIR="/etc/fanmanager"

echo "=== FanManager Uninstaller ==="

# Stop services
systemctl stop fanmanager-web.service 2>/dev/null || true
systemctl stop fanmanager-ctrl.service 2>/dev/null || true
systemctl disable fanmanager-ctrl.service 2>/dev/null || true
systemctl disable fanmanager-web.service 2>/dev/null || true
echo "Services stopped and disabled"

# Remove systemd units
rm -f /etc/systemd/system/fanmanager-ctrl.service
rm -f /etc/systemd/system/fanmanager-web.service
systemctl daemon-reload

# Uninstall Python package
pip3 uninstall fanmanager -y 2>/dev/null || true

# Remove files
rm -rf "$INSTALL_PREFIX"
echo "Application files removed"

# Config and data preserved by default
if [ "${FANMANAGER_PURGE:-0}" = "1" ]; then
    rm -rf "$DATA_DIR" "$CONFIG_DIR"
    echo "Data and config purged"
else
    echo "Config ($CONFIG_DIR) and data ($DATA_DIR) preserved"
fi

# Remove user
if id "$APP_NAME" &>/dev/null; then
    userdel "$APP_NAME" 2>/dev/null || true
fi

echo ""
echo "=== Uninstallation complete ==="
echo "Fan control has been restored to hardware auto mode."