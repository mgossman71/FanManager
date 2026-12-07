#!/usr/bin/env bash
# FanManager upgrade: pull the latest code, then re-run the installer, which is
# idempotent -- it keeps your config, password and fan settings, backs up the
# database, installs new code/units, restarts and re-runs the self-test.
#
#   sudo bash scripts/upgrade.sh [installer options, e.g. --port 9000]
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
if [ -d "$SRC/.git" ]; then
    echo "Pulling latest code in $SRC..."
    git -C "$SRC" pull -q --ff-only || { echo "git pull failed (local changes?). Resolve and re-run."; exit 1; }
fi
exec bash "$SRC/scripts/install.sh" "$@"
