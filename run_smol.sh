#!/usr/bin/env bash
# Canonical launcher for SMOL from source, ensuring the project virtualenv
# and required dependencies (PyQt5, Pillow, pynput, python-xlib) are active.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

PYTHON_BIN=""
if [[ -x "$REPO_ROOT/venv/bin/python3" ]]; then
    PYTHON_BIN="$REPO_ROOT/venv/bin/python3"
elif [[ -x "$REPO_ROOT/.venv/bin/python3" ]]; then
    PYTHON_BIN="$REPO_ROOT/.venv/bin/python3"
elif command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN="$(command -v python3)"
else
    echo "Error: python3 not found. Create the SMOL virtualenv first:" >&2
    echo "  python3 -m venv \"$REPO_ROOT/venv\"" >&2
    echo "  \"$REPO_ROOT/venv/bin/python3\" -m pip install -r \"$REPO_ROOT/requirements.txt\"" >&2
    exit 1
fi

MISSING_DEPS="$("$PYTHON_BIN" -c '
import importlib.util, sys
required = ["PyQt5", "PIL", "pynput", "Xlib"]
missing = [m for m in required if importlib.util.find_spec(m) is None]
print(" ".join(missing))
')"

if [[ -n "$MISSING_DEPS" ]]; then
    echo "Error: Interpreter '$PYTHON_BIN' is missing required package(s): $MISSING_DEPS" >&2
    echo "Install dependencies into the project venv with:" >&2
    echo "  python3 -m venv \"$REPO_ROOT/venv\"" >&2
    echo "  \"$REPO_ROOT/venv/bin/python3\" -m pip install -r \"$REPO_ROOT/requirements.txt\"" >&2
    exit 1
fi

export PYTHONPATH="$REPO_ROOT/src${PYTHONPATH:+:$PYTHONPATH}"
exec "$PYTHON_BIN" -m smol.main "$@"
