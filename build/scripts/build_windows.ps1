<#
.SYNOPSIS
    Build script for packaging SMOL on Windows (7 SP1, 10, 11).
.DESCRIPTION
    1. Installs dependencies (uses build/requirements-win7.txt on Python 3.8 or when -Win7Compatible is set).
    2. Runs PyInstaller with build/pyinstaller_win.spec (UPX disabled for Windows 7 DLL safety).
    3. Creates a portable ZIP archive in dist/.
    4. Compiles the Windows installer (SMOL-2.5.0-Setup.exe) via Inno Setup (ISCC.exe) if available.
.PARAMETER Win7Compatible
    Enforce Windows 7 SP1 compatibility checks (Python 3.8.x + build/requirements-win7.txt).
.PARAMETER SkipInstaller
    Skip Inno Setup compilation even if ISCC.exe is installed.
#>

param(
    [switch]$Win7Compatible,
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..\..")
Set-Location $RepoRoot

$PyVer = (& python -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')").Trim()
Write-Host "Detected Python $PyVer"

if ($Win7Compatible -and $PyVer -ne "3.8") {
    throw "Windows 7 SP1 builds require Python 3.8.x (detected $PyVer). Python 3.9+ dropped Windows 7 support."
}

$ReqFile = if ($Win7Compatible -or $PyVer -eq "3.8") {
    Join-Path $RepoRoot "build\requirements-win7.txt"
} else {
    Join-Path $RepoRoot "requirements.txt"
}

Write-Host "Installing build dependencies from $ReqFile..."
python -m pip install --upgrade pip
python -m pip install -r $ReqFile

Write-Host "Running PyInstaller..."
python -m PyInstaller (Join-Path $RepoRoot "build\pyinstaller_win.spec") --noconfirm --clean

$AppVersion = python -c "import re; print(re.search(r'__version__\s*=\s*[\"\'\']([^\"\'\']+)[\"\'\']', open('src/smol/__init__.py').read()).group(1))"
$DistAppDir = Join-Path $RepoRoot "dist\smol"
$PortableZip = Join-Path $RepoRoot "dist\SMOL-$AppVersion-win64-portable.zip"
if (Test-Path $PortableZip) {
    Remove-Item $PortableZip -Force
}
Compress-Archive -Path "$DistAppDir\*" -DestinationPath $PortableZip
Write-Host "Created portable archive: $PortableZip"

if (-not $SkipInstaller) {
    $IsccCandidates = @(
        "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        "C:\Program Files\Inno Setup 6\ISCC.exe",
        (Get-Command "ISCC.exe" -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue)
    ) | Where-Object { $_ -and (Test-Path $_) }

    if ($IsccCandidates.Count -gt 0) {
        $Iscc = $IsccCandidates[0]
        Write-Host "Compiling Windows installer with $Iscc..."
        & $Iscc (Join-Path $RepoRoot "build\windows\smol_setup.iss")
        Write-Host "Windows installer created in dist\SMOL-$AppVersion-Setup.exe"
    } else {
        Write-Warning "Inno Setup (ISCC.exe) not found. Install Inno Setup 6.2.2 (Win7-compatible) to build SMOL-$AppVersion-Setup.exe."
    }
}

Write-Host "Windows build completed successfully."
