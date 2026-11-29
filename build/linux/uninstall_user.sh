#!/usr/bin/env bash
# Complete uninstaller for user-local SMOL installations on Linux.

set -euo pipefail

APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/smol"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/smol"
AUTOSTART_FILE="${XDG_CONFIG_HOME:-$HOME/.config}/autostart/smol.desktop"
DESKTOP_FILE="${XDG_DATA_HOME:-$HOME/.local/share}/applications/smol.desktop"
BIN_LINK="$HOME/.local/bin/smol"
ICONS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor"

if [[ -x "$APP_DIR/smol" ]]; then
    "$APP_DIR/smol" --uninstall || true
fi

rm -rf "$APP_DIR" "$CONFIG_DIR"
rm -f "$AUTOSTART_FILE" "$DESKTOP_FILE" "$BIN_LINK" "$HOME/Desktop/smol.desktop"
for sz in 16 24 32 48 64 128 256 512; do
    rm -f "$ICONS_DIR/${sz}x${sz}/apps/smol.png"
done
rm -f "$ICONS_DIR/scalable/apps/smol.svg"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "${XDG_DATA_HOME:-$HOME/.local/share}/applications" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "$ICONS_DIR" >/dev/null 2>&1 || true
fi

echo "SMOL has been completely uninstalled."
