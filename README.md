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

- **Signature Floating Donut Workflow**: Hold `Ctrl` (Left/Right, configurable to `Alt`, `Shift`, `Super`, or any custom key) while dragging a file to summon the 60fps translucent donut right at your cursor — complete with an anti-lasso hold-dwell guard (`300 ms` default).
- **Radial Target-Size Petals**: Dragging onto the donut fans out instant targets (`50 KB`, `100 KB`, `200 KB`, `500 KB`, `1 MB`, plus `Smallest` and saved `Custom` KB/MB). Drop into the center hole to cancel cleanly.
- **Instant Unsupported-Format Feedback**: Hovering an unsupported file or folder over the donut immediately greys out the ring and displays `"Unsupported format"` before you drop.
- **Icon-Only Quick Action Wings**: Drag the donut core slightly to reveal clean, icon-only radial action wings (**Settings**, **Hide SMOL**, **Quit SMOL** — active label shown in the donut center), or keep dragging past the wings to reposition and pin the donut.
- **Local-First & Non-Destructive**: Zero cloud uploads, zero telemetry. Outputs always write via temporary files first and save safely as `<name>_<target>.<ext>` (never overwriting originals).
- **Strict Target Ceiling & Quality Profiles**: Searches quality/bitrate levels before gently downscaling, skips files already within target, keeps the original if re-encoding wouldn't reduce size, and reports honestly if a target cannot be reached without hurting legibility.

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

## Download & Install

Pre-built, ready-to-run release assets are published directly on **[GitHub Releases](https://github.com/ajaycarlos/smol-DnD-file-compressor/releases/latest)**:

| Platform | Package | Type | How to Run |
| --- | --- | --- | --- |
| **Linux (Ubuntu / Mint / Debian)** | [`smol_0.1.0_amd64.deb`](https://github.com/ajaycarlos/smol-DnD-file-compressor/releases/latest) | Installer | Double-click to install via Software Center / GDebi |
| **Linux (Any Distro)** | [`SMOL-0.1.0-x86_64.AppImage`](https://github.com/ajaycarlos/smol-DnD-file-compressor/releases/latest) | Portable AppImage | Mark executable (`chmod +x`) and double-click |
| **Linux (User-Local)** | [`smol-0.1.0-linux-x86_64.tar.gz`](https://github.com/ajaycarlos/smol-DnD-file-compressor/releases/latest) | Tarball | Extract and run `./install.sh` (zero `sudo` required) |
| **Windows (7 SP1 / 10 / 11)** | [`SMOL-0.1.0-Setup.exe`](https://github.com/ajaycarlos/smol-DnD-file-compressor/releases/latest) | Inno Setup Installer | Double-click to install (per-user, no admin prompt needed) |
| **Windows (Portable)** | [`SMOL-0.1.0-win64-portable.zip`](https://github.com/ajaycarlos/smol-DnD-file-compressor/releases/latest) | Portable ZIP | Extract and launch `smol.exe` directly |

### 🐧 Linux Installation & Running

- **Debian, Ubuntu, or Linux Mint (`.deb`)**:
  1. Download **`smol_0.1.0_amd64.deb`** from [GitHub Releases](https://github.com/ajaycarlos/smol-DnD-file-compressor/releases/latest).
  2. Double-click the file to open your system's Software Installer or GDebi, then click **Install**.
  3. Launch **SMOL** from your application menu under **Accessories / Utilities**.
  - **Clean Uninstall**: `sudo apt purge smol` or use the in-app uninstaller.
- **Standalone AppImage (`.AppImage` — All Linux Distributions)**:
  1. Download **`SMOL-0.1.0-x86_64.AppImage`**.
  2. Right-click the file → **Properties** → **Permissions** → check **Allow executing file as program** (or run `chmod +x SMOL-0.1.0-x86_64.AppImage` in terminal).
  3. Double-click the AppImage to launch SMOL immediately without altering system packages.
  - **Clean Uninstall**: Simply delete the `.AppImage` file.
- **User-Local Tarball (`.tar.gz` — Zero-Root Desktop Install)**:
  1. Download and extract **`smol-0.1.0-linux-x86_64.tar.gz`**.
  2. Open the extracted folder and run `./install.sh`. This places files in `~/.local/share/smol/` and registers desktop menu icons.
  - **Clean Uninstall**: Run `./uninstall.sh` inside the extracted directory.

### 🪟 Windows Installation & Running

- **Guided Windows Setup (`.exe`)**:
  1. Download **`SMOL-0.1.0-Setup.exe`** from [GitHub Releases](https://github.com/ajaycarlos/smol-DnD-file-compressor/releases/latest).
  2. Double-click the installer and follow the setup wizard. Installs cleanly to your user profile without administrator UAC prompts.
  3. Launch **SMOL** from the Start Menu or Desktop shortcut.
  - **Clean Uninstall**: Open **Settings → Apps → Installed apps** (Win 10/11) or **Control Panel → Programs and Features** (Win 7) and select **Uninstall**, or use the in-app uninstaller.
- **Portable Windows Archive (`.zip`)**:
  1. Download and extract **`SMOL-0.1.0-win64-portable.zip`**.
  2. Double-click **`smol.exe`** inside the folder to run SMOL right away.
  - **Clean Uninstall**: Delete the extracted folder.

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
    - Windows: install Ghostscript or place `gswin64c.exe` + DLLs in `binaries/windows/`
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

Or activate `venv` directly:

```bash
source venv/bin/activate
PYTHONPATH=src python3 -m smol.main
```

Or install SMOL in editable mode inside `venv` and invoke `smol`:

```bash
source venv/bin/activate
pip install -e .
smol
```

> **Note**: If `PYTHONPATH=src python3 -m smol.main` is invoked with system `/usr/bin/python3` when `venv/` exists at the repo root, SMOL automatically detects missing runtime packages and re-launches with `venv/bin/python3` (disable with `SMOL_NO_VENV_REEXEC=1`).

---

## Everyday Workflows

1. **Quick Floating Drop (Global)**: Hold `Ctrl` + drag any supported file on your desktop → hover onto a radial petal (`50 KB` – `1 MB`, `Smallest`, or `Custom`) → release to compress.
2. **Pinned Mode (`Summon SMOL` / `Ctrl+Shift+S`)**: Click **Summon SMOL** in the dashboard or system tray to keep the donut pinned on screen for repeated drag-and-drop batches.
3. **Quick Actions & Repositioning**: Drag the donut core slightly to fan out the icon-only **Settings**, **Hide SMOL**, and **Quit SMOL** wings, or drag further past them (or double-click + drag) to move the donut anywhere on screen.
4. **Dashboard Navigation**:
   - **Overview**: Quick 3-step summary, active defaults, and supported formats at a glance.
   - **Presets & Formats**: Configure per-category target ceilings, quality profiles, EXIF preservation, output suffix (`_smol`), and output folder.
   - **Activity & Results**: Track live batch progress and open compressed files/folders with savings metrics.
   - **Donut & Shortcuts**: Customize trigger key, hold-dwell delay, theme (`Auto` / `Dark` / `Light`), donut scale (`70%` – `150%`), and placement.
   - **Engines & About**: Live status of Pillow, Ghostscript, built-in ZIP/XML engine, and FFmpeg.

Configuration is stored locally at:
- **Linux**: `~/.config/smol/config.json`
- **Windows**: `%APPDATA%\SMOL\config.json`

---

## Brand Identity & Assets

SMOL's visual identity (`assets/`) uses the signature **Indigo (`#6366F1`) → Sky Cyan (`#38BDF8`)** donut palette on **Obsidian (`#13141A`)** with bundled **Cantarell** typography (`SIL OFL 1.1`):

- `assets/icons/` — App icons (`smol_app_icon*.png`, `smol.ico`, `smol_mark.svg`), tray icon (`smol_tray.png`), donut mark (`smol_donut_ring.png`)
- `assets/brand/` — Hero banner (`smol_hero_banner.png`), dark/light wordmarks (`smol_wordmark_{dark,light}.{png,svg}`), `brand_guidelines.md`
- `assets/social/` — GitHub social preview (`1280x640`), X avatar & header (`400x400`, `1500x500`), Instagram avatar, post & story (`320x320`, `1080x1080`, `1080x1920`)
- `assets/fonts/` — Bundled `Cantarell` font weights (`Regular`, `Bold`, `ExtraBold`)

All brand assets can be regenerated reproducibly via:

```bash
QT_QPA_PLATFORM=offscreen ./venv/bin/python build/scripts/generate_assets.py
```

---

## Platform Support Status

| Platform | Status | Notes |
| --- | --- | --- |
| **Linux Mint (X11)** | **Tested** | Verified with the `unittest` suite and local runtime checks (global trigger + drag, radial donut, Pillow, Ghostscript, FFmpeg). |
| **Linux (Wayland)** | **Limited** | Global key hooks and global window positioning are restricted by Wayland compositor security. SMOL detects Wayland automatically and supports manual **Summon SMOL** (`Ctrl+Shift+S`). |
| **Windows 7 / 10 / 11** | **Untested / Experimental** | Windows hooks and build scripts are included, pending live hardware verification. Note that Windows UIPI blocks drag-and-drop from elevated windows into standard-privilege apps. |

---

## Running Tests

```bash
PYTHONPATH=src ./venv/bin/python -m unittest discover -s tests -v
```

For headless environments without an X11 display:

```bash
QT_QPA_PLATFORM=offscreen PYTHONPATH=src ./venv/bin/python -m unittest discover -s tests -v
```

---

## Packaging, Installers & Uninstallation

See [docs/PACKAGING_AND_UNINSTALL.md](docs/PACKAGING_AND_UNINSTALL.md) for full end-user installer routes, **Windows 7 SP1** compatibility prerequisites (Python 3.8.10, `build/requirements-win7.txt`, Inno Setup 6.2.2), and complete uninstallation instructions.

**Download pre-built installers:** [GitHub Releases](https://github.com/ajaycarlos/smol-DnD-file-compressor/releases/latest)

- **Linux (`.deb` + portable `.tar.gz` + `.AppImage`)**:
  ```bash
  ./build/scripts/build_linux.sh      # .deb + .tar.gz
  ./build/scripts/build_appimage.sh   # .AppImage
  ```
- **Windows 7 / 10 / 11 (`.exe` Inno Setup installer + portable `.zip`)**:
  ```powershell
  .\build\scripts\build_windows.ps1 -Win7Compatible
  ```
- **Automated Releases**: Push a `v*` tag to trigger the GitHub Actions release workflow, which builds and publishes all installers to [GitHub Releases](https://github.com/ajaycarlos/smol-DnD-file-compressor/releases):
  ```bash
  git tag v0.1.0
  git push origin v0.1.0
  ```
- **Uninstall**: Use **Engines & About → Advanced & Maintenance ▸ → Uninstall SMOL…** inside the app, Windows **Programs and Features / Installed apps**, `sudo apt purge smol`, or `smol --uninstall`.
