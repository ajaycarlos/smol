# SMOL — Hold. Drag. Drop. SMOL.

A lightweight, local-first desktop file-compression utility built with Python 3.8+, PyQt5, Pillow, Ghostscript, and `pynput`.

## Features
- **Signature Donut Workflow**: Hold `Ctrl` (Left/Right, configurable to `Alt`, `Shift`, or `Super`), drag supported files, and drop them into the smooth 60fps floating donut overlay.
- **Local-First & Non-Destructive**: Zero cloud uploads. Outputs write to temporary files first and save safely as `<name>_smol.<ext>` (never overwriting originals).
- **Intelligent Compression Ceiling**:
  - **Images (`JPG`, `JPEG`, `PNG`, `WEBP`)**: Searches quality levels before gently downscaling (`LANCZOS`), skipping files already below the target and keeping originals if re-encoding wouldn't reduce size.
  - **PDFs (`PDF`)**: Multi-step Ghostscript `pdfwrite` presets (`printer` → `ebook` → `screen`), stopping as soon as the target size is met and reporting honestly if the target cannot be reached without hurting legibility.
- **Separate Image & PDF Presets**: Choose `50 KB`, `100 KB`, `200 KB`, `500 KB`, `1 MB`, `Custom` (KB/MB), or `"Smallest reasonable size"`, with `High Readability`, `Balanced`, or `Max Compact` quality profiles.
- **Batch Queue & Results**: Background `QThread` workers keep the UI responsive, isolate per-file errors, show previews and savings metrics, and provide quick **Open Folder** actions.

## Requirements
- Python 3.8+
- `PyQt5 >= 5.15.0`
- `Pillow >= 9.0.0`
- `pynput >= 1.7.0`
- **Ghostscript** for PDF compression:
  - Linux: install `ghostscript` (`sudo apt install ghostscript`) or place a portable `gs` binary in `binaries/linux/`.
  - Windows: install Ghostscript or place `gswin64c.exe` and its DLLs in `binaries/windows/`.

## Running from Source

Use the canonical project virtual environment (`venv/`) so `PyQt5`, `Pillow`, `pynput`, and `python-xlib` resolve consistently instead of mixing system `python3` packages:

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

> **Note**: If `PYTHONPATH=src python3 -m smol.main` is accidentally invoked with system `/usr/bin/python3` when `venv/` exists at the repository root, SMOL automatically detects missing runtime packages (`pynput`, `Xlib`, `PyQt5`, `Pillow`) and re-launches with `venv/bin/python3` (disable with `SMOL_NO_VENV_REEXEC=1`).

Configuration is stored locally at:
- **Linux**: `~/.config/smol/config.json`
- **Windows**: `%APPDATA%\SMOL\config.json`

## Platform Support Status

| Platform | Status | Notes |
| --- | --- | --- |
| **Linux Mint (X11)** | **Tested** | Verified with the current `unittest` suite and local runtime checks. |
| **Linux (Wayland)** | **Limited** | Global key hooks and global window positioning are restricted by Wayland security policies (see below). |
| **Windows 7 / 10 / 11** | **Untested / Experimental** | Not yet live-tested on Windows machines. Users building or running on Windows should verify `PyQt5`, `Pillow`, `pynput`, and bundled/installed Ghostscript (`gswin64c.exe` / `gs`) on their target OS version. |

## Platform Notes
- **Linux X11 vs. Wayland**: Global key-hold detection and cursor tracking work natively on X11. Under Wayland, OS security policies restrict background key hooks and global window positioning; SMOL detects Wayland automatically, explains the constraint in the UI, and lets you drop files directly into the main window, pick files via the file dialog, or press `Ctrl+Shift+S` inside the app to toggle the donut.
- **Windows 7 / 10 / 11 (Experimental)**: Windows support is currently untested on live Windows hardware. Note that Windows UIPI blocks drag-and-drop from elevated ("Run as Administrator") windows into standard-privilege applications—use the in-app **Choose Files…** picker if dragging from an elevated window. Also note that `PyQt5 >= 5.15` / `Pillow` / `pynput` wheel compatibility on older Python/Windows 7 setups should be verified locally on the target machine.

## Running Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

For headless environments without an X11 display:

```bash
QT_QPA_PLATFORM=offscreen PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## Packaging Standalone Executables

- **Linux**:
  ```bash
  ./build/scripts/build_linux.sh
  ```
- **Windows (PowerShell)**:
  ```powershell
  .\build\scripts\build_windows.ps1
  ```
Both scripts output the packaged application into `dist/smol/`.
