<#
.SYNOPSIS
    Build script for packaging SMOL on Windows (x86_64).
.DESCRIPTION
    Installs dependencies and runs PyInstaller with build/pyinstaller_win.spec.
    NOTE: Windows 7, 10, and 11 builds are currently untested/experimental.
    Verify PyQt5, Pillow, pynput, and Ghostscript (gswin64c.exe / gs) on your target Windows version.
#>

$ErrorActionPreference = "Stop"

Write-Host "Building SMOL for Windows..."
pip install -r requirements.txt
pyinstaller build/pyinstaller_win.spec --noconfirm --clean
Write-Host "Build completed successfully. Artifacts available in dist/smol."
