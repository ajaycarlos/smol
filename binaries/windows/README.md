# Windows Binaries Directory

> **Status: Experimental / Untested** — Windows 7, 10, and 11 builds have not yet been live-tested on Windows machines.

Place bundled portable binaries for Windows (x86_64) here if not installed system-wide:
- `gswin64c.exe` and associated DLLs (Ghostscript for Windows PDF compression)
- Auxiliary compression tooling (e.g. pngquant, mozjpeg if bundled)

When testing on Windows, verify that `PyQt5`, `Pillow`, `pynput`, and Ghostscript (`gswin64c.exe` / `gs`) work as expected on your target OS version.
