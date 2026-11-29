# Cross-Platform Packaging & Complete Uninstallation Guide

This guide covers building end-user installers for **Windows (7 SP1, 10, 11)** and **Linux**, as well as completely uninstalling SMOL from any system.

---

## 1. End-User Installation (No Terminal Required)

### Windows (Windows 7 SP1, Windows 10, Windows 11)
1. Download and double-click **`SMOL-0.1.0-Setup.exe`** (or extract `SMOL-0.1.0-win64-portable.zip` and run `smol.exe`).
2. Follow the setup wizard — per-user installation works without administrator UAC prompts, and optionally creates a Desktop shortcut and login autostart entry.
3. Launch **SMOL** from the Start Menu or Desktop shortcut.

#### Windows 7 SP1 Compatibility Notes
To ensure SMOL runs reliably on **Windows 7 SP1** as well as Windows 10 and 11:
- **Build Python**: Must be **Python 3.8.10** (Python 3.9+ dropped Windows 7 kernel APIs).
- **Pinned Dependencies** (`build/requirements-win7.txt`):
  - `PyQt5==5.15.9` (Qt 5.15.2 is the final Qt5 series supporting Windows 7)
  - `Pillow==10.4.0` (final Pillow release supporting Python 3.8)
  - `pynput==1.7.6`
  - `pyinstaller==5.13.2` (UPX is disabled in `build/pyinstaller_win.spec` to avoid Windows 7 DLL corruption and false-positive AV flags)
- **Installer Compiler**: **Inno Setup 6.2.2** (`MinVersion=6.1sp1` in `build/windows/smol_setup.iss`). Note that Inno Setup 6.3+ dropped Windows 7 support.
- **Target Windows 7 Prerequisites**: Service Pack 1 with **Universal CRT (KB2999226 / KB2533623)** and **Microsoft Visual C++ 2015–2022 Redistributable**.

### Linux (Linux Mint, Ubuntu, Debian & General Desktop)
- **Debian / Ubuntu / Linux Mint (Recommended, zero terminal)**:
  Double-click **`smol_0.1.0_amd64.deb`** to open it in Software Install / GDebi and click **Install**. SMOL will appear in your Application Menu under **Utilities / Accessories**.
- **Any Linux Distribution (Portable User-Local Bundle)**:
  Extract **`smol-0.1.0-linux-x86_64.tar.gz`** and run `./install.sh` (installs to `~/.local/share/smol/`, `~/.local/bin/smol`, `~/.local/share/applications/smol.desktop`, and hicolor icons without `sudo`).

---

## 2. Building Installers from Source

### Linux
```bash
./build/scripts/build_linux.sh
```
Outputs in `dist/`:
- `dist/smol/` — Standalone PyInstaller bundle
- `dist/smol-0.1.0-linux-x86_64.tar.gz` — User-local installer tarball
- `dist/smol_0.1.0_amd64.deb` — Double-clickable `.deb` package (when `dpkg-deb` is available)

### Windows (PowerShell)
For Windows 7 SP1 + 10 + 11 compatible builds (using Python 3.8.10):
```powershell
.\build\scripts\build_windows.ps1 -Win7Compatible
```
For Windows 10/11 only (Python 3.8+):
```powershell
.\build\scripts\build_windows.ps1
```
Outputs in `dist/`:
- `dist/smol/` — Standalone PyInstaller bundle
- `dist/SMOL-0.1.0-win64-portable.zip` — Portable archive
- `dist/SMOL-0.1.0-Setup.exe` — Windows installer (when Inno Setup 6.2.2 `ISCC.exe` is installed)

> **Optional Engines**: Place `gs` (Linux) or `gswin64c.exe` + DLLs (Windows) in `binaries/<os>/` and `ffmpeg` / `ffprobe` before building if you want PDF and audio/video engines bundled offline.

---

## 3. Clean & Complete Uninstallation

SMOL never leaves behind hidden background services or stray telemetry.

### Option A: In-App Uninstall (Deeply Nested)
1. Open the SMOL dashboard window.
2. Navigate to **Engines & About** in the left sidebar.
3. Scroll to the bottom and expand **Advanced & Maintenance ▸**.
4. Click **Uninstall SMOL…** and confirm.
   - Stops global key hooks, hides the tray icon and donut, releases `smol.lock`, clears temp files, removes `~/.config/smol/` (or `%APPDATA%\SMOL\`), removes autostart entries, removes desktop/Start Menu shortcuts, and launches deferred cleanup for packaged binaries (while safely preserving source checkouts if running from git).

### Option B: Standard OS Uninstallation
- **Windows (Installer)**: Open **Settings → Apps → Installed apps** (Win 10/11) or **Control Panel → Programs and Features** (Win 7) and uninstall **SMOL**. The Inno Setup uninstaller runs `smol.exe --uninstall` to remove `%APPDATA%\SMOL`, `smol.lock`, and the `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\SMOL` startup key, then deletes the application folder and shortcuts.
- **Linux (`.deb` package)**:
  ```bash
  smol --uninstall
  sudo apt purge smol
  ```
- **Linux (Tarball user-local install)**:
  Run `./uninstall.sh` from the extracted archive (or `smol --uninstall`).
- **CLI cleanup flag** (any platform):
  ```bash
  smol --uninstall
  ```
  (Pass `--keep-config` to preserve `config.json`.)
