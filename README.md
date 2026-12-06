<p align="center">
  <img src="assets/brand/smol_hero_banner.png" alt="SMOL — Hold. Drag. Drop. SMOL." width="100%" />
</p>

<h1 align="center">SMOL</h1>

<p align="center">
  <strong>Hold. Drag. Drop. SMOL.</strong><br/>
  A lightweight, 100% offline desktop file compressor built with Python 3.8+, PyQt5, Pillow, Ghostscript, FFmpeg, and <code>pynput</code>.
</p>

<p align="center">
  <img src="assets/brand/smol_wordmark_dark.svg" alt="SMOL Brand Wordmark" height="44" />
</p>

---

## Why SMOL?

- **Signature Floating Donut Workflow**: Hold `Ctrl` (configurable to `Alt`, `Shift`, `Super`, or custom keys) while dragging any file to summon the translucent donut right at your cursor — complete with an anti-lasso hold-dwell guard (`300 ms` default).
- **Dynamic Current-Size Ring & Reduction Indicators**: Hovering any file over the donut draws an inner dashed ring showing the file's current size relative to the petals, with live `-XX%` reduction badges on primary target petals.
- **Contextual Petal Presets**: Petals adapt automatically to the dragged file category — image/PDF presets (`50 KB`, `100 KB`, `200 KB`, `500 KB`, `1 MB`) vs audio/video media presets (`5 MB`, `10 MB`, `16 MB`, `25 MB`, `50 MB`).
- **Crisp Audio Micro-Ticks & Spring Easing**: Tactile audio feedback on petal snap (toggleable in Preferences) paired with smooth spring-physics easing.
- **Radial Quick-Action Modifier Wings**: Hold `Shift` while dropping to automatically copy the compressed file to clipboard; hold `Alt` to safely replace the original file.
- **Target-Platform Quick Limits**: One-click platform ceilings for Discord (25 MB), Email attachments (25 MB), WhatsApp (16 MB), Job Portals (500 KB), Government Portals (200 KB), and Web thumbnails (100 KB).
- **Safe Replace with OS Trash & Undo (`Ctrl+Z`)**: Replace original files safely without data loss — originals are moved to the system Trash (`~/.local/share/Trash` on Linux FreeDesktop specification, Recycle Bin on Windows) and can be restored instantly with `Ctrl+Z` or the Results view.
- **Clipboard Image Compression (`Ctrl+Shift+V`)**: Instant compression of clipboard screenshots or images directly from the top bar, tray icon, or global shortcut.
- **Automated Dropzone Folder Watcher**: Configure any folder as a watched dropzone; files dropped into the folder are compressed automatically with write-completion debounce.
- **Split-Screen Before & After Comparison**: Side-by-side visual comparison for compressed images showing dimensions, sizes, and savings.
- **Interactive First-Run Playground**: Sandboxed interactive dropzone in the onboarding tour allowing users to try dragging onto petals before compressing live files.
- **System Tray "Recent Smols" Drawer**: Quick access to recent files with Open, Reveal in File Manager, and Copy File Path actions.
- **Engine Health & 1-Click Quick Fix**: Live status pills for Ghostscript and FFmpeg with one-click terminal command copy to install missing dependencies.
- **Headless CLI Mode**: Scriptable command-line compression (`smol --target 200KB file.png`, `smol --smallest file.png`, `--replace`, `--clipboard`, `--json`) without launching the GUI.
- **OS Context Menu Integration**: Native right-click context menu actions for Windows Explorer, KDE Dolphin, and GNOME Nautilus.
- **100% Offline & Non-Destructive**: Zero cloud uploads, zero telemetry. Outputs always write via temporary files first and save safely as `<name>_<target>.<ext>`.

---

## Supported File Formats

| Category | Formats | Local Engine | How SMOL Compresses |
| --- | --- | --- | --- |
| **Images** | `JPG`, `JPEG`, `PNG`, `WEBP`, `AVIF`, `GIF` (static & animated), `TIFF` | **Pillow** (Built-in) | Quality search, palette quantization (`PNG`/`GIF`), lossless `tiff_deflate`/JPEG-TIFF, and `LANCZOS` scaling when needed |
| **PDFs** | `PDF` | **Ghostscript** (`gs`) | Multi-step `pdfwrite` downsampling (`printer` → `ebook` → `screen` → `compact` tiers) |
| **Documents & E-Books** | `DOCX`, `PPTX`, `XLSX`, `ODT`, `ODS`, `ODP`, `EPUB`, `SVG` | **Built-in ZIP & XML** | Optimizes embedded raster images in-place inside Office/ODF/EPUB containers + Deflate-9 repack; losslessly minifies SVG XML |
| **Archives** | `ZIP` | **Built-in `zipfile`** | Lossless Deflate level-9 repacking preserving archive structure and timestamps |
| **Audio & Video** | `MP4`, `MOV`, `MKV`, `WEBM`, `MP3`, `M4A`, `OGG`, `OPUS` | **FFmpeg** (`ffmpeg`) | Duration-aware target bitrate calculation, H.264/VP9 CRF profiles, and AAC/MP3/Vorbis/Opus audio optimization |

---

## Headless CLI Usage

SMOL features a headless command-line mode that executes without starting the desktop interface:

```bash
# Compress file to a target size ceiling
smol --target 200KB report.pdf
smol -t 1.5MB photo.png

# Max compact mode (smallest possible size)
smol --smallest video.mp4

# Safely replace original (moves original to trash with undo support)
smol --smallest --replace image.png

# Grab and compress image currently on the clipboard
smol --clipboard --target 100KB

# Output to custom directory
smol --target 500KB -o ~/Documents/Compressed/ photos/*.jpg

# Machine-readable JSON output for scripting & automation pipelines
smol --target 200KB --json photo.png
```

---

## Download & Install

Pre-built release assets are published directly on **[GitHub Releases](https://github.com/ajaycarlos/smol/releases/latest)**:

| Platform | Package | Type | How to Run |
| --- | --- | --- | --- |
| **Linux (Ubuntu / Mint / Debian)** | `smol_*_amd64.deb` | Installer | Double-click to install via Software Center / GDebi |
| **Linux (Any Distro)** | `SMOL-*-x86_64.AppImage` | Portable AppImage | Mark executable (`chmod +x`) and double-click |
| **Linux (User-Local)** | `smol-*-linux-x86_64.tar.gz` | Tarball | Extract and run `./install.sh` (zero `sudo` required) |
| **Windows (10 / 11 `x64`)** | `SMOL-*-Setup.exe` | Inno Setup Installer (64-bit) | Double-click to install (per-user, no admin prompt needed) |
| **Windows (10 / 11 `x64` Portable)** | `SMOL-*-win64-portable.zip` | Portable ZIP (64-bit) | Extract and launch `smol.exe` directly |
| **Windows (7 SP1 / 10 `x86` 32-bit)** | `SMOL-*-x86-Setup.exe` | Inno Setup Installer (32-bit) | Double-click to install (per-user, Win7 SP1 + Win10 32-bit) |
| **Windows (7 SP1 / 10 `x86` Portable)** | `SMOL-*-x86-portable.zip` | Portable ZIP (32-bit) | Extract and launch `smol.exe` directly |

### Compatibility & Testing Status
- **Verified working:**
  - **Windows 11** — tested and working properly.
  - **Linux** — tested mainly on Linux Mint and expected to work across other Linux distributions.
  - **Windows 10 (64-bit)** — tested and working properly.
  - **Windows 7 (64-bit)** — tested and working properly.
- **Not yet tested:**
  - **Windows 10 (32-bit)** — not tested yet.
- **Legacy / experimental caveat:**
  - **Windows 7 (32-bit)** — may fail to launch or run reliably on unpatched/offline systems due to missing Windows 7 SP1 Universal C Runtime (`KB2999226` / `api-ms-win-crt-runtime-l1-1-0.dll`) and VC++ runtime prerequisites or legacy OS limitations.

### Debian / Ubuntu / Linux Mint (APT Repository)
```bash
curl -fsSL https://ajaycarlos.github.io/smol/smol-archive-keyring.gpg | sudo tee /usr/share/keyrings/smol-archive-keyring.gpg >/dev/null
echo "deb [arch=amd64 signed-by=/usr/share/keyrings/smol-archive-keyring.gpg] https://ajaycarlos.github.io/smol stable main" | sudo tee /etc/apt/sources.list.d/smol.list >/dev/null
sudo apt update
sudo apt install smol
```

### Package Managers
- **Winget (Windows)**: Manifest template located at `packaging/winget/smol.yaml`
- **Scoop (Windows)**: Manifest template located at `packaging/scoop/smol.json`
- **Flatpak (Linux)**: Manifest located at `packaging/flatpak/io.github.ajaycarlos.smol.yaml`
- **AUR (Arch Linux)**: PKGBUILD template located at `packaging/aur/PKGBUILD`

### OS Context Menu Integration
- **Linux (KDE Dolphin & GNOME Nautilus)**:
  ```bash
  ./build/linux/context-menus/install_context_menus.sh
  ```
- **Windows Explorer**:
  Double-click `build/windows/smol_context_menu.reg` to register right-click options for all files (revert anytime via `smol_context_menu_remove.reg`).

---

## Requirements (Running from Source)

- **Python**: `3.8+`
- **Python packages** (`requirements.txt`):
  - `PyQt5 >= 5.15.0`
  - `Pillow >= 9.0.0` (Pillow 11+ recommended for native `AVIF`)
  - `pynput >= 1.7.0`
- **Optional external engines** (auto-detected from `binaries/` first, then system `PATH`):
  - **Ghostscript** for `.pdf` compression:
    - Linux: `sudo apt install ghostscript` (or place `gs` in `binaries/linux/`)
    - Windows: install Ghostscript or place `gswin64c.exe` (`x64`) / `gswin32c.exe` (`x86`) + DLLs in `binaries/windows/` (or `binaries/windows/x64/` / `binaries/windows/x86/`)
  - **FFmpeg** for audio/video compression:
    - Linux: `sudo apt install ffmpeg` (or place `ffmpeg` / `ffprobe` in `binaries/linux/`)
    - Windows: install FFmpeg or place `ffmpeg.exe` / `ffprobe.exe` in `binaries/windows/`

---

## Running from Source

Use the project's canonical virtual environment (`venv/`) so `PyQt5`, `Pillow`, `pynput`, and `python-xlib` resolve consistently:

```bash
python3 -m venv venv
./venv/bin/python3 -m pip install -r requirements.txt
./run_smol.sh
```

Or run headless CLI operations directly:
```bash
./venv/bin/python -m smol.main --version
./venv/bin/python -m smol.main --target 200KB sample.png
```

---

## Everyday Workflows

1. **Quick Floating Drop (Global)**: Hold `Ctrl` + drag any supported file on your desktop → hover onto a radial petal (`50 KB` – `1 MB` for images/PDFs, `5 MB` – `50 MB` for video/audio) → release to compress.
2. **Dynamic Reduction Preview**: Watch the current-size dashed ring and `-XX%` reduction percentage badge live on the petals before dropping.
3. **Quick-Action Modifiers**: Hold `Shift` during drop to copy result to clipboard, or hold `Alt` to replace original with trash undo.
4. **Target Platform Limits**: Choose preset limits like Discord (25 MB), WhatsApp (16 MB), or Job Portal (500 KB) in **Presets**.
5. **Dropzone Folder**: Set any folder as a watched dropzone in **General**; drop files in your file manager to compress automatically in background.
6. **Split-Screen Compare**: Click `Compare` in Recent compressions to inspect side-by-side original vs compressed images.
7. **Clipboard Compression**: Press `Ctrl+Shift+V` or click `Clipboard` to compress clipboard screenshots immediately.
8. **Undo Replacement**: Press `Ctrl+Z` or click `Undo Replace` to restore original files moved to Trash.

---

## Running Tests

```bash
PYTHONPATH=src ./venv/bin/python -m unittest discover -s tests -v
```

For headless environments without an X11 display:

```bash
QT_QPA_PLATFORM=offscreen PYTHONPATH=src ./venv/bin/python -m unittest discover -s tests -v
```

Python 3.8 AST Compatibility Check:
```bash
./venv/bin/python -c "
import ast
from pathlib import Path
for root in ('src', 'tests', 'build'):
    for path in sorted(Path(root).rglob('*.py')):
        ast.parse(path.read_text(encoding='utf-8'), filename=str(path), feature_version=(3, 8))
print('AST 3.8 OK')
"
```

---

## Packaging, Installers & Uninstallation

See [docs/PACKAGING_AND_UNINSTALL.md](docs/PACKAGING_AND_UNINSTALL.md) for full end-user installer routes, **Windows 7 SP1** compatibility prerequisites (Python 3.8.10, `build/requirements-win7.txt`, Inno Setup 6.2.2), package manager manifests, and uninstallation instructions.
