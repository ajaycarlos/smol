#!/usr/bin/env bash
# User-local (zero-sudo) installer for SMOL on Linux desktop distributions.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/smol"
BIN_DIR="$HOME/.local/bin"
APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICONS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor"

echo "Installing SMOL to $APP_DIR..."
rm -rf "$APP_DIR"
mkdir -p "$APP_DIR" "$BIN_DIR" "$APPS_DIR"
cp -a "$SCRIPT_DIR/app/." "$APP_DIR/"
chmod +x "$APP_DIR/smol"

ln -sf "$APP_DIR/smol" "$BIN_DIR/smol"

for sz in 32 64 128 256; do
    if [[ -f "$APP_DIR/assets/icons/smol_app_icon_${sz}.png" ]]; then
        mkdir -p "$ICONS_DIR/${sz}x${sz}/apps"
        cp -f "$APP_DIR/assets/icons/smol_app_icon_${sz}.png" "$ICONS_DIR/${sz}x${sz}/apps/smol.png"
    fi
done
if [[ -f "$APP_DIR/assets/icons/smol_app_icon.png" ]]; then
    mkdir -p "$ICONS_DIR/512x512/apps"
    cp -f "$APP_DIR/assets/icons/smol_app_icon.png" "$ICONS_DIR/512x512/apps/smol.png"
fi
if [[ -f "$APP_DIR/assets/icons/smol_mark.svg" ]]; then
    mkdir -p "$ICONS_DIR/scalable/apps"
    cp -f "$APP_DIR/assets/icons/smol_mark.svg" "$ICONS_DIR/scalable/apps/smol.svg"
fi

sed "s|^Exec=.*|Exec=$APP_DIR/smol|" "$SCRIPT_DIR/smol.desktop" > "$APPS_DIR/smol.desktop"
chmod 644 "$APPS_DIR/smol.desktop"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "$ICONS_DIR" >/dev/null 2>&1 || true
fi

echo "SMOL installed! Launch it from your Application Menu or run: $BIN_DIR/smol"
