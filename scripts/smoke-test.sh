#!/usr/bin/env bash
# Live two-process smoke test in simulation mode (macOS dev, no hardware).
set -e
cd "$(dirname "$0")/.."
source .venv/bin/activate
cd backend
FIX="$(pwd)/tests/fixtures/pve4"
export FANMANAGER_CTRL_SOCKET=/tmp/fm_ctrl.sock FANMANAGER_DB_PATH=/tmp/fm.db FANMANAGER_PORT=8095
rm -f /tmp/fm_ctrl.sock /tmp/fm.db

FANMANAGER_SIM_MODE=1 FANMANAGER_SIM_FIXTURE_DIR="$FIX" \
  python3 -m fanmanager.ctrl > /tmp/ctrl.log 2>&1 &
CTRL_PID=$!
sleep 2

python3 -m fanmanager.web > /tmp/web.log 2>&1 &
WEB_PID=$!
sleep 4

echo "=== health ==="
curl -s localhost:8095/api/v1/health; echo
echo "=== controllers ==="
curl -s localhost:8095/api/v1/hardware/controllers | head -c 180; echo
echo "=== sync ==="
curl -s -X POST localhost:8095/api/v1/fans/sync; echo
echo "=== fans (count + first) ==="
curl -s localhost:8095/api/v1/fans | head -c 360; echo
echo "=== login ==="
curl -s -X POST localhost:8095/api/v1/auth/login -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"admin"}' | head -c 120; echo
echo "=== temperatures ==="
curl -s localhost:8095/api/v1/sensors/temperature | head -c 320; echo

kill $WEB_PID $CTRL_PID 2>/dev/null || true