# Windows Binaries Directory

> **Status: Experimental / Untested** — Windows 7, 10, and 11 builds have not yet been live-tested on Windows machines.

Place bundled portable binaries for Windows here if not installed system-wide:

- **64-bit (`x64`)**: place in `binaries/windows/x64/` (or `binaries/windows/`):
  - `gswin64c.exe` and associated Ghostscript DLLs
  - `ffmpeg.exe` and `ffprobe.exe` (64-bit builds)
- **32-bit (`x86`)** for Windows 7 (32-bit) & Windows 10 (32-bit): place in `binaries/windows/x86/` (or `binaries/windows/`):
  - `gswin32c.exe` and associated 32-bit Ghostscript DLLs (Ghostscript 32-bit Windows build)
  - `ffmpeg.exe` and `ffprobe.exe` (32-bit Windows builds compatible with Windows 7+)

When testing on Windows, verify that `PyQt5`, `Pillow`, `pynput`, Ghostscript (`gswin64c.exe` / `gswin32c.exe`), and FFmpeg work as expected on your target OS version and architecture.
