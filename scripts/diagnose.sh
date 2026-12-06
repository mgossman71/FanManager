#!/usr/bin/env bash
# FanManager — read-only diagnostics. Run on the Proxmox host to see why the
# dashboard/API is unreachable. Makes NO changes; safe to run any time.
#
#   sudo bash scripts/diagnose.sh
INSTALL_PREFIX="/opt/fanmanager"
VENV_DIR="$INSTALL_PREFIX/venv"
DATA_DIR="/var/lib/fanmanager"
CONFIG_DIR="/etc/fanmanager"
WEB_PORT="${FANMANAGER_PORT:-8095}"

line() { echo; echo "===== $* ====="; }

line "Systemd units"
systemctl list-unit-files 2>/dev/null | grep -i fanmanager || echo "NO fanmanager units installed (installer did not finish)"

line "fanmanager-web status"
systemctl status fanmanager-web.service --no-pager -n 0 2>&1 | sed -n '1,12p' || true

line "fanmanager-ctrl status"
systemctl status fanmanager-ctrl.service --no-pager -n 0 2>&1 | sed -n '1,12p' || true

line "fanmanager-web recent logs"
journalctl -u fanmanager-web.service --no-pager -n 40 2>&1 || echo "(no journal available)"

line "fanmanager-ctrl recent logs"
journalctl -u fanmanager-ctrl.service --no-pager -n 20 2>&1 || echo "(no journal available)"

line "venv python"
if [ -x "$VENV_DIR/bin/python" ]; then
    "$VENV_DIR/bin/python" --version
    "$VENV_DIR/bin/python" -c "import fastapi, uvicorn, aiosqlite, pydantic; print('DEPS_OK')" \
        || echo "MISSING_PYTHON_DEPS (pip install into the venv did not complete — likely no PyPI access on this host)"
else
    echo "NO VENV at $VENV_DIR (install did not create it — was python3-venv installed?)"
fi

line "Listening sockets on :$WEB_PORT"
ss -tlnp 2>/dev/null | grep -w ":$WEB_PORT" || echo "NOTHING listening on :$WEB_PORT"

line "Local HTTP check (on the host itself)"
curl -s -o /dev/null -w "health_http_code=%{http_code}\n" "http://localhost:$WEB_PORT/api/v1/health" 2>&1 || echo "curl failed (nothing listening / wrong port)"

line "Install layout"
ls -la "$INSTALL_PREFIX" 2>/dev/null || echo "no $INSTALL_PREFIX"
echo "--- frontend ---"
ls "$INSTALL_PREFIX/frontend" 2>/dev/null | head || echo "no prebuilt frontend copied"
echo "--- config.env (secret masked) ---"
if [ -f "$CONFIG_DIR/config.env" ]; then
    sed -E 's/(JWT_SECRET=).*/\1<masked>/' "$CONFIG_DIR/config.env"
else
    echo "no config.env"
fi

line "Host basics"
echo "python3: $(command -v python3 || echo MISSING)"
python3 -m venv --help >/dev/null 2>&1 && echo "python3-venv: OK" || echo "python3-venv: MISSING (apt-get install -y python3-venv)"
echo "node/npm on host (not required): $(command -v npm || echo 'no npm — fine, frontend is prebuilt')"

line "Done"
echo "Paste the output above to identify the cause. Most common: MISSING_PYTHON_DEPS (no internet/PyPI on the host)."
