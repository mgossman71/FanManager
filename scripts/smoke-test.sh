#!/usr/bin/env bash
# Live two-process smoke test in simulation mode (no hardware): real ctrl
# daemon + real web server over the real Unix socket.
#   bash scripts/smoke-test.sh             # pve4 snapshot (Nuvoton nct6798)
#   bash scripts/smoke-test.sh it87_amd    # ITE it8688 + AMD k10temp + amdgpu
set -euo pipefail
cd "$(dirname "$0")/.."
PY="$PWD/.venv/bin/python"
S=$(mktemp -d /tmp/fmXXXX)            # short path: macOS caps AF_UNIX at 104 bytes
trap 'kill $CTRL_PID $WEB_PID 2>/dev/null || true; rm -rf "$S"' EXIT
FIXTURE="${1:-pve4_live}"
echo "fixture: $FIXTURE"
cp -r "backend/tests/fixtures/$FIXTURE" "$S/hw"

export FANMANAGER_SIM_MODE=1 FANMANAGER_SIM_FIXTURE_DIR="$S/hw"
export FANMANAGER_CTRL_SOCKET="$S/c.sock" FANMANAGER_DB_PATH="$S/db.sqlite"
export FANMANAGER_HOST=127.0.0.1 FANMANAGER_PORT=18095 FANMANAGER_STATIC_DIR="$PWD/frontend/dist"
export FANMANAGER_JWT_SECRET=$(openssl rand -hex 32)
export FANMANAGER_ADMIN_PASSWORD_HASH=$("$PY" -c 'from fanmanager.web.auth import hash_password;print(hash_password("smoke-test-pw"))')

"$PY" -m fanmanager.ctrl > "$S/ctrl.log" 2>&1 & CTRL_PID=$!
sleep 1
"$PY" -m fanmanager.web > "$S/web.log" 2>&1 & WEB_PID=$!
sleep 3

B=http://127.0.0.1:18095/api/v1
j() { "$PY" -c "import sys,json;print(json.load(sys.stdin)$1)"; }
echo "unauthenticated /fans -> $(curl -s -o /dev/null -w %{http_code} $B/fans) (expect 401)"
T=$(curl -s $B/auth/login -H 'Content-Type: application/json' \
      -d '{"username":"admin","password":"smoke-test-pw"}' | j '["token"]')
H="Authorization: Bearer $T"
echo "sync -> $(curl -s -X POST $B/fans/sync -H "$H")"
F=$(curl -s $B/fans -H "$H" | j '[0]["id"]')
echo "manual 40% -> $(curl -s -X POST $B/fans/$F/mode -H "$H" -H 'Content-Type: application/json' \
      -d '{"mode":"manual","pwm_pct":40}' | j '["control_mode"]')"
echo "curve -> $(curl -s -X POST $B/fans/$F/mode -H "$H" -H 'Content-Type: application/json' \
      -d '{"mode":"curve"}' | j '["control_mode"]')"
echo "live frame fans -> $(curl -s $B/fans -H "$H" | j '.__len__()')"

echo "restart ctrl under a running web..."
kill -TERM $CTRL_PID; wait $CTRL_PID 2>/dev/null || true
grep -q "Restored pwm1" "$S/ctrl.log" && echo "  clean stop restored pwm1: OK"
"$PY" -m fanmanager.ctrl >> "$S/ctrl.log" 2>&1 & CTRL_PID=$!
sleep 1.5
echo "  restore via new daemon -> $(curl -s -o /dev/null -w %{http_code} -X POST $B/fans/$F/restore -H "$H") (expect 200)"

if grep -qiE "traceback" "$S/ctrl.log" "$S/web.log"; then
  echo "TRACEBACKS FOUND:"; grep -iE -A5 "traceback" "$S/ctrl.log" "$S/web.log"; exit 1
fi
echo "smoke test passed"
