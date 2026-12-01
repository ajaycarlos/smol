#!/usr/bin/env bash
# Complete uninstaller for user-local SMOL installations on Linux.

set -euo pipefail

DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
APP_DIR="$DATA_HOME/smol"
CONFIG_DIR="$CONFIG_HOME/smol"
AUTOSTART_FILE="$CONFIG_HOME/autostart/smol.desktop"
DESKTOP_FILE="$DATA_HOME/applications/smol.desktop"
BIN_LINK="$HOME/.local/bin/smol"
ICONS_DIR="$DATA_HOME/icons/hicolor"
PIXMAPS_FILE="$DATA_HOME/pixmaps/smol.png"

if [[ -x "$APP_DIR/smol" ]]; then
    "$APP_DIR/smol" --uninstall || true
fi

rm -rf "$APP_DIR" "$CONFIG_DIR"
rm -f "$AUTOSTART_FILE" "$DESKTOP_FILE" "$BIN_LINK" "$HOME/Desktop/smol.desktop" "$PIXMAPS_FILE" "$DATA_HOME/icons/smol.png"
for sz in 16 24 32 48 64 128 256 512; do
    rm -f "$ICONS_DIR/${sz}x${sz}/apps/smol.png"
done
rm -f "$ICONS_DIR/scalable/apps/smol.svg"

touch -c "$ICONS_DIR" >/dev/null 2>&1 || true
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$DATA_HOME/applications" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "$ICONS_DIR" >/dev/null 2>&1 || true
fi
if command -v update-icon-caches >/dev/null 2>&1; then
    update-icon-caches "$ICONS_DIR" >/dev/null 2>&1 || true
fi
if command -v xdg-icon-resource >/dev/null 2>&1; then
    xdg-icon-resource forceupdate >/dev/null 2>&1 || true
fi
for sycoca in kbuildsycoca6 kbuildsycoca5; do
    if command -v "$sycoca" >/dev/null 2>&1; then
        "$sycoca" --noincremental >/dev/null 2>&1 || true
        break
    fi
done

echo "SMOL has been completely uninstalled."
