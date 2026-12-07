#!/usr/bin/env bash
# FanManager one-line installer for a fresh server:
#
#   curl -fsSL https://raw.githubusercontent.com/mgossman71/FanManager/main/scripts/bootstrap.sh | sudo bash
#   ... | sudo bash -s -- --yes          # pass installer options after "-s --"
#
# Installs git if needed, clones (or updates) the repo in /opt/FanManager, then
# runs scripts/install.sh, which does every remaining step and asks before
# changing anything.
set -euo pipefail
REPO="${FANMANAGER_REPO:-https://github.com/mgossman71/FanManager.git}"
BRANCH="${FANMANAGER_BRANCH:-main}"
DIR="${FANMANAGER_DIR:-/opt/FanManager}"

[ "$(id -u)" = 0 ] || { echo "Run as root (pipe into: sudo bash)"; exit 1; }
if ! command -v git >/dev/null; then
    echo "Installing git..."
    command -v apt-get >/dev/null || { echo "Install git and re-run."; exit 1; }
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq git >/dev/null 2>&1 \
        || { apt-get update -qq >/dev/null 2>&1 || true; DEBIAN_FRONTEND=noninteractive apt-get install -y -qq git >/dev/null; }
fi
if [ -d "$DIR/.git" ]; then
    echo "Updating $DIR..."
    git -C "$DIR" fetch -q origin "$BRANCH"
    git -C "$DIR" checkout -q "$BRANCH"
    git -C "$DIR" pull -q --ff-only origin "$BRANCH"
else
    echo "Downloading FanManager to $DIR..."
    git clone -q --branch "$BRANCH" "$REPO" "$DIR"
fi
exec bash "$DIR/scripts/install.sh" "$@"
