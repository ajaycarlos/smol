#!/usr/bin/env bash
# User-local (zero-sudo) installer for SMOL on Linux desktop distributions.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
APP_DIR="$DATA_HOME/smol"
BIN_DIR="$HOME/.local/bin"
APPS_DIR="$DATA_HOME/applications"
ICONS_DIR="$DATA_HOME/icons/hicolor"
PIXMAPS_DIR="$DATA_HOME/pixmaps"

echo "Installing SMOL to $APP_DIR..."
rm -rf "$APP_DIR"
mkdir -p "$APP_DIR" "$BIN_DIR" "$APPS_DIR" "$DATA_HOME/icons" "$ICONS_DIR" "$PIXMAPS_DIR"
chmod 755 "$DATA_HOME/icons" "$ICONS_DIR" >/dev/null 2>&1 || true
cp -a "$SCRIPT_DIR/app/." "$APP_DIR/"
chmod +x "$APP_DIR/smol"

ln -sf "$APP_DIR/smol" "$BIN_DIR/smol"

# PyInstaller 6+ stores datas under _internal/assets; older builds use assets/
if [[ -d "$APP_DIR/_internal/assets/icons" ]]; then
    ICONS_SRC="$APP_DIR/_internal/assets/icons"
elif [[ -d "$APP_DIR/assets/icons" ]]; then
    ICONS_SRC="$APP_DIR/assets/icons"
else
    ICONS_SRC="$SCRIPT_DIR"
fi

# Ensure hicolor index.theme exists so gtk-update-icon-cache writes a valid cache
if [[ ! -f "$ICONS_DIR/index.theme" ]]; then
    if [[ -f "/usr/share/icons/hicolor/index.theme" ]]; then
        cp -f "/usr/share/icons/hicolor/index.theme" "$ICONS_DIR/index.theme"
    else
        cat > "$ICONS_DIR/index.theme" <<'THEME'
[Icon Theme]
Name=Hicolor
Comment=Fallback icon theme
Hidden=true
Directories=16x16/apps,24x24/apps,32x32/apps,48x48/apps,64x64/apps,128x128/apps,256x256/apps,512x512/apps,scalable/apps

[16x16/apps]
Size=16
Context=Applications
Type=Threshold

[24x24/apps]
Size=24
Context=Applications
Type=Threshold

[32x32/apps]
Size=32
Context=Applications
Type=Threshold

[48x48/apps]
Size=48
Context=Applications
Type=Threshold

[64x64/apps]
Size=64
Context=Applications
Type=Threshold

[128x128/apps]
Size=128
Context=Applications
Type=Threshold

[256x256/apps]
Size=256
Context=Applications
Type=Threshold

[512x512/apps]
Size=512
Context=Applications
Type=Threshold

[scalable/apps]
Size=48
MinSize=1
MaxSize=512
Context=Applications
Type=Scalable
THEME
    fi
fi

for sz in 16 24 32 48 64 128 256; do
    if [[ -f "$ICONS_SRC/smol_app_icon_${sz}.png" ]]; then
        mkdir -p "$ICONS_DIR/${sz}x${sz}/apps"
        cp -f "$ICONS_SRC/smol_app_icon_${sz}.png" "$ICONS_DIR/${sz}x${sz}/apps/smol.png"
        chmod 644 "$ICONS_DIR/${sz}x${sz}/apps/smol.png"
    fi
done
if [[ -f "$ICONS_SRC/smol_app_icon.png" ]]; then
    mkdir -p "$ICONS_DIR/512x512/apps"
    cp -f "$ICONS_SRC/smol_app_icon.png" "$ICONS_DIR/512x512/apps/smol.png"
    chmod 644 "$ICONS_DIR/512x512/apps/smol.png"
fi
if [[ -f "$ICONS_SRC/smol_mark.svg" ]]; then
    mkdir -p "$ICONS_DIR/scalable/apps"
    cp -f "$ICONS_SRC/smol_mark.svg" "$ICONS_DIR/scalable/apps/smol.svg"
    chmod 644 "$ICONS_DIR/scalable/apps/smol.svg"
fi
if [[ -f "$ICONS_SRC/smol_app_icon_256.png" ]]; then
    cp -f "$ICONS_SRC/smol_app_icon_256.png" "$PIXMAPS_DIR/smol.png"
    cp -f "$ICONS_SRC/smol_app_icon_256.png" "$DATA_HOME/icons/smol.png"
    chmod 644 "$PIXMAPS_DIR/smol.png" "$DATA_HOME/icons/smol.png"
elif [[ -f "$SCRIPT_DIR/icon.png" ]]; then
    mkdir -p "$ICONS_DIR/256x256/apps"
    cp -f "$SCRIPT_DIR/icon.png" "$ICONS_DIR/256x256/apps/smol.png"
    cp -f "$SCRIPT_DIR/icon.png" "$PIXMAPS_DIR/smol.png"
    cp -f "$SCRIPT_DIR/icon.png" "$DATA_HOME/icons/smol.png"
    chmod 644 "$ICONS_DIR/256x256/apps/smol.png" "$PIXMAPS_DIR/smol.png" "$DATA_HOME/icons/smol.png"
fi
chmod 644 "$ICONS_DIR/index.theme" >/dev/null 2>&1 || true

# Update icon caches before installing the .desktop entry so menus never cache a missing icon
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "$ICONS_DIR" >/dev/null 2>&1 || true
fi
if command -v update-icon-caches >/dev/null 2>&1; then
    update-icon-caches "$ICONS_DIR" >/dev/null 2>&1 || true
fi
if command -v xdg-icon-resource >/dev/null 2>&1; then
    xdg-icon-resource forceupdate >/dev/null 2>&1 || true
fi
touch -c "$ICONS_DIR" >/dev/null 2>&1 || true

DESKTOP_ICON="smol"
if [[ -f "$ICONS_DIR/256x256/apps/smol.png" ]]; then
    DESKTOP_ICON="$ICONS_DIR/256x256/apps/smol.png"
elif [[ -f "$DATA_HOME/icons/smol.png" ]]; then
    DESKTOP_ICON="$DATA_HOME/icons/smol.png"
fi
sed -e "s|^Exec=.*|Exec=$APP_DIR/smol|" -e "s|^Icon=.*|Icon=$DESKTOP_ICON|" "$SCRIPT_DIR/smol.desktop" > "$APPS_DIR/smol.desktop"
chmod 644 "$APPS_DIR/smol.desktop"
touch -c "$APPS_DIR/smol.desktop" >/dev/null 2>&1 || true

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
fi
for sycoca in kbuildsycoca6 kbuildsycoca5; do
    if command -v "$sycoca" >/dev/null 2>&1; then
        "$sycoca" --noincremental >/dev/null 2>&1 || true
        break
    fi
done

echo "SMOL installed! Launch it from your Application Menu or run: $BIN_DIR/smol"
