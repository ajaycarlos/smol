"""Asset and resource path resolution for development and PyInstaller bundles."""

from pathlib import Path
import sys
from typing import List

_BRAND_FONT_FILES = (
    "Cantarell-Regular.otf",
    "Cantarell-Bold.otf",
    "Cantarell-ExtraBold.otf",
)
_LOADED_FONT_FAMILIES: List[str] = []


def get_project_root() -> Path:
    """Return the runtime base directory (PyInstaller _MEIPASS or repo root)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parents[3]


def get_asset_path(*parts: str) -> Path:
    """Resolve a path inside the assets/ directory."""
    return get_project_root().joinpath("assets", *parts)


def load_brand_fonts() -> List[str]:
    """Load bundled Cantarell brand fonts into Qt's QFontDatabase once."""
    if _LOADED_FONT_FAMILIES:
        return list(_LOADED_FONT_FAMILIES)
    try:
        from PyQt5.QtGui import QFontDatabase
        from PyQt5.QtWidgets import QApplication
    except Exception:
        return []

    if QApplication.instance() is None:
        return []

    for filename in _BRAND_FONT_FILES:
        font_path = get_asset_path("fonts", filename)
        if font_path.is_file():
            font_id = QFontDatabase.addApplicationFont(str(font_path))
            if font_id >= 0:
                for fam in QFontDatabase.applicationFontFamilies(font_id):
                    if fam not in _LOADED_FONT_FAMILIES:
                        _LOADED_FONT_FAMILIES.append(fam)
    return list(_LOADED_FONT_FAMILIES)
