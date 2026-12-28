#!/usr/bin/env bash
# Install VizGui with install.sh in a fresh distro container, check that it
# starts, then uninstall it. Run as root inside the container, with the
# source checkout mounted (default: the current directory). install.sh takes
# the "stable" branch, so point that at the commit to check first:
#
#   git branch -f stable
#   podman run --rm -v "$PWD:/src:ro" -w /src debian:trixie packaging/ci/install-check.sh
#
# EXPECT=refuse checks the other outcome: releases without PySide6 packages
# (Debian 12, Ubuntu 24.04) must stop with instructions and install nothing.
set -euo pipefail

SRC="${1:-$PWD}"
EXPECT="${EXPECT:-install}"
export DEBIAN_FRONTEND=noninteractive
export VIZGUI_REPO="$SRC" VIZGUI_DEST="$HOME/vizgui"
# The mounted checkout belongs to another user (on CI; rootless podman maps it
# to root), and git refuses to clone from it unless told it's safe. Written
# to the global config file because git isn't installed yet.
printf '[safe]\n\tdirectory = *\n' >> "$HOME/.gitconfig"

step() { printf '\n### %s\n' "$*"; }

# A fresh container runs as root without sudo; the installer calls sudo.
if ! command -v sudo >/dev/null 2>&1; then
    printf '#!/bin/sh\nexec "$@"\n' > /usr/local/bin/sudo
    chmod +x /usr/local/bin/sudo
fi
# Arch images ship without a package database; real systems have one.
if command -v pacman >/dev/null 2>&1; then
    pacman -Sy --noconfirm >/dev/null
fi

step "install.sh ($(. /etc/os-release && echo "$PRETTY_NAME"))"
set +e
bash "$SRC/install.sh" 2>&1 | tee /tmp/install.log
status=${PIPESTATUS[0]}
set -e

if [ "$EXPECT" = refuse ]; then
    step "expecting a clear refusal"
    [ "$status" -eq 1 ] || { echo "FAIL: exit status $status, expected 1"; exit 1; }
    grep -q "No packages were installed" /tmp/install.log \
        || { echo "FAIL: no explanation printed"; exit 1; }
    [ ! -e "$HOME/.local/bin/viz-gui" ] || { echo "FAIL: launcher was installed"; exit 1; }
    echo "PASS: refused with instructions, installed nothing"
    exit 0
fi

[ "$status" -eq 0 ] || { echo "FAIL: install.sh exited with $status"; exit 1; }

step "installed files"
for f in "$HOME/.local/bin/viz-gui" "$HOME/.local/share/applications/vizgui.desktop" \
         "$HOME/.local/share/icons/hicolor/256x256/apps/vizgui.png"; do
    [ -e "$f" ] || { echo "FAIL: missing $f"; exit 1; }
    echo "ok  $f"
done
gc="$(command -v go-chromecast || echo "$HOME/.local/bin/go-chromecast")"
"$gc" --help >/dev/null 2>&1 || { echo "FAIL: go-chromecast doesn't run ($gc)"; exit 1; }
echo "ok  $gc runs"

step "VizGui starts (offscreen)"
rm -f /tmp/smoke.json
QT_QPA_PLATFORM=offscreen VIZGUI_SMOKE_TEST=/tmp/smoke.json \
    timeout 90 "$HOME/.local/bin/viz-gui" > /tmp/app.log 2>&1 || true
if [ ! -s /tmp/smoke.json ]; then
    echo "FAIL: VizGui didn't start. Its output:"; cat /tmp/app.log; exit 1
fi
cat /tmp/smoke.json
grep -q '"VizGui' /tmp/smoke.json || { echo "FAIL: no VizGui window"; exit 1; }
# The new interface, not the classic window it falls back to when a Qt Quick
# package is missing (the installer must have installed them all).
grep -q '"interface": "qml"' /tmp/smoke.json \
    || { echo "FAIL: the new interface didn't open. Its output:"; cat /tmp/app.log; exit 1; }

step "install.sh --uninstall"
bash "$SRC/install.sh" --uninstall
[ ! -e "$HOME/.local/bin/viz-gui" ] || { echo "FAIL: launcher left behind"; exit 1; }
[ -d "$VIZGUI_DEST" ] || { echo "FAIL: uninstall deleted the app folder"; exit 1; }
echo "PASS: installed, started and uninstalled"
