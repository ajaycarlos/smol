<#
.SYNOPSIS
    Build script for packaging SMOL on Windows (7 SP1, 10, 11) for x64 or x86 (32-bit).
.DESCRIPTION
    1. Verifies Python architecture matches -Arch (or auto-detects 32-bit vs 64-bit Python).
    2. Installs dependencies (uses build/requirements-win7.txt on Python 3.8 or when -Win7Compatible is set).
    3. Runs PyInstaller with build/pyinstaller_win.spec (UPX disabled for Windows 7 DLL safety).
    4. Creates an architecture-specific portable ZIP archive in dist/:
         - x64: dist/SMOL-<version>-win64-portable.zip
         - x86: dist/SMOL-<version>-x86-portable.zip
    5. Compiles the Windows installer via Inno Setup (ISCC.exe) if available:
         - x64: dist/SMOL-<version>-Setup.exe
         - x86: dist/SMOL-<version>-x86-Setup.exe
.PARAMETER Arch
    Target architecture: 'auto' (detect from Python), 'x64', or 'x86'.
.PARAMETER Win7Compatible
    Enforce Windows 7 SP1 compatibility checks (Python 3.8.x + build/requirements-win7.txt).
.PARAMETER SkipInstaller
    Skip Inno Setup compilation even if ISCC.exe is installed.
.PARAMETER SkipInstallDeps
    Skip pip install step (use already-installed environment packages).
#>

param(
    [ValidateSet("auto", "x64", "x86")]
    [string]$Arch = "auto",
    [switch]$Win7Compatible,
    [switch]$SkipInstaller,
    [switch]$SkipInstallDeps
)

$ErrorActionPreference = "Stop"
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..\..")
Set-Location $RepoRoot

$PyInfo = (& python -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}'); print('x64' if sys.maxsize > 2**32 else 'x86')").Trim() -split "`r?`n"
$PyVer = $PyInfo[0].Trim()
$DetectedArch = $PyInfo[1].Trim()
if ($Arch -eq "auto") {
    $Arch = $DetectedArch
}
Write-Host "Detected Python $PyVer ($DetectedArch), target architecture: $Arch"

if ($Arch -ne $DetectedArch) {
    throw "Architecture mismatch: requested -Arch $Arch, but active python is $DetectedArch ($PyVer). Run with matching $Arch Python."
}

if ($Win7Compatible -and $PyVer -ne "3.8") {
    throw "Windows 7 SP1 builds require Python 3.8.x (detected $PyVer). Python 3.9+ dropped Windows 7 support."
}
if ($Arch -eq "x86" -and $PyVer -ne "3.8" -and -not $Win7Compatible) {
    Write-Warning "Building x86 with Python $PyVer. The resulting binary will target Windows 10 (32-bit) only; use 32-bit Python 3.8.10 with -Win7Compatible for Windows 7 SP1 + Windows 10 support."
}

$ReqFile = if ($Win7Compatible -or $PyVer -eq "3.8") {
    Join-Path $RepoRoot "build\requirements-win7.txt"
} else {
    Join-Path $RepoRoot "requirements.txt"
}

if (-not $SkipInstallDeps) {
    Write-Host "Installing build dependencies from $ReqFile..."
    python -m pip install --upgrade pip
    python -m pip install -r $ReqFile
}

Write-Host "Running PyInstaller ($Arch)..."
python -m PyInstaller (Join-Path $RepoRoot "build\pyinstaller_win.spec") --noconfirm --clean

$InitContent = Get-Content -Path (Join-Path $RepoRoot "src\smol\__init__.py") -Raw -Encoding UTF8
$VersionMatch = [regex]::Match($InitContent, '__version__\s*=\s*["'']([^"'']+)["'']')
if (-not $VersionMatch.Success) {
    throw "Could not determine __version__ from src\smol\__init__.py"
}
$AppVersion = $VersionMatch.Groups[1].Value.Trim()
$DistAppDir = Join-Path $RepoRoot "dist\smol"
$ZipName = if ($Arch -eq "x86") { "SMOL-$AppVersion-x86-portable.zip" } else { "SMOL-$AppVersion-win64-portable.zip" }
$PortableZip = Join-Path $RepoRoot "dist\$ZipName"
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
        if ($Win7Compatible) {
            $IsccVer = (Get-Item $Iscc).VersionInfo.ProductVersion
            if ($IsccVer -match '^6\.([3-9]|\d{2,})') {
                Write-Warning "Detected Inno Setup $IsccVer. Windows 7 SP1 installers require Inno Setup 6.2.2 (6.3+ dropped Windows 7 support)."
            }
        }
        $SetupName = if ($Arch -eq "x86") { "SMOL-$AppVersion-x86-Setup.exe" } else { "SMOL-$AppVersion-Setup.exe" }
        Write-Host "Compiling Windows installer ($Arch) with $Iscc..."
        & $Iscc "/DMyAppVersion=$AppVersion" "/DMyAppArch=$Arch" (Join-Path $RepoRoot "build\windows\smol_setup.iss")
        Write-Host "Windows installer created in dist\$SetupName"
    } else {
        Write-Warning "Inno Setup (ISCC.exe) not found. Install Inno Setup 6.2.2 (Win7-compatible) to build the Setup executable."
    }
}

Write-Host "Windows $Arch build completed successfully."
