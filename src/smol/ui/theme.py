"""Adaptive dark/light theme management and palette synchronization for SMOL."""

from dataclasses import dataclass, replace
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from typing import List, Optional, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QGuiApplication, QPalette
from PyQt5.QtWidgets import QApplication, QWidget

try:
    from PyQt5 import sip as _qt_sip  # type: ignore
except Exception:
    try:
        import sip as _qt_sip  # type: ignore
    except Exception:
        _qt_sip = None


def _is_qt_deleted(obj: object) -> bool:
    if obj is None:
        return True
    if _qt_sip is not None:
        try:
            return bool(_qt_sip.isdeleted(obj))
        except Exception:
            return False
    return False


ACCENT_PRESETS: List[Tuple[str, str, str, str]] = [
    ("indigo", "Indigo", "#5558ee", "#4f46e5"),
    ("blue", "Blue", "#3b82f6", "#2563eb"),
    ("sky", "Sky", "#38bdf8", "#0284c7"),
    ("emerald", "Emerald", "#10b981", "#047857"),
    ("violet", "Violet", "#7c3aed", "#6d28d9"),
    ("rose", "Rose", "#e11d48", "#be123c"),
    ("amber", "Amber", "#f59e0b", "#b45309"),
]


@dataclass(frozen=True)
class ThemePalette:
    """Complete color tokens used by QSS, QPalette, and custom QPainter widgets."""

    mode: str  # "dark" or "light"
    window_bg: str
    sidebar_bg: str
    card_bg: str
    card_alt_bg: str
    hover_bg: str
    input_bg: str
    border: str
    border_strong: str
    text_primary: str
    text_secondary: str
    text_muted: str
    text_on_accent: str
    accent: str
    accent_hover: str
    accent_soft: str
    accent_border: str
    success: str
    success_bg: str
    success_border: str
    info: str
    info_bg: str
    info_border: str
    warning: str
    warning_bg: str
    warning_border: str
    error: str
    error_bg: str
    error_border: str
    preview_bg: str
    preview_grid: str
    preview_border: str
    scrollbar_handle: str


DARK_PALETTE = ThemePalette(
    mode="dark",
    window_bg="#1a1b22",
    sidebar_bg="#14151b",
    card_bg="#22232d",
    card_alt_bg="#191a22",
    hover_bg="#2b2d3a",
    input_bg="#15161d",
    border="#2d2f3d",
    border_strong="#3f4358",
    text_primary="#f4f4f8",
    text_secondary="#d0d3e2",
    text_muted="#9ca3b8",
    text_on_accent="#ffffff",
    accent="#5558ee",
    accent_hover="#4649d8",
    accent_soft="#262845",
    accent_border="#6366f1",
    success="#34d399",
    success_bg="#152b26",
    success_border="#1f5143",
    info="#38bdf8",
    info_bg="#152836",
    info_border="#1e4966",
    warning="#fbbf24",
    warning_bg="#2d2415",
    warning_border="#59431c",
    error="#fb7185",
    error_bg="#331822",
    error_border="#6b2338",
    preview_bg="#141620",
    preview_grid="#2e3347",
    preview_border="#34394d",
    scrollbar_handle="#3d4154",
)

LIGHT_PALETTE = ThemePalette(
    mode="light",
    window_bg="#f7f8fb",
    sidebar_bg="#f0f1f6",
    card_bg="#ffffff",
    card_alt_bg="#f2f4f8",
    hover_bg="#e8ebf3",
    input_bg="#f8f9fc",
    border="#e2e5ef",
    border_strong="#c7cddc",
    text_primary="#14161f",
    text_secondary="#33384a",
    text_muted="#5d6478",
    text_on_accent="#ffffff",
    accent="#4f46e5",
    accent_hover="#4338ca",
    accent_soft="#eaecff",
    accent_border="#6366f1",
    success="#047857",
    success_bg="#ecfdf5",
    success_border="#a7f3d0",
    info="#0369a1",
    info_bg="#f0f9ff",
    info_border="#bae6fd",
    warning="#b45309",
    warning_bg="#fffbeb",
    warning_border="#fde68a",
    error="#be123c",
    error_bg="#fff1f2",
    error_border="#fecdd3",
    preview_bg="#181c28",
    preview_grid="#353b50",
    preview_border="#cbd2e1",
    scrollbar_handle="#c3c9d9",
)


def _blend_hex(fg_hex: str, bg_hex: str, alpha: float) -> str:
    """Blend fg_hex over bg_hex by alpha (0..1) and return opaque #rrggbb."""
    fg = QColor(fg_hex)
    bg = QColor(bg_hex)
    if not fg.isValid() or not bg.isValid():
        return fg_hex
    a = max(0.0, min(1.0, float(alpha)))
    r = int(round(fg.red() * a + bg.red() * (1.0 - a)))
    g = int(round(fg.green() * a + bg.green() * (1.0 - a)))
    b = int(round(fg.blue() * a + bg.blue() * (1.0 - a)))
    return QColor(r, g, b).name()


def _wcag_luminance(c: QColor) -> float:
    """Return WCAG relative luminance for a QColor."""
    vals = []
    for ch in (c.redF(), c.greenF(), c.blueF()):
        vals.append(ch / 12.92 if ch <= 0.03928 else ((ch + 0.055) / 1.055) ** 2.4)
    return 0.2126 * vals[0] + 0.7152 * vals[1] + 0.0722 * vals[2]


def _contrast_text_for(bg_hex: str) -> str:
    """Choose crisp white or dark text with maximum WCAG contrast on bg_hex."""
    c = QColor(bg_hex)
    if not c.isValid():
        return "#ffffff"
    bg_l = _wcag_luminance(c)
    white_ratio = (1.0 + 0.05) / (bg_l + 0.05)
    dark_l = _wcag_luminance(QColor("#11131a"))
    dark_ratio = (bg_l + 0.05) / (dark_l + 0.05)
    return "#11131a" if dark_ratio > white_ratio else "#ffffff"


def normalize_accent_color(raw_accent: Optional[str]) -> str:
    """Normalize a preset id or #RRGGBB string to a valid hex accent."""
    val = str(raw_accent or "").strip().lower()
    if val in ("indigo", "#6366f1"):
        return "#5558ee"
    for preset_id, _label, dark_hex, _light_hex in ACCENT_PRESETS:
        if val == preset_id:
            return dark_hex
    c = QColor(val)
    if c.isValid() and val.startswith("#") and len(val) in (4, 7):
        return c.name()
    return "#5558ee"


_SYSTEM_THEME_CACHE_TTL_SEC = 1.5
_system_theme_cache: Tuple[float, Optional[str]] = (0.0, None)
_initial_qt_palette_mode: Optional[str] = None


def clear_system_theme_cache() -> None:
    """Clear the cached OS theme probe (mainly for tests)."""
    global _system_theme_cache
    _system_theme_cache = (0.0, None)


def _run_theme_query(cmd: List[str], timeout: float = 0.5) -> Tuple[int, str, str]:
    """Run a fast local desktop theme query without blocking startup."""
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return int(proc.returncode), str(proc.stdout or "").strip(), str(proc.stderr or "").strip()
    except Exception:
        return 1, "", ""


def _parse_color_scheme_token(raw: str) -> Optional[str]:
    """Interpret freedesktop/GNOME/XApp color-scheme strings."""
    val = str(raw or "").strip().strip("'\"").lower()
    if not val:
        return None
    if "prefer-dark" in val or val == "dark":
        return "dark"
    if "prefer-light" in val or val == "light":
        return "light"
    return None


def _is_dark_theme_name(name: str) -> Optional[bool]:
    """Return True for dark theme names, False for explicit non-dark names, None if empty."""
    cleaned = str(name or "").strip().strip("'\"").lower()
    if not cleaned:
        return None
    if (
        ":dark" in cleaned
        or cleaned.endswith("-dark")
        or "-dark-" in cleaned
        or "dark" in cleaned
    ):
        return True
    if ":light" in cleaned or cleaned.endswith("-light") or "-light-" in cleaned:
        return False
    return False


def _detect_linux_gtk_ini_theme() -> Optional[str]:
    """Inspect ~/.config/gtk-{3,4}.0/settings.ini and ~/.config/kdeglobals."""
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    saw_explicit_light = False

    for gtk_ver in ("gtk-3.0", "gtk-4.0"):
        ini_path = config_home / gtk_ver / "settings.ini"
        if not ini_path.is_file():
            continue
        try:
            text = ini_path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith(("#", ";", "[")) or "=" not in stripped:
                continue
            key, val = stripped.split("=", 1)
            key_l = key.strip().lower()
            val_l = val.strip().lower()
            if key_l == "gtk-application-prefer-dark-theme" and val_l in ("1", "true", "yes"):
                return "dark"
            if key_l == "gtk-theme-name":
                dark_flag = _is_dark_theme_name(val_l)
                if dark_flag is True:
                    return "dark"
                if dark_flag is False:
                    saw_explicit_light = True

    kdeglobals = config_home / "kdeglobals"
    if kdeglobals.is_file():
        try:
            text = kdeglobals.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            text = ""
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith(("#", ";", "[")) or "=" not in stripped:
                continue
            key, val = stripped.split("=", 1)
            if key.strip().lower() in ("colorscheme", "lookandfeelpackage"):
                dark_flag = _is_dark_theme_name(val)
                if dark_flag is True:
                    return "dark"
                if dark_flag is False:
                    saw_explicit_light = True

    return "light" if saw_explicit_light else None


def _detect_linux_theme_mode() -> Optional[str]:
    """Detect dark/light OS preference on Linux desktops (Mint/Cinnamon, GNOME, KDE, XFCE)."""
    gtk_env = os.environ.get("GTK_THEME", "").strip()
    if gtk_env:
        dark_flag = _is_dark_theme_name(gtk_env)
        if dark_flag is True:
            return "dark"
        if dark_flag is False:
            return "light"

    has_session_bus = bool(os.environ.get("DBUS_SESSION_BUS_ADDRESS") or os.environ.get("XDG_RUNTIME_DIR"))
    saw_light_gtk_theme = False

    if has_session_bus:
        gsettings_bin = shutil.which("gsettings")
        if gsettings_bin:
            for schema, key in (
                ("org.x.apps.portal", "color-scheme"),
                ("org.gnome.desktop.interface", "color-scheme"),
            ):
                rc, out, _ = _run_theme_query([gsettings_bin, "get", schema, key])
                if rc == 0 and out:
                    parsed = _parse_color_scheme_token(out)
                    if parsed is not None:
                        return parsed

        gdbus_bin = shutil.which("gdbus")
        if gdbus_bin:
            rc, out, _ = _run_theme_query(
                [
                    gdbus_bin,
                    "call",
                    "--session",
                    "--dest",
                    "org.freedesktop.portal.Desktop",
                    "--object-path",
                    "/org/freedesktop/portal/desktop",
                    "--method",
                    "org.freedesktop.portal.Settings.Read",
                    "org.freedesktop.appearance",
                    "color-scheme",
                ]
            )
            if rc == 0 and out:
                match = re.search(r"uint32\s+(\d+)", out)
                if match:
                    code = int(match.group(1))
                    if code == 1:
                        return "dark"
                    if code == 2:
                        return "light"

        if gsettings_bin:
            for schema, key in (
                ("org.cinnamon.desktop.interface", "gtk-theme"),
                ("org.gnome.desktop.interface", "gtk-theme"),
                ("org.mate.interface", "gtk-theme"),
            ):
                rc, out, _ = _run_theme_query([gsettings_bin, "get", schema, key])
                if rc == 0 and out:
                    dark_flag = _is_dark_theme_name(out)
                    if dark_flag is True:
                        return "dark"
                    if dark_flag is False:
                        saw_light_gtk_theme = True

    ini_mode = _detect_linux_gtk_ini_theme()
    if ini_mode is not None:
        return ini_mode
    if saw_light_gtk_theme:
        return "light"
    return None


def _detect_os_theme_mode_uncached() -> Optional[str]:
    """Query the host OS for dark vs. light appearance without relying on Qt5's generic palette."""
    if sys.platform == "win32":
        try:
            import winreg  # type: ignore

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return "dark" if int(val) == 0 else "light"
        except Exception:
            return None

    if sys.platform == "darwin":
        defaults_bin = shutil.which("defaults")
        if defaults_bin:
            rc, out, err = _run_theme_query([defaults_bin, "read", "-g", "AppleInterfaceStyle"])
            if rc == 0 and "dark" in out.lower():
                return "dark"
            if rc != 0 and "does not exist" in err.lower():
                return "light"
        return None

    if os.name == "posix":
        return _detect_linux_theme_mode()

    return None


def _detect_os_theme_mode() -> Optional[str]:
    """Cached wrapper around OS dark/light theme detection."""
    global _system_theme_cache
    now = time.monotonic()
    cached_at, cached_mode = _system_theme_cache
    if cached_at > 0.0 and (now - cached_at) < _SYSTEM_THEME_CACHE_TTL_SEC:
        return cached_mode
    detected = _detect_os_theme_mode_uncached()
    _system_theme_cache = (now, detected)
    return detected


def _capture_initial_qt_palette_mode(app: Optional[QApplication] = None) -> Optional[str]:
    """Record the OS-provided QGuiApplication palette before SMOL applies its own QPalette."""
    global _initial_qt_palette_mode
    if _initial_qt_palette_mode is not None:
        return _initial_qt_palette_mode
    try:
        inst = app if app is not None else QGuiApplication.instance()
        if inst is not None and inst.property("_smol_theme_key") is not None:
            return None
        palette = QGuiApplication.palette()
        window_color = palette.color(QPalette.Window)
        mode = "dark" if window_color.lightness() < 128 else "light"
        _initial_qt_palette_mode = mode
        return mode
    except Exception:
        return None


def resolve_theme_mode(configured_theme: str) -> str:
    """Resolve 'auto' against the OS desktop setting or initial Qt application palette."""
    pref = (configured_theme or "auto").lower()
    if pref in ("dark", "light"):
        return pref

    os_mode = _detect_os_theme_mode()
    if os_mode in ("dark", "light"):
        return os_mode

    try:
        inst = QGuiApplication.instance()
        if inst is not None and inst.property("_smol_theme_key") is not None and _initial_qt_palette_mode in ("dark", "light"):
            return _initial_qt_palette_mode
        palette = QGuiApplication.palette()
        window_color = palette.color(QPalette.Window)
        return "dark" if window_color.lightness() < 128 else "light"
    except Exception:
        return "dark"


def get_theme_palette(
    configured_theme: str = "auto",
    accent_color: Optional[str] = None,
) -> ThemePalette:
    """Return dark or light ThemePalette with optional accent customization."""
    mode = resolve_theme_mode(configured_theme)
    base = DARK_PALETTE if mode == "dark" else LIGHT_PALETTE
    if not accent_color:
        return base

    norm = normalize_accent_color(accent_color)
    # Match preset pair for optimal light/dark readability when using a built-in preset
    resolved_accent = norm
    for preset_id, _label, dark_hex, light_hex in ACCENT_PRESETS:
        if norm in (dark_hex.lower(), light_hex.lower(), preset_id):
            resolved_accent = dark_hex if mode == "dark" else light_hex
            break

    if resolved_accent.lower() == base.accent.lower():
        return base

    if mode == "dark":
        accent_hover = _blend_hex("#ffffff", resolved_accent, 0.12)
        accent_soft = _blend_hex(resolved_accent, base.card_bg, 0.22)
        accent_border = _blend_hex(resolved_accent, base.border, 0.72)
    else:
        accent_hover = _blend_hex("#000000", resolved_accent, 0.14)
        accent_soft = _blend_hex(resolved_accent, "#ffffff", 0.13)
        accent_border = _blend_hex(resolved_accent, base.border, 0.68)

    return replace(
        base,
        accent=resolved_accent,
        accent_hover=accent_hover,
        accent_soft=accent_soft,
        accent_border=accent_border,
        text_on_accent=_contrast_text_for(resolved_accent),
    )


def build_qpalette(
    configured_theme: str = "auto",
    accent_color: Optional[str] = None,
) -> QPalette:
    """Build a synchronized QPalette so native widgets & popups never lose text contrast."""
    p = get_theme_palette(configured_theme, accent_color=accent_color)
    pal = QPalette()

    window = QColor(p.window_bg)
    base = QColor(p.card_bg)
    alt = QColor(p.card_alt_bg)
    button = QColor(p.card_bg)
    text = QColor(p.text_primary)
    muted = QColor(p.text_muted)
    accent = QColor(p.accent)
    on_accent = QColor(p.text_on_accent)
    tooltip_bg = QColor(p.card_bg if p.mode == "light" else "#262936")

    for group in (QPalette.Active, QPalette.Inactive):
        pal.setColor(group, QPalette.Window, window)
        pal.setColor(group, QPalette.WindowText, text)
        pal.setColor(group, QPalette.Base, base)
        pal.setColor(group, QPalette.AlternateBase, alt)
        pal.setColor(group, QPalette.ToolTipBase, tooltip_bg)
        pal.setColor(group, QPalette.ToolTipText, text)
        pal.setColor(group, QPalette.Text, text)
        pal.setColor(group, QPalette.Button, button)
        pal.setColor(group, QPalette.ButtonText, text)
        pal.setColor(group, QPalette.BrightText, on_accent)
        pal.setColor(group, QPalette.Link, accent)
        pal.setColor(group, QPalette.Highlight, accent)
        pal.setColor(group, QPalette.HighlightedText, on_accent)
        if hasattr(QPalette, "PlaceholderText"):
            pal.setColor(group, QPalette.PlaceholderText, muted)

    pal.setColor(QPalette.Disabled, QPalette.Window, window)
    pal.setColor(QPalette.Disabled, QPalette.WindowText, muted)
    pal.setColor(QPalette.Disabled, QPalette.Base, alt)
    pal.setColor(QPalette.Disabled, QPalette.Text, muted)
    pal.setColor(QPalette.Disabled, QPalette.Button, alt)
    pal.setColor(QPalette.Disabled, QPalette.ButtonText, muted)
    pal.setColor(QPalette.Disabled, QPalette.Highlight, QColor(p.border_strong))
    pal.setColor(QPalette.Disabled, QPalette.HighlightedText, muted)
    return pal


def build_stylesheet(
    configured_theme: str = "auto",
    accent_color: Optional[str] = None,
) -> str:
    """Generate clean, high-contrast QSS for either dark or light mode."""
    p = get_theme_palette(configured_theme, accent_color=accent_color)
    return f"""
QMainWindow, QDialog {{
    background-color: {p.window_bg};
    color: {p.text_primary};
}}

QWidget {{
    font-family: "Cantarell", "Inter", "Segoe UI", -apple-system, BlinkMacSystemFont, Roboto, Ubuntu, sans-serif;
    font-size: 13px;
    color: {p.text_primary};
}}

QLabel {{
    background-color: transparent;
    color: {p.text_primary};
}}

QLabel#TitleLabel {{
    font-size: 22px;
    font-weight: 700;
    color: {p.text_primary};
    letter-spacing: -0.3px;
}}

QLabel#PageHeading {{
    font-size: 20px;
    font-weight: 700;
    color: {p.text_primary};
}}

QLabel#CardTitle {{
    font-size: 14px;
    font-weight: 700;
    color: {p.text_primary};
}}

QLabel#SubtitleLabel {{
    font-size: 12px;
    color: {p.text_muted};
}}

QLabel#SectionHeading {{
    font-size: 11px;
    font-weight: 700;
    color: {p.text_muted};
    letter-spacing: 0.7px;
}}

QLabel#VersionLabel {{
    font-size: 11px;
    color: {p.text_muted};
}}

QFrame#Sidebar {{
    background-color: {p.sidebar_bg};
    border-right: 1px solid {p.border};
}}

QFrame#SidebarBrand {{
    background-color: transparent;
    border: none;
}}

QFrame#SidebarDivider {{
    background-color: {p.border};
    border: none;
    max-height: 1px;
    min-height: 1px;
}}

QFrame#Divider {{
    background-color: {p.border};
    border: none;
    max-height: 1px;
    min-height: 1px;
}}

QLabel#BrandWordmark {{
    font-family: "Cantarell", "Inter", "Segoe UI", sans-serif;
    font-size: 18px;
    font-weight: 800;
    letter-spacing: 0.6px;
    color: {p.text_primary};
}}

QFrame#Card, QGroupBox {{
    background-color: {p.card_bg};
    border: 1px solid {p.border};
    border-radius: 12px;
}}

QFrame#SubCard {{
    background-color: {p.card_alt_bg};
    border: 1px solid {p.border};
    border-radius: 10px;
}}

QFrame#HeroCard {{
    background-color: {p.card_bg};
    border: 1px solid {p.border_strong};
    border-radius: 14px;
}}

QFrame#DropZone, QFrame#HomeDropCard {{
    background-color: {p.card_alt_bg};
    border: 2px dashed {p.border_strong};
    border-radius: 16px;
}}

QFrame#HomeDropCard[hoverActive="true"] {{
    background-color: {p.hover_bg};
    border: 2px dashed {p.accent};
}}

QFrame#DropZone[dragActive="true"], QFrame#HomeDropCard[dragActive="true"] {{
    background-color: {p.accent_soft};
    border: 2px solid {p.accent};
}}

QFrame#ResultRow, QFrame#QueueRow {{
    background-color: {p.card_bg};
    border: 1px solid {p.border};
    border-radius: 10px;
}}

QFrame#ResultRow:hover, QFrame#QueueRow:hover {{
    border-color: {p.border_strong};
}}

QFrame#StatusBanner {{
    background-color: {p.card_alt_bg};
    border: 1px solid {p.border};
    border-radius: 10px;
}}

QFrame#StepPill, QFrame#FormatTile {{
    background-color: {p.card_alt_bg};
    border: 1px solid {p.border};
    border-radius: 10px;
}}

QWidget#ScrollContent, QWidget#ScrollViewport {{
    background-color: transparent;
}}

QPushButton#NavButton {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 8px 12px;
    text-align: left;
    color: {p.text_secondary};
    font-weight: 500;
}}

QPushButton#NavButton:hover {{
    background-color: {p.hover_bg};
    color: {p.text_primary};
}}

QPushButton#NavButton:checked {{
    background-color: {p.accent_soft};
    border: 1px solid {p.accent_border};
    color: {p.text_primary};
    font-weight: 600;
}}

QPushButton#NavButton:checked:hover {{
    background-color: {p.accent_soft};
    border: 1px solid {p.accent};
    color: {p.text_primary};
}}

QPushButton#SidebarFooterBtn {{
    background-color: {p.card_bg};
    border: 1px solid {p.border};
    border-radius: 7px;
    padding: 6px 10px;
    color: {p.text_secondary};
    font-size: 12px;
    font-weight: 500;
}}

QPushButton#SidebarFooterBtn:hover {{
    background-color: {p.hover_bg};
    border-color: {p.border_strong};
    color: {p.text_primary};
}}

QPushButton {{
    background-color: {p.card_bg};
    border: 1px solid {p.border_strong};
    border-radius: 8px;
    padding: 7px 14px;
    color: {p.text_primary};
    font-weight: 500;
}}

QPushButton:hover {{
    background-color: {p.hover_bg};
    border-color: {p.accent};
    color: {p.text_primary};
}}

QPushButton:pressed {{
    background-color: {p.accent_soft};
    color: {p.text_primary};
}}

QPushButton:checked {{
    background-color: {p.accent_soft};
    border-color: {p.accent};
    color: {p.text_primary};
    font-weight: 600;
}}

QPushButton:disabled {{
    background-color: {p.card_alt_bg};
    color: {p.text_muted};
    border-color: {p.border};
}}

QPushButton#PrimaryButton {{
    background-color: {p.accent};
    border: 1px solid {p.accent};
    color: {p.text_on_accent};
    font-weight: 600;
}}

QPushButton#PrimaryButton:hover {{
    background-color: {p.accent_hover};
    border-color: {p.accent_hover};
    color: {p.text_on_accent};
}}

QPushButton#PrimaryButton:pressed, QPushButton#PrimaryButton:checked {{
    background-color: {p.accent_hover};
    border-color: {p.accent_border};
    color: {p.text_on_accent};
    font-weight: 600;
}}

QPushButton#PrimaryButton:checked:hover {{
    background-color: {p.accent};
    border-color: {p.accent_border};
    color: {p.text_on_accent};
}}

QPushButton#PrimaryButton:disabled {{
    background-color: {p.border};
    border-color: {p.border};
    color: {p.text_muted};
}}

QPushButton#GhostButton {{
    background-color: transparent;
    border: 1px solid transparent;
    color: {p.text_secondary};
    padding: 5px 10px;
}}

QPushButton#GhostButton:hover {{
    background-color: {p.hover_bg};
    color: {p.text_primary};
}}

QPushButton#GhostButton:disabled {{
    background-color: transparent;
    color: {p.text_muted};
}}

QPushButton#ChipButton {{
    background-color: {p.card_alt_bg};
    border: 1px solid {p.border_strong};
    border-radius: 14px;
    padding: 5px 12px;
    font-size: 12px;
    color: {p.text_primary};
}}

QPushButton#ChipButton:hover {{
    background-color: {p.hover_bg};
    border-color: {p.accent};
    color: {p.text_primary};
}}

QPushButton#ChipButton:checked, QPushButton#ChipButton:checked:hover {{
    background-color: {p.accent};
    border-color: {p.accent};
    color: {p.text_on_accent};
    font-weight: 600;
}}

QPushButton#ChipButton:disabled {{
    background-color: {p.card_alt_bg};
    border-color: {p.border};
    color: {p.text_muted};
}}

QPushButton#SegmentedButton {{
    background-color: {p.card_alt_bg};
    border: 1px solid {p.border_strong};
    border-radius: 8px;
    padding: 6px 14px;
    color: {p.text_secondary};
    font-weight: 500;
}}

QPushButton#SegmentedButton:hover {{
    background-color: {p.hover_bg};
    border-color: {p.accent_border};
    color: {p.text_primary};
}}

QPushButton#SegmentedButton:checked, QPushButton#SegmentedButton:checked:hover {{
    background-color: {p.accent};
    border-color: {p.accent};
    color: {p.text_on_accent};
    font-weight: 600;
}}

QPushButton#SegmentedButton:pressed {{
    background-color: {p.accent_hover};
    border-color: {p.accent_hover};
    color: {p.text_on_accent};
}}

QPushButton#DangerOutlineButton {{
    color: {p.error};
    background-color: {p.error_bg};
    border: 1px solid {p.error_border};
    padding: 6px 14px;
    border-radius: 8px;
    font-weight: 600;
}}

QPushButton#DangerOutlineButton:hover {{
    background-color: {p.error};
    border-color: {p.error};
    color: #ffffff;
}}

QPushButton#DangerSolidButton {{
    color: #ffffff;
    background-color: {p.error};
    border: 1px solid {p.error};
    padding: 6px 14px;
    border-radius: 8px;
    font-weight: 600;
}}

QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {{
    background-color: {p.input_bg};
    border: 1px solid {p.border_strong};
    border-radius: 8px;
    padding: 6px 10px;
    color: {p.text_primary};
    selection-background-color: {p.accent};
    selection-color: {p.text_on_accent};
}}

QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover, QLineEdit:hover {{
    border-color: {p.accent_border};
}}

QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus {{
    border-color: {p.accent};
}}

QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QLineEdit:disabled {{
    background-color: {p.card_alt_bg};
    color: {p.text_muted};
    border-color: {p.border};
}}

QComboBox::drop-down {{
    border: none;
    width: 22px;
    background: transparent;
}}

QComboBox QAbstractItemView {{
    background-color: {p.card_bg};
    color: {p.text_primary};
    border: 1px solid {p.border_strong};
    border-radius: 8px;
    padding: 4px;
    outline: 0;
    selection-background-color: {p.accent_soft};
    selection-color: {p.text_primary};
}}

QComboBox QAbstractItemView::item {{
    padding: 6px 10px;
    border-radius: 6px;
    color: {p.text_primary};
}}

QComboBox QAbstractItemView::item:hover {{
    background-color: {p.hover_bg};
    color: {p.text_primary};
}}

QComboBox QAbstractItemView::item:selected {{
    background-color: {p.accent_soft};
    color: {p.text_primary};
}}

QMenu {{
    background-color: {p.card_bg};
    color: {p.text_primary};
    border: 1px solid {p.border_strong};
    border-radius: 8px;
    padding: 4px;
}}

QMenu::item {{
    padding: 6px 18px 6px 12px;
    border-radius: 6px;
    color: {p.text_primary};
    background-color: transparent;
}}

QMenu::item:selected {{
    background-color: {p.accent_soft};
    color: {p.text_primary};
}}

QMenu::item:disabled {{
    color: {p.text_muted};
}}

QMenu::separator {{
    height: 1px;
    background-color: {p.border};
    margin: 4px 8px;
}}

QToolTip {{
    background-color: {p.card_bg};
    color: {p.text_primary};
    border: 1px solid {p.border_strong};
    border-radius: 6px;
    padding: 5px 8px;
}}

QCheckBox, QRadioButton {{
    color: {p.text_primary};
    spacing: 8px;
    background-color: transparent;
}}

QCheckBox:disabled, QRadioButton:disabled {{
    color: {p.text_muted};
}}

QCheckBox::indicator, QRadioButton::indicator {{
    width: 16px;
    height: 16px;
    background-color: {p.input_bg};
    border: 1px solid {p.border_strong};
}}

QCheckBox::indicator {{
    border-radius: 4px;
}}

QRadioButton::indicator {{
    border-radius: 8px;
}}

QCheckBox::indicator:hover, QRadioButton::indicator:hover {{
    border-color: {p.accent};
}}

QCheckBox::indicator:checked, QRadioButton::indicator:checked {{
    background-color: {p.accent};
    border-color: {p.accent};
}}

QSlider::groove:horizontal {{
    border: none;
    height: 6px;
    background-color: {p.border};
    border-radius: 3px;
}}

QSlider::sub-page:horizontal {{
    background-color: {p.accent};
    border-radius: 3px;
}}

QSlider::handle:horizontal {{
    background-color: {p.card_bg};
    border: 2px solid {p.accent};
    width: 16px;
    height: 16px;
    margin: -5px 0;
    border-radius: 9px;
}}

QSlider::handle:horizontal:hover {{
    background-color: {p.accent};
}}

QTabWidget::pane {{
    border: 1px solid {p.border};
    border-radius: 10px;
    background-color: {p.card_bg};
    top: -1px;
}}

QTabBar::tab {{
    background-color: transparent;
    color: {p.text_muted};
    padding: 8px 16px;
    border-bottom: 2px solid transparent;
    font-weight: 500;
}}

QTabBar::tab:hover {{
    color: {p.text_primary};
}}

QTabBar::tab:selected {{
    color: {p.text_primary};
    border-bottom: 2px solid {p.accent};
    font-weight: 600;
}}

QProgressBar {{
    border: none;
    border-radius: 4px;
    background-color: {p.input_bg};
    height: 7px;
    text-align: center;
    color: transparent;
}}

QProgressBar::chunk {{
    background-color: {p.accent};
    border-radius: 4px;
}}

QScrollArea {{
    border: none;
    background-color: transparent;
}}

QScrollArea > QWidget > QWidget {{
    background-color: transparent;
}}

QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px 0;
}}

QScrollBar::handle:vertical {{
    background: {p.scrollbar_handle};
    border-radius: 4px;
    min-height: 24px;
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
    height: 0px;
}}

QScrollBar:horizontal {{
    background: transparent;
    height: 8px;
    margin: 0 2px;
}}

QScrollBar::handle:horizontal {{
    background: {p.scrollbar_handle};
    border-radius: 4px;
    min-width: 24px;
}}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: transparent;
    width: 0px;
}}

QMessageBox {{
    background-color: {p.window_bg};
    color: {p.text_primary};
}}

QMessageBox QLabel {{
    color: {p.text_primary};
}}
"""


def _invoke_refresh_theme(obj: QWidget, palette: ThemePalette) -> None:
    """Invoke class-defined refresh_theme(palette) without probing Qt dynamic attrs."""
    if _is_qt_deleted(obj):
        return
    # Inspect the Python class rather than the QWidget instance so PyQt5 never
    # calls C++ QObject.__getattr__/metaObject() on transient built-in widgets.
    if not callable(getattr(type(obj), "refresh_theme", None)):
        return
    try:
        obj.refresh_theme(palette)  # type: ignore[attr-defined]
    except Exception:
        pass


def refresh_widget_tree_theme(widget: QWidget, palette: ThemePalette) -> None:
    """Recursively invoke refresh_theme(palette) on widgets that implement it."""
    if _is_qt_deleted(widget):
        return
    _invoke_refresh_theme(widget, palette)
    try:
        children = widget.findChildren(QWidget)
    except RuntimeError:
        return
    for child in children:
        _invoke_refresh_theme(child, palette)


def apply_app_theme(
    app: Optional[QApplication],
    configured_theme: str = "auto",
    accent_color: Optional[str] = None,
) -> ThemePalette:
    """Apply synchronized QPalette and QSS to QApplication and refresh themed widgets."""
    if app is not None and app.property("_smol_theme_key") is None:
        _capture_initial_qt_palette_mode(app)
    palette = get_theme_palette(configured_theme, accent_color=accent_color)
    if app is not None:
        qss = build_stylesheet(configured_theme, accent_color=accent_color)
        theme_key = f"{palette.mode}|{palette.accent}"
        if app.property("_smol_theme_key") != theme_key or app.styleSheet() != qss:
            app.setPalette(build_qpalette(configured_theme, accent_color=accent_color))
            app.setStyleSheet(qss)
            app.setProperty("_smol_theme_key", theme_key)
        for top in list(app.topLevelWidgets()):
            if not _is_qt_deleted(top):
                refresh_widget_tree_theme(top, palette)
    return palette
