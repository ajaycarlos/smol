"""Asset and resource path resolution for development and PyInstaller bundles."""

from pathlib import Path
import sys


def get_project_root() -> Path:
    """Return the runtime base directory (PyInstaller _MEIPASS or repo root)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parents[3]


def get_asset_path(*parts: str) -> Path:
    """Resolve a path inside the assets/ directory."""
    return get_project_root().joinpath("assets", *parts)
