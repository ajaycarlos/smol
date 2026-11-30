#!/usr/bin/env bash
# SMOL Linux Context Menu Installer
# Installs right-click context menu integration for KDE Dolphin and GNOME Nautilus.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "==> Installing SMOL Linux desktop context menus..."

# 1. KDE Dolphin ServiceMenus (KIO & kservices5)
KDE_KIO_DIR="${HOME}/.local/share/kio/servicemenus"
KDE_LEGACY_DIR="${HOME}/.local/share/kservices5/ServiceMenus"

mkdir -p "${KDE_KIO_DIR}" "${KDE_LEGACY_DIR}"
cp -f "${SCRIPT_DIR}/kde-servicemenus/smol-compress.desktop" "${KDE_KIO_DIR}/smol-compress.desktop"
cp -f "${SCRIPT_DIR}/kde-servicemenus/smol-compress.desktop" "${KDE_LEGACY_DIR}/smol-compress.desktop"
echo "  [OK] Installed KDE Dolphin ServiceMenu."

# 2. GNOME Nautilus Scripts
NAUTILUS_SCRIPTS_DIR="${HOME}/.local/share/nautilus/scripts"
mkdir -p "${NAUTILUS_SCRIPTS_DIR}"

cat <<'EOF' > "${NAUTILUS_SCRIPTS_DIR}/Compress with SMOL"
#!/usr/bin/env bash
# Nautilus script for SMOL
IFS=$'\n'
smol --target 200KB $NAUTILUS_SCRIPT_SELECTED_FILE_PATHS
EOF
chmod +x "${NAUTILUS_SCRIPTS_DIR}/Compress with SMOL"

cat <<'EOF' > "${NAUTILUS_SCRIPTS_DIR}/Compress to Smallest (SMOL)"
#!/usr/bin/env bash
# Nautilus script for SMOL smallest mode
IFS=$'\n'
smol --smallest $NAUTILUS_SCRIPT_SELECTED_FILE_PATHS
EOF
chmod +x "${NAUTILUS_SCRIPTS_DIR}/Compress to Smallest (SMOL)"

echo "  [OK] Installed GNOME Nautilus scripts."

# 3. User desktop actions
USER_APPS_DIR="${HOME}/.local/share/applications"
if [ -d "${USER_APPS_DIR}" ] && [ -f "${USER_APPS_DIR}/smol.desktop" ]; then
    cp -f "${SCRIPT_DIR}/nautilus/smol-compress.desktop" "${USER_APPS_DIR}/smol-actions.desktop"
    update-desktop-database "${USER_APPS_DIR}" 2>/dev/null || true
fi

echo "==> Done! Right-click any image, PDF, or media file in your file manager to compress."
