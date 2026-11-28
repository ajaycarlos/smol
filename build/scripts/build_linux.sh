#!/usr/bin/env bash
# Build script for packaging SMOL on Linux (x86_64)

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"

VENV_DIR="$REPO_ROOT/venv"
if [[ ! -x "$VENV_DIR/bin/python3" ]]; then
    echo "Creating canonical virtual environment at $VENV_DIR..."
    python3 -m venv "$VENV_DIR"
fi

PYTHON_BIN="$VENV_DIR/bin/python3"
echo "Building SMOL for Linux using $PYTHON_BIN..."
"$PYTHON_BIN" -m pip install -r "$REPO_ROOT/requirements.txt"

"$PYTHON_BIN" -c '
import importlib.util, sys
required = ["PyQt5", "PIL", "pynput", "Xlib", "PyInstaller"]
missing = [m for m in required if importlib.util.find_spec(m) is None]
if missing:
    raise SystemExit(f"Missing build/runtime dependencies in {sys.executable}: {missing}")
'

"$PYTHON_BIN" -m PyInstaller "$REPO_ROOT/build/pyinstaller_linux.spec" --noconfirm --clean
echo "Build completed successfully. Artifacts available in dist/smol."
