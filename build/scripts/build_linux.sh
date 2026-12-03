#!/usr/bin/env bash
# Build script for packaging SMOL on Linux (x86_64):
#   1. PyInstaller standalone bundle (dist/smol/)
#   2. User-local installer tarball (dist/smol-6.0.0-linux-x86_64.tar.gz)
#   3. Debian/Ubuntu/Linux Mint .deb package (dist/smol_6.0.0_amd64.deb) if dpkg-deb is available

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"

APP_VERSION="${APP_VERSION:-$(python3 -c "import re; print(re.search(r'__version__\s*=\s*[\"\'\']([^\"\'\']+)[\"\'\']', open('src/smol/__init__.py').read()).group(1))")}"

VENV_DIR="$REPO_ROOT/venv"
if [[ ! -x "$VENV_DIR/bin/python3" ]]; then
    echo "Creating canonical virtual environment at $VENV_DIR..."
    python3 -m venv "$VENV_DIR"
fi

PYTHON_BIN="$VENV_DIR/bin/python3"
echo "Building SMOL for Linux using $PYTHON_BIN..."
"$PYTHON_BIN" -m pip install -r "$REPO_ROOT/requirements.txt"

"$PYTHON_BIN" -c '
import importlib.util, sys
required = ["PyQt5", "PIL", "pynput", "Xlib", "PyInstaller"]
missing = [m for m in required if importlib.util.find_spec(m) is None]
if missing:
    raise SystemExit(f"Missing build/runtime dependencies in {sys.executable}: {missing}")
'

"$PYTHON_BIN" -m PyInstaller "$REPO_ROOT/build/pyinstaller_linux.spec" --noconfirm --clean

# 1. Build portable user-local tarball (zero-sudo install.sh + uninstall.sh)
STAGE_TAR="$REPO_ROOT/build/.stage_tar/smol-${APP_VERSION}-linux-x86_64"
rm -rf "$REPO_ROOT/build/.stage_tar"
mkdir -p "$STAGE_TAR/app"
cp -a "$REPO_ROOT/dist/smol/." "$STAGE_TAR/app/"
cp "$REPO_ROOT/build/linux/smol.desktop" "$STAGE_TAR/smol.desktop"
cp "$REPO_ROOT/assets/icons/smol_app_icon_256.png" "$STAGE_TAR/icon.png"
cp "$REPO_ROOT/assets/icons/smol_mark.svg" "$STAGE_TAR/icon.svg"
cp "$REPO_ROOT/build/linux/install_user.sh" "$STAGE_TAR/install.sh"
cp "$REPO_ROOT/build/linux/uninstall_user.sh" "$STAGE_TAR/uninstall.sh"
chmod +x "$STAGE_TAR/install.sh" "$STAGE_TAR/uninstall.sh"

TAR_OUT="$REPO_ROOT/dist/smol-${APP_VERSION}-linux-x86_64.tar.gz"
tar -C "$REPO_ROOT/build/.stage_tar" -czf "$TAR_OUT" "smol-${APP_VERSION}-linux-x86_64"
rm -rf "$REPO_ROOT/build/.stage_tar"
echo "Created Linux tarball installer: $TAR_OUT"

# 2. Build double-clickable .deb package for Linux Mint / Ubuntu / Debian
if command -v dpkg-deb >/dev/null 2>&1; then
    DEB_STAGE="$REPO_ROOT/build/.stage_deb"
    rm -rf "$DEB_STAGE"
    mkdir -p "$DEB_STAGE/DEBIAN"
    chmod 755 "$DEB_STAGE/DEBIAN"
    mkdir -p "$DEB_STAGE/opt/smol"
    mkdir -p "$DEB_STAGE/usr/local/bin"
    mkdir -p "$DEB_STAGE/usr/share/applications"
    mkdir -p "$DEB_STAGE/usr/share/icons/hicolor/scalable/apps"

    cp -a "$REPO_ROOT/dist/smol/." "$DEB_STAGE/opt/smol/"
    ln -sf "/opt/smol/smol" "$DEB_STAGE/usr/local/bin/smol"
    sed -e 's|^Exec=.*|Exec=/opt/smol/smol|' \
        -e 's|^Icon=.*|Icon=/usr/share/icons/hicolor/256x256/apps/smol.png|' \
        "$REPO_ROOT/build/linux/smol.desktop" > "$DEB_STAGE/usr/share/applications/smol.desktop"
    chmod 644 "$DEB_STAGE/usr/share/applications/smol.desktop"

    for sz in 16 24 32 48 64 128 256; do
        if [[ -f "$REPO_ROOT/assets/icons/smol_app_icon_${sz}.png" ]]; then
            mkdir -p "$DEB_STAGE/usr/share/icons/hicolor/${sz}x${sz}/apps"
            cp "$REPO_ROOT/assets/icons/smol_app_icon_${sz}.png" "$DEB_STAGE/usr/share/icons/hicolor/${sz}x${sz}/apps/smol.png"
            chmod 644 "$DEB_STAGE/usr/share/icons/hicolor/${sz}x${sz}/apps/smol.png"
        fi
    done
    mkdir -p "$DEB_STAGE/usr/share/icons/hicolor/512x512/apps" "$DEB_STAGE/usr/share/pixmaps"
    cp "$REPO_ROOT/assets/icons/smol_app_icon.png" "$DEB_STAGE/usr/share/icons/hicolor/512x512/apps/smol.png"
    cp "$REPO_ROOT/assets/icons/smol_mark.svg" "$DEB_STAGE/usr/share/icons/hicolor/scalable/apps/smol.svg"
    cp "$REPO_ROOT/assets/icons/smol_app_icon_256.png" "$DEB_STAGE/usr/share/pixmaps/smol.png"
    chmod 644 "$DEB_STAGE/usr/share/icons/hicolor/512x512/apps/smol.png" \
              "$DEB_STAGE/usr/share/icons/hicolor/scalable/apps/smol.svg" \
              "$DEB_STAGE/usr/share/pixmaps/smol.png"

    cat > "$DEB_STAGE/DEBIAN/control" <<EOF
Package: smol
Version: ${APP_VERSION}
Section: utils
Priority: optional
Architecture: amd64
Owner: ajaycarlos <https://buymeacoffee.com/ajaycarlos>
Maintainer: ajaycarlos <https://buymeacoffee.com/ajaycarlos>
Homepage: https://github.com/ajaycarlos/smol
Depends: libc6, libgl1, libxkbcommon-x11-0, libxcb-xinerama0
Recommends: ghostscript, ffmpeg
Description: Hold. Drag. Drop. Smol.
 A lightweight, 100% offline desktop file-compression utility built around
 a floating radial donut target for images, PDFs, Office docs, media, and ZIPs.
EOF
    chmod 644 "$DEB_STAGE/DEBIAN/control"

    cat > "$DEB_STAGE/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi
if command -v update-icon-caches >/dev/null 2>&1; then
    update-icon-caches /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi
if command -v xdg-icon-resource >/dev/null 2>&1; then
    xdg-icon-resource forceupdate >/dev/null 2>&1 || true
fi
touch -c /usr/share/icons/hicolor >/dev/null 2>&1 || true
touch -c /usr/share/applications/smol.desktop >/dev/null 2>&1 || true
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
fi
EOF
    chmod 755 "$DEB_STAGE/DEBIAN/postinst"

    cat > "$DEB_STAGE/DEBIAN/postrm" <<'EOF'
#!/bin/sh
set -e
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi
if command -v update-icon-caches >/dev/null 2>&1; then
    update-icon-caches /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi
if command -v xdg-icon-resource >/dev/null 2>&1; then
    xdg-icon-resource forceupdate >/dev/null 2>&1 || true
fi
touch -c /usr/share/icons/hicolor >/dev/null 2>&1 || true
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
fi
EOF
    chmod 755 "$DEB_STAGE/DEBIAN/postrm"

    DEB_OUT="$REPO_ROOT/dist/smol_${APP_VERSION}_amd64.deb"
    dpkg-deb --build --root-owner-group "$DEB_STAGE" "$DEB_OUT"
    rm -rf "$DEB_STAGE"
    echo "Created Debian/Ubuntu/Mint package: $DEB_OUT"
else
    echo "dpkg-deb not found; skipping .deb creation."
fi

echo "Build completed successfully. Artifacts available in dist/."
