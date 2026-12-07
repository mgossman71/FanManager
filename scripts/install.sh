#!/usr/bin/env bash
# FanManager installer: one command, every step, safe to re-run.
#
#   sudo bash scripts/install.sh            # interactive (recommended)
#   sudo bash scripts/install.sh --yes      # accept the safe default everywhere
#
# Options:
#   -y, --yes        don't ask; take the safe default for each question
#   --port N         web port (default 8095)
#   --no-selftest    skip the post-install hardware handback test
#   -h, --help
#
# What it does, in order -- each step checks first and only acts if needed:
#   1. preflight     root, systemd, Debian/Proxmox, apt
#   2. packages      python3 + python3-venv
#   3. CPU sensor    loads coretemp (Intel) / k10temp (AMD) and keeps it loaded
#   4. fan chip      finds the driver that exposes your fan headers
#                    (nct6775, it87, f71882fg, dell-smm-hwmon, ...) and keeps it loaded
#   5. conflicts     offers to disable lm-sensors' fancontrol
#   6. port          makes sure the web port is free
#   7. install       app, isolated venv, config, admin password, systemd units
#   8. start         waits until both services are healthy
#   9. self-test     hands one idle fan to manual AT ITS CURRENT SPEED and back,
#                    proving the BIOS handback works on this board
#  10. summary       URL, password, what was found, next steps
#
# It never edits kernel boot parameters or BIOS settings; when those are needed
# it stops and prints the exact steps.
set -euo pipefail
trap 'rc=$?; echo; echo "${R:-}✗ Installer stopped unexpectedly at line $LINENO (exit $rc).${N:-}" >&2; echo "  Please report this line; nothing after that point was changed." >&2' ERR

# ----------------------------------------------------------------- settings
APP="fanmanager"
PREFIX="/opt/fanmanager"
DATA_DIR="/var/lib/fanmanager"
CONFIG_DIR="/etc/fanmanager"
RUN_DIR="/run/fanmanager"
VENV="$PREFIX/venv"
SVC_USER="fanmanager"
MODULES_CONF="/etc/modules-load.d/fanmanager.conf"
HWMON="${FANMANAGER_HWMON_ROOT:-/sys/class/hwmon}"   # override only for testing
SRC="$(cd "$(dirname "$0")/.." && pwd)"

ASSUME_YES=0
WEB_PORT="${FANMANAGER_PORT:-8095}"
RUN_SELFTEST=1
while [ $# -gt 0 ]; do
    case "$1" in
        -y|--yes) ASSUME_YES=1 ;;
        --port) WEB_PORT="${2:?--port needs a number}"; shift ;;
        --no-selftest) RUN_SELFTEST=0 ;;
        -h|--help) sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown option: $1 (see --help)"; exit 2 ;;
    esac
    shift
done

# ------------------------------------------------------------------ helpers
if [ -t 1 ]; then B=$'\e[1m'; G=$'\e[32m'; Y=$'\e[33m'; R=$'\e[31m'; N=$'\e[0m'; else B= G= Y= R= N=; fi
STEP=0
step() { STEP=$((STEP + 1)); echo; echo "${B}[$STEP/10] $*${N}"; }
ok()   { echo "  ${G}✓${N} $*"; }
info() { echo "    $*"; }
warn() { echo "  ${Y}!${N} $*"; WARNINGS+=("$*"); }
die()  { echo; echo "${R}✗ $*${N}" >&2; echo "  Nothing else was changed. Fix the above and re-run this installer." >&2; exit 1; }
WARNINGS=()
NOTES=()

# ask "question" default(y|n) -> returns 0 for yes. Reads the terminal even
# when the script itself is piped in (curl ... | bash).
ask() {
    local q="$1" def="$2" ans
    if [ "$ASSUME_YES" = 1 ]; then [ "$def" = y ]; return; fi
    if ! { exec 3</dev/tty; } 2>/dev/null; then [ "$def" = y ]; return; fi
    local hint="[y/N]"; [ "$def" = y ] && hint="[Y/n]"
    read -r -u 3 -p "  ? $q $hint " ans || true
    exec 3<&-
    ans="${ans:-$def}"
    [[ "$ans" =~ ^[Yy] ]]
}

persist_module() {   # keep a kernel module loaded across reboots
    local m="$1"
    touch "$MODULES_CONF"
    grep -qx "$m" "$MODULES_CONF" || echo "$m" >> "$MODULES_CONF"
}

hwmon_names() { cat "$HWMON"/hwmon*/name 2>/dev/null || true; }

has_cpu_temp() {
    hwmon_names | grep -qE '^(coretemp|k10temp|zenpower|cpu_thermal)$' && return 0
    grep -qiE '^(package id|tctl|tdie|cpu)' "$HWMON"/hwmon*/temp*_label 2>/dev/null
}

is_gpu_name() { [[ "$1" =~ ^(amdgpu|radeon|nouveau|nvidia|i915|xe) ]]; }

board_pwm_chips() {   # non-GPU hwmon devices with CONTROLLABLE pwm outputs (have pwmN_enable)
    local d n
    for d in "$HWMON"/hwmon*; do
        [ -e "$d/name" ] || continue
        compgen -G "$d/pwm[0-9]_enable" >/dev/null || continue
        n="$(cat "$d/name")"
        is_gpu_name "$n" || echo "$n"
    done
}

readonly_pwm_chips() {   # pwm outputs exposed read-only (no pwmN_enable), e.g. in-kernel nct6683
    local d n
    for d in "$HWMON"/hwmon*; do
        [ -e "$d/name" ] || continue
        compgen -G "$d/pwm[0-9]" >/dev/null || continue
        compgen -G "$d/pwm[0-9]_enable" >/dev/null && continue
        n="$(cat "$d/name")"
        is_gpu_name "$n" || echo "$n"
    done
}

nct6687_help() {
    info "Your board has a Nuvoton NCT6687D/NCT6686D (MSI boards; sensors-detect shows chip ID 0xd592)."
    info "The kernel's own nct6683 driver can only READ its fans, so FanManager will monitor them."
    info "For fan CONTROL, install the community nct6687d driver (third-party kernel module, built"
    info "with DKMS; with Secure Boot on you must also enrol its signing key), then re-run this installer:"
    info ""
    info "  apt-get install -y git dkms build-essential proxmox-headers-\$(uname -r)   # Debian: linux-headers-\$(uname -r)"
    info "  git clone https://github.com/Fred78290/nct6687d /usr/src/nct6687d-src"
    info "  make -C /usr/src/nct6687d-src dkms/install"
    info "  echo 'install nct6683 /bin/false' > /etc/modprobe.d/fanmanager-no-nct6683.conf"
    info "  rmmod nct6683; modprobe nct6687"
    info ""
    info "Details: README > Supported hardware."
}

# ------------------------------------------------------------- 1. preflight
step "Checking this machine"
[ "$(id -u)" = 0 ] || die "Run as root:  sudo bash $0"
[ -d /run/systemd/system ] || die "systemd is required (this looks like a container or a non-systemd OS)."
if [ -r /etc/os-release ]; then . /etc/os-release; ok "${PRETTY_NAME:-Linux}"; fi
command -v pveversion >/dev/null && ok "Proxmox VE $(pveversion | cut -d/ -f2)"
HAVE_APT=0; command -v apt-get >/dev/null && HAVE_APT=1
[ "$HAVE_APT" = 1 ] || warn "apt-get not found: install python3 and python3-venv yourself if the next step fails."
[ -f "$SRC/backend/pyproject.toml" ] || die "Run this from a FanManager checkout (scripts/install.sh)."
[ -d "$SRC/frontend/dist" ] || die "frontend/dist is missing from this checkout."

# -------------------------------------------------------------- 2. packages
step "Python"
need_pkgs=()
command -v python3 >/dev/null || need_pkgs+=(python3)
if command -v python3 >/dev/null; then
    python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' || die "Python 3.9+ is required (found $(python3 -V))."
    python3 -c 'import ensurepip, venv' 2>/dev/null || need_pkgs+=(python3-venv)
else
    need_pkgs+=(python3-venv)
fi
if [ ${#need_pkgs[@]} -gt 0 ]; then
    [ "$HAVE_APT" = 1 ] || die "Missing: ${need_pkgs[*]}. Install them and re-run."
    info "Needs: ${need_pkgs[*]}"
    ask "Install ${need_pkgs[*]} with apt-get?" y || die "Install ${need_pkgs[*]} and re-run."
    if ! DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "${need_pkgs[@]}" >/dev/null 2>&1; then
        info "Refreshing package lists..."
        apt-get update -qq >/dev/null 2>&1 || warn "apt-get update reported errors (often the Proxmox enterprise repo without a subscription)."
        DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "${need_pkgs[@]}" >/dev/null \
            || die "Could not install ${need_pkgs[*]}. Check your apt sources (Proxmox: enable the no-subscription repo)."
    fi
fi
ok "$(python3 -V) with venv"

# ------------------------------------------------------------ 3. CPU sensor
step "CPU temperature sensor"
if has_cpu_temp; then
    ok "found ($(hwmon_names | grep -E '^(coretemp|k10temp|zenpower|cpu_thermal)$' | head -1 || echo labelled sensor))"
else
    vendor="$(awk '/^vendor_id/ {print $3; exit}' /proc/cpuinfo 2>/dev/null || true)"
    case "$vendor" in
        GenuineIntel) mod=coretemp ;;
        AuthenticAMD|HygonGenuine) mod=k10temp ;;
        *) mod="" ;;
    esac
    if [ -n "$mod" ] && modprobe "$mod" 2>/dev/null && sleep 1 && has_cpu_temp; then
        persist_module "$mod"; ok "loaded $mod (and added it to $MODULES_CONF)"
    else
        warn "No CPU temperature sensor. FanManager will monitor but refuse manual/curve control until one exists."
    fi
fi

# --------------------------------------------------------------- 4. fan chip
step "Fan controller"
if [ -z "$(board_pwm_chips)" ]; then
    info "No fan controller is visible yet; looking for the right driver..."
    dmi_vendor="$(cat /sys/class/dmi/id/sys_vendor 2>/dev/null || true)"
    dmi_product="$(cat /sys/class/dmi/id/product_name 2>/dev/null || true)"
    candidates=(nct6775 it87 f71882fg w83627ehf nct6683)
    [[ "$dmi_vendor" =~ Dell ]] && candidates=(dell-smm-hwmon "${candidates[@]}")
    for mod in "${candidates[@]}"; do
        if lsmod | grep -q "^${mod//-/_} "; then continue; fi
        modprobe "$mod" 2>/dev/null || continue
        sleep 1
        if [ -n "$(board_pwm_chips)" ]; then
            persist_module "$mod"; ok "loaded $mod (and added it to $MODULES_CONF)"; break
        fi
        if [ "$mod" = nct6683 ] && [ -n "$(readonly_pwm_chips)" ]; then
            # Read-only, but worth keeping for this boot: fan speeds show up in the
            # dashboard. Not persisted, because it blocks the nct6687d driver.
            ok "loaded nct6683 for monitoring (fan speeds read-only; not kept across reboots)"
            continue
        fi
        modprobe -r "$mod" 2>/dev/null || true     # didn't help: leave the system as it was
    done
fi
chips="$(board_pwm_chips | sort -u | tr '\n' ' ')"
if [ -n "$chips" ]; then
    ok "fan controller: $chips"
    if [[ "$chips" =~ (^| )nct67 ]]; then info "Nuvoton NCT67xx: the chip family verified on real hardware."
    else info "Non-Nuvoton chip: supported, and the self-test below checks the BIOS handback on it."; fi
else
    echo
    ro_chips="$(readonly_pwm_chips | sort -u | tr '\n' ' ')"
    if [[ "$ro_chips" =~ nct668[367] ]]; then
        nct6687_help
    elif [ -n "$ro_chips" ]; then
        info "Fan controller $ro_chips was found, but its driver exposes fan speeds read-only."
        info "FanManager can monitor these fans but not control them."
    elif [ -e /dev/ipmi0 ] || [[ "${dmi_product:-}" =~ PowerEdge|ProLiant ]]; then
        info "This looks like a server with a management controller (iDRAC / iLO / IPMI)."
        info "Its fans are controlled by the BMC, not by Linux, so FanManager cannot drive them."
    elif dmesg 2>/dev/null | grep -qiE 'resource conflicts with ACPI|ACPI region'; then
        info "The kernel found your fan chip but ACPI reserved it. Add the boot option"
        info "  acpi_enforce_resources=lax"
        info "  GRUB:         add it to GRUB_CMDLINE_LINUX_DEFAULT in /etc/default/grub, then update-grub"
        info "  systemd-boot: append it to /etc/kernel/cmdline, then proxmox-boot-tool refresh"
        info "reboot, and run this installer again."
    else
        info "No supported fan controller was detected. Try:  apt-get install lm-sensors && sensors-detect"
        info "Newer ITE chips (it8689/it8696...) need the out-of-tree it87 driver."
    fi
    ask "Install anyway in monitoring-only mode (temperatures, no fan control)?" n \
        || die "No controllable fans found."
    warn "Installed without a fan controller: monitoring only."
fi

# -------------------------------------------------------------- 5. conflicts
step "Other fan-control software"
conflict=0
for svc in fancontrol thinkfan; do
    if systemctl is-active --quiet "$svc" 2>/dev/null || systemctl is-enabled --quiet "$svc" 2>/dev/null; then
        conflict=1
        info "$svc is installed and would fight FanManager over the same fans."
        if ask "Stop and disable $svc?" y; then
            systemctl disable --now "$svc" >/dev/null 2>&1 && ok "disabled $svc"
        else
            warn "$svc left running: the two will overwrite each other's fan speeds."
        fi
    fi
done
[ "$conflict" = 1 ] || ok "none found"

# ------------------------------------------------------------------- 6. port
step "Web port $WEB_PORT"
[[ "$WEB_PORT" =~ ^[0-9]+$ ]] && [ "$WEB_PORT" -ge 1 ] && [ "$WEB_PORT" -le 65535 ] || die "Invalid port: $WEB_PORT"
holder="$(ss -ltnpH "sport = :$WEB_PORT" 2>/dev/null | head -1 || true)"
if [ -n "$holder" ] && ! systemctl is-active --quiet fanmanager-web 2>/dev/null; then
    die "Port $WEB_PORT is already in use ($holder). Re-run with --port <free port>."
fi
ok "available"

# ---------------------------------------------------------------- 7. install
step "Installing FanManager"
id "$SVC_USER" &>/dev/null || { useradd --system --home-dir "$DATA_DIR" --shell /usr/sbin/nologin "$SVC_USER"; ok "created service user $SVC_USER"; }
mkdir -p "$PREFIX" "$DATA_DIR" "$CONFIG_DIR" "$RUN_DIR"
chown "$SVC_USER:$SVC_USER" "$DATA_DIR"; chmod 2770 "$DATA_DIR"
# The DB is written only by the unprivileged web user; the root daemon reads it.
[ -f "$DATA_DIR/fanmanager.db" ] && cp -a "$DATA_DIR/fanmanager.db" "$DATA_DIR/fanmanager.db.bak.$(date +%s)"
touch "$DATA_DIR/fanmanager.db"; chown "$SVC_USER:$SVC_USER" "$DATA_DIR/fanmanager.db"; chmod 664 "$DATA_DIR/fanmanager.db"

[ -x "$VENV/bin/python" ] || python3 -m venv "$VENV"
"$VENV/bin/pip" install -q --upgrade pip >/dev/null
info "Installing Python packages into $VENV (nothing goes into the system Python)..."
"$VENV/bin/pip" install -q "$SRC/backend" || die "pip install failed (no internet access?)."
ok "application installed"

rm -rf "$PREFIX/frontend"; cp -r "$SRC/frontend/dist" "$PREFIX/frontend"
ok "dashboard installed"

if [ ! -f "$CONFIG_DIR/config.env" ]; then
    cat > "$CONFIG_DIR/config.env" <<EOF
FANMANAGER_HOST=0.0.0.0
FANMANAGER_PORT=$WEB_PORT
FANMANAGER_DB_PATH=$DATA_DIR/fanmanager.db
FANMANAGER_CTRL_SOCKET=$RUN_DIR/ctrl.sock
FANMANAGER_STATIC_DIR=$PREFIX/frontend
FANMANAGER_LOG_LEVEL=INFO
EOF
    ok "config written to $CONFIG_DIR/config.env"
else
    sed -i "s/^FANMANAGER_PORT=.*/FANMANAGER_PORT=$WEB_PORT/" "$CONFIG_DIR/config.env"
    ok "kept existing config ($CONFIG_DIR/config.env)"
fi
chown root:"$SVC_USER" "$CONFIG_DIR/config.env"; chmod 640 "$CONFIG_DIR/config.env"

ln -sf "$VENV/bin/fanmanager-passwd" /usr/local/sbin/fanmanager-passwd
PASSWORD_OUT="$("$VENV/bin/fanmanager-passwd" --config "$CONFIG_DIR/config.env" --if-unset --generate)"
NEW_PASSWORD="$(printf '%s\n' "$PASSWORD_OUT" | sed -n 's/.*admin \/ //p' | tr -d ' ')"
[ -n "$NEW_PASSWORD" ] && ok "admin password generated" || ok "kept existing admin password"

cp "$SRC/systemd/fanmanager-ctrl.service" "$SRC/systemd/fanmanager-web.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable -q fanmanager-ctrl.service fanmanager-web.service
ok "systemd services installed (fans are handed back to the BIOS whenever the daemon stops)"

# ------------------------------------------------------------------ 8. start
step "Starting services"
systemctl restart fanmanager-ctrl.service fanmanager-web.service
healthy=0
for _ in $(seq 1 30); do
    if systemctl is-active --quiet fanmanager-ctrl && systemctl is-active --quiet fanmanager-web \
       && "$VENV/bin/python" -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:$WEB_PORT/api/v1/health', timeout=2)" 2>/dev/null; then
        healthy=1; break
    fi
    sleep 1
done
if [ "$healthy" = 1 ]; then
    ok "control daemon and web server are running"
else
    journalctl -u fanmanager-ctrl -u fanmanager-web -n 15 --no-pager | sed 's/^/    /'
    die "Services did not become healthy (log above)."
fi

# -------------------------------------------------------------- 9. self-test
step "Hardware self-test"
SELFTEST_STATUS=0
if [ "$RUN_SELFTEST" = 1 ] && [ -n "$chips" ]; then
    info "Switching one idle fan to manual at its current speed and back to BIOS control..."
    "$VENV/bin/python" -m fanmanager.ctrl.selftest || SELFTEST_STATUS=$?
    case "$SELFTEST_STATUS" in
        0) ok "this board is safe to control" ;;
        1) warn "self-test passed with warnings (see above)" ;;
        *) warn "HANDBACK FAILED: this board's driver did not accept the BIOS automatic mode."
           info "FanManager left that fan at 100% instead. Do NOT use manual/curve control on this"
           info "board until this is resolved; please report the chip name and output above." ;;
    esac
else
    "$VENV/bin/python" -m fanmanager.ctrl.selftest --no-handback || true
    info "(handback test skipped)"
fi

# ---------------------------------------------------------------- 10. summary
step "Done"
ip="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo
echo "  ${B}Dashboard:${N}  http://${ip:-$(hostname)}:$WEB_PORT"
if [ -n "$NEW_PASSWORD" ]; then
    echo "  ${B}Login:${N}      admin / ${B}$NEW_PASSWORD${N}"
    echo "              saved for later in /root/fanmanager-admin-password (root only)"
    echo "              change it any time with: sudo fanmanager-passwd"
else
    if [ -f /root/fanmanager-admin-password ]; then
        echo "  ${B}Login:${N}      admin / see: sudo cat /root/fanmanager-admin-password"
    else
        echo "  ${B}Login:${N}      admin / (the password you set; reset with: sudo fanmanager-passwd)"
    fi
fi
echo
echo "  Next: sign in -> Scan Hardware -> check each fan card -> Identify... to confirm."
echo "  Fans stay under BIOS control until you change a fan's mode."
if [ ${#WARNINGS[@]} -gt 0 ]; then
    echo; echo "  ${Y}Warnings:${N}"; for w in "${WARNINGS[@]}"; do echo "   - $w"; done
fi
echo
if [ "$SELFTEST_STATUS" -ge 2 ]; then exit 2; fi
exit 0
