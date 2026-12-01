#!/usr/bin/env bash
# Build a self-contained .AppImage for SMOL on Linux (x86_64).
#
# Prerequisites:
#   - PyInstaller bundle already built in dist/smol/ (run build_linux.sh first)
#   - OR this script will invoke build_linux.sh automatically
#   - fuse / libfuse2 installed (required by appimagetool at runtime)
#
# Output:
#   dist/SMOL-<version>-x86_64.AppImage

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"

APP_VERSION="${APP_VERSION:-$(python3 -c "import re; print(re.search(r'__version__\s*=\s*[\"\'\']([^\"\'\']+)[\"\'\']', open('src/smol/__init__.py').read()).group(1))")}"

DIST_DIR="$REPO_ROOT/dist"
PYINSTALLER_BUNDLE="$DIST_DIR/smol"

# Build PyInstaller bundle if not present
if [[ ! -d "$PYINSTALLER_BUNDLE" ]]; then
    echo "PyInstaller bundle not found at $PYINSTALLER_BUNDLE; building first..."
    bash "$REPO_ROOT/build/scripts/build_linux.sh"
fi

# Download appimagetool if not already available
APPIMAGETOOL="$REPO_ROOT/build/.appimagetool"
if [[ ! -x "$APPIMAGETOOL" ]]; then
    echo "Downloading appimagetool..."
    curl -fSL -o "$APPIMAGETOOL" \
        "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage"
    chmod +x "$APPIMAGETOOL"
fi

# Stage AppDir structure
APPDIR="$REPO_ROOT/build/.AppDir"
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin"
mkdir -p "$APPDIR/usr/share/applications"
mkdir -p "$APPDIR/usr/share/icons/hicolor/scalable/apps"
mkdir -p "$APPDIR/usr/share/metainfo"

# Copy PyInstaller bundle
cp -a "$PYINSTALLER_BUNDLE/." "$APPDIR/usr/bin/"

# Desktop entry
cat > "$APPDIR/smol.desktop" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=SMOL
GenericName=Local File Compressor
Comment=Hold. Drag. Drop. SMOL. — Offline file compressor for images, PDFs, Office docs, media, and archives
Exec=smol
Icon=smol
Terminal=false
Categories=Utility;Archiving;Compression;
Keywords=compress;shrink;pdf;image;video;zip;donut;
StartupNotify=true
StartupWMClass=SMOL
EOF
cp "$APPDIR/smol.desktop" "$APPDIR/usr/share/applications/smol.desktop"

# Icons
if [[ -f "$REPO_ROOT/assets/icons/smol_app_icon_256.png" ]]; then
    cp "$REPO_ROOT/assets/icons/smol_app_icon_256.png" "$APPDIR/smol.png"
    cp "$REPO_ROOT/assets/icons/smol_app_icon_256.png" "$APPDIR/.DirIcon"
    for sz in 16 24 32 48 64 128 256; do
        if [[ -f "$REPO_ROOT/assets/icons/smol_app_icon_${sz}.png" ]]; then
            mkdir -p "$APPDIR/usr/share/icons/hicolor/${sz}x${sz}/apps"
            cp "$REPO_ROOT/assets/icons/smol_app_icon_${sz}.png" \
               "$APPDIR/usr/share/icons/hicolor/${sz}x${sz}/apps/smol.png"
        fi
    done
fi
if [[ -f "$REPO_ROOT/assets/icons/smol_app_icon.png" ]]; then
    mkdir -p "$APPDIR/usr/share/icons/hicolor/512x512/apps"
    cp "$REPO_ROOT/assets/icons/smol_app_icon.png" \
       "$APPDIR/usr/share/icons/hicolor/512x512/apps/smol.png"
fi
if [[ -f "$REPO_ROOT/assets/icons/smol_mark.svg" ]]; then
    cp "$REPO_ROOT/assets/icons/smol_mark.svg" \
       "$APPDIR/usr/share/icons/hicolor/scalable/apps/smol.svg"
fi
if [[ -f "/usr/share/icons/hicolor/index.theme" ]]; then
    cp -f "/usr/share/icons/hicolor/index.theme" "$APPDIR/usr/share/icons/hicolor/index.theme"
fi

# AppRun script — launcher that sets up the environment
cat > "$APPDIR/AppRun" <<'APPRUN'
#!/bin/bash
HERE="$(dirname "$(readlink -f "${0}")")"
exec "$HERE/usr/bin/smol" "$@"
APPRUN
chmod +x "$APPDIR/AppRun"

# AppStream metainfo (optional but good practice)
cat > "$APPDIR/usr/share/metainfo/smol.appdata.xml" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<component type="desktop-application">
  <id>smol</id>
  <name>SMOL</name>
  <summary>Hold. Drag. Drop. SMOL. — Local-first desktop file compressor</summary>
  <metadata_license>MIT</metadata_license>
  <project_license>MIT</project_license>
  <developer_name>ajaycarlos</developer_name>
  <description>
    <p>A lightweight, 100% offline desktop file-compression utility built around
    a floating radial donut target for images, PDFs, Office docs, media, and ZIPs.</p>
  </description>
  <url type="homepage">https://github.com/ajaycarlos/smol-DnD-file-compressor</url>
  <provides>
    <binary>smol</binary>
  </provides>
  <releases>
    <release version="${APP_VERSION}" />
  </releases>
</component>
EOF

# Build AppImage
APPIMAGE_OUT="$DIST_DIR/SMOL-${APP_VERSION}-x86_64.AppImage"

# appimagetool needs ARCH set
export ARCH=x86_64

# Try running appimagetool; if it fails due to FUSE, extract and run
if "$APPIMAGETOOL" --no-appstream "$APPDIR" "$APPIMAGE_OUT" 2>/dev/null; then
    echo "Created AppImage: $APPIMAGE_OUT"
else
    echo "appimagetool FUSE mount failed; extracting and retrying..."
    EXTRACT_DIR="$REPO_ROOT/build/.appimagetool-extracted"
    rm -rf "$EXTRACT_DIR"
    cd "$REPO_ROOT/build"
    "$APPIMAGETOOL" --appimage-extract 2>/dev/null || true
    if [[ -d "$REPO_ROOT/build/squashfs-root" ]]; then
        mv "$REPO_ROOT/build/squashfs-root" "$EXTRACT_DIR"
    fi
    cd "$REPO_ROOT"
    if [[ -x "$EXTRACT_DIR/AppRun" ]]; then
        "$EXTRACT_DIR/AppRun" --no-appstream "$APPDIR" "$APPIMAGE_OUT"
        echo "Created AppImage: $APPIMAGE_OUT"
    else
        echo "ERROR: Could not run appimagetool. Ensure libfuse2 is installed."
        exit 1
    fi
    rm -rf "$EXTRACT_DIR"
fi

rm -rf "$APPDIR"
echo "AppImage build completed: $APPIMAGE_OUT"
