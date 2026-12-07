#!/usr/bin/env bash
# FanManager uninstaller: hands every fan back to the BIOS, then removes FanManager.
#
#   sudo bash scripts/uninstall.sh            # remove app + services; keep config and data
#   sudo bash scripts/uninstall.sh --purge    # also remove config, data, saved password,
#                                             # and the boot-time driver settings it added
set -euo pipefail

APP="fanmanager"
PREFIX="/opt/fanmanager"
VENV="$PREFIX/venv"
DATA_DIR="/var/lib/fanmanager"
CONFIG_DIR="/etc/fanmanager"
DB="$DATA_DIR/fanmanager.db"
DISABLED_LIST="$DATA_DIR/disabled-services"   # written by install.sh
INSTALLER_FILES=(/etc/modules-load.d/fanmanager.conf /etc/modprobe.d/fanmanager-nct6683.conf)

PURGE="${FANMANAGER_PURGE:-0}"
for arg in "$@"; do
    case "$arg" in
        --purge) PURGE=1 ;;
        -h|--help) sed -n '2,6p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown option: $arg (use --purge or --help)"; exit 2 ;;
    esac
done
[ "$(id -u)" = 0 ] || { echo "Run as root: sudo bash $0"; exit 1; }

ok()   { echo "  ✓ $*"; }
warn() { echo "  ! $*"; }

echo "Uninstalling FanManager"

# 1. Stop. Stopping the control daemon hands fans back (clean stop + ExecStopPost).
systemctl stop fanmanager-web.service 2>/dev/null || true
systemctl stop fanmanager-ctrl.service 2>/dev/null || true
ok "services stopped"

# 2. Belt and braces: if the daemon was already dead, nothing ran on stop, so run
#    the restore directly while the app is still installed, and report the result.
if [ -x "$VENV/bin/python" ] && [ -f "$DB" ]; then
    out="$("$VENV/bin/python" -m fanmanager.ctrl.restore --db "$DB" 2>&1)" || true
    n="$(printf '%s\n' "$out" | sed -n 's/.*Restore complete: \([0-9]*\).*/\1/p')"
    case "$n" in
        "")  warn "fan restore reported a problem:"; printf '%s\n' "$out" | sed 's/^/      /' ;;
        0)   ;;
        *)   ok "handed $n fan(s) back to BIOS control" ;;
    esac
fi

# Verify on the hardware itself, not just FanManager's records.
HWMON="${FANMANAGER_HWMON_ROOT:-/sys/class/hwmon}"
manual=()
for f in "$HWMON"/hwmon*/pwm[0-9]_enable; do
    [ -e "$f" ] || continue
    v="$(cat "$f" 2>/dev/null || true)"
    if [ "$v" = 1 ] || [ "$v" = 0 ]; then   # 1 = manual; 0 = forced full speed (also not BIOS)
        manual+=("$(cat "$(dirname "$f")/name")/$(basename "$f" _enable)")
    fi
done
FANS_OK=1
if [ ${#manual[@]} -eq 0 ]; then
    ok "verified: every fan is under BIOS control"
else
    FANS_OK=0
    warn "not under BIOS control: ${manual[*]}"
    warn "(not managed by FanManager -- another tool set them; left alone)"
fi

# 3. Services and units.
systemctl disable fanmanager-ctrl.service fanmanager-web.service >/dev/null 2>&1 || true
rm -f /etc/systemd/system/fanmanager-ctrl.service /etc/systemd/system/fanmanager-web.service
rm -rf /etc/systemd/system/fanmanager-ctrl.service.d /etc/systemd/system/fanmanager-web.service.d
systemctl daemon-reload
systemctl reset-failed fanmanager-ctrl.service fanmanager-web.service >/dev/null 2>&1 || true
ok "services removed"

# 4. Re-enable fan tools the installer disabled.
if [ -f "$DISABLED_LIST" ]; then
    while read -r svc; do
        [ -n "$svc" ] || continue
        systemctl enable "$svc" >/dev/null 2>&1 && ok "re-enabled $svc (was disabled by the installer)"
    done < "$DISABLED_LIST"
    rm -f "$DISABLED_LIST"
fi

# 5. Application (its own venv; nothing was installed into the system Python).
rm -f /usr/local/sbin/fanmanager-passwd
rm -rf "$PREFIX"
ok "application removed ($PREFIX)"

# 6. User.
if id "$APP" &>/dev/null; then
    userdel "$APP" 2>/dev/null || true
    ok "removed user $APP"
fi

# 7. Config, data, saved password, driver settings.
if [ "$PURGE" = 1 ]; then
    rm -rf "$DATA_DIR" "$CONFIG_DIR" /root/fanmanager-admin-password "${INSTALLER_FILES[@]}"
    ok "purged config, data, saved password and boot-time driver settings"
else
    ok "kept config ($CONFIG_DIR) and data ($DATA_DIR); remove with --purge"
fi

if [ "$FANS_OK" = 1 ]; then echo "Done. FanManager removed; fans are under BIOS control."
else echo "Done. FanManager removed; check the fans listed above."; fi
[ -d /opt/FanManager/.git ] && echo "(The source checkout /opt/FanManager was left in place.)"
exit 0
