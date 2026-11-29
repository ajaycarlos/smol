"""Adaptive dark/light theme management for SMOL."""

from dataclasses import dataclass
from PyQt5.QtGui import QGuiApplication, QPalette


@dataclass(frozen=True)
class ThemePalette:
    """Color tokens used by both QSS and custom QPainter widgets."""

    mode: str  # "dark" or "light"
    window_bg: str
    card_bg: str
    card_alt_bg: str
    border: str
    border_strong: str
    text_primary: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_soft: str
    success: str
    warning: str
    error: str
    input_bg: str


DARK_PALETTE = ThemePalette(
    mode="dark",
    window_bg="#13141a",
    card_bg="#1b1d26",
    card_alt_bg="#161821",
    border="#2b2e3b",
    border_strong="#3c4054",
    text_primary="#f8fafc",
    text_muted="#94a3b8",
    accent="#6366f1",
    accent_hover="#4f46e5",
    accent_soft="#232642",
    success="#10b981",
    warning="#f59e0b",
    error="#ef4444",
    input_bg="#101117",
)

LIGHT_PALETTE = ThemePalette(
    mode="light",
    window_bg="#f6f7fb",
    card_bg="#ffffff",
    card_alt_bg="#f1f3f9",
    border="#e2e8f0",
    border_strong="#cbd5e1",
    text_primary="#0f172a",
    text_muted="#64748b",
    accent="#4f46e5",
    accent_hover="#4338ca",
    accent_soft="#eef2ff",
    success="#059669",
    warning="#d97706",
    error="#dc2626",
    input_bg="#f8fafc",
)


def resolve_theme_mode(configured_theme: str) -> str:
    """Resolve 'auto' against the OS/Qt application palette."""
    pref = (configured_theme or "auto").lower()
    if pref in ("dark", "light"):
        return pref
    try:
        palette = QGuiApplication.palette()
        window_color = palette.color(QPalette.Window)
        return "dark" if window_color.lightness() < 128 else "light"
    except Exception:
        return "dark"


def get_theme_palette(configured_theme: str = "auto") -> ThemePalette:
    """Return dark or light ThemePalette for the configured mode."""
    return DARK_PALETTE if resolve_theme_mode(configured_theme) == "dark" else LIGHT_PALETTE


def build_stylesheet(configured_theme: str = "auto") -> str:
    """Generate clean, high-contrast QSS for either dark or light mode."""
    p = get_theme_palette(configured_theme)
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
}}

QLabel#TitleLabel {{
    font-size: 20px;
    font-weight: 700;
    color: {p.text_primary};
    letter-spacing: -0.3px;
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

QFrame#Card, QGroupBox {{
    background-color: {p.card_bg};
    border: 1px solid {p.border};
    border-radius: 12px;
}}

QFrame#DropZone {{
    background-color: {p.card_alt_bg};
    border: 2px dashed {p.border_strong};
    border-radius: 14px;
}}

QFrame#DropZone[dragActive="true"] {{
    background-color: {p.accent_soft};
    border: 2px solid {p.accent};
}}

QFrame#ResultRow, QFrame#QueueRow {{
    background-color: {p.card_bg};
    border: 1px solid {p.border};
    border-radius: 10px;
}}

QFrame#StatusBanner {{
    background-color: {p.card_alt_bg};
    border: 1px solid {p.border};
    border-radius: 8px;
}}

QFrame#Sidebar {{
    background-color: {p.card_alt_bg};
    border-right: 1px solid {p.border};
}}

QFrame#SidebarBrand {{
    background-color: transparent;
    border-bottom: 1px solid {p.border};
}}

QLabel#BrandWordmark {{
    font-family: "Cantarell", "Inter", "Segoe UI", sans-serif;
    font-size: 22px;
    font-weight: 800;
    letter-spacing: 0.8px;
    color: {p.text_primary};
}}

QFrame#StepPill {{
    background-color: {p.card_alt_bg};
    border: 1px solid {p.border};
    border-radius: 9px;
}}

QFrame#FormatTile {{
    background-color: {p.card_alt_bg};
    border: 1px solid {p.border};
    border-radius: 10px;
}}

QPushButton#NavButton {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 9px 12px;
    text-align: left;
    color: {p.text_muted};
    font-weight: 500;
}}

QPushButton#NavButton:hover {{
    background-color: {p.card_bg};
    color: {p.text_primary};
    border-color: {p.border};
}}

QPushButton#NavButton:checked {{
    background-color: {p.accent_soft};
    border: 1px solid {p.accent};
    color: {p.text_primary};
    font-weight: 600;
}}

QFrame#HeroCard {{
    background-color: {p.card_bg};
    border: 1px solid {p.border_strong};
    border-radius: 12px;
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
    background-color: {p.card_alt_bg};
    border-color: {p.accent};
}}

QPushButton:pressed {{
    background-color: {p.accent_soft};
}}

QPushButton:checked {{
    background-color: {p.accent_soft};
    border-color: {p.accent};
    color: {p.text_primary};
}}

QPushButton:disabled {{
    color: {p.text_muted};
    border-color: {p.border};
}}

QPushButton#PrimaryButton {{
    background-color: {p.accent};
    border: 1px solid {p.accent};
    color: #ffffff;
    font-weight: 600;
}}

QPushButton#PrimaryButton:hover {{
    background-color: {p.accent_hover};
}}

QPushButton#GhostButton {{
    background-color: transparent;
    border: 1px solid transparent;
    color: {p.text_muted};
    padding: 5px 10px;
}}

QPushButton#GhostButton:hover {{
    background-color: {p.card_alt_bg};
    color: {p.text_primary};
}}

QPushButton#ChipButton {{
    background-color: {p.card_alt_bg};
    border: 1px solid {p.border};
    border-radius: 14px;
    padding: 4px 11px;
    font-size: 12px;
    color: {p.text_primary};
}}

QPushButton#ChipButton:checked {{
    background-color: {p.accent};
    border-color: {p.accent};
    color: #ffffff;
}}

QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {{
    background-color: {p.input_bg};
    border: 1px solid {p.border_strong};
    border-radius: 7px;
    padding: 6px 10px;
    color: {p.text_primary};
    selection-background-color: {p.accent};
}}

QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus {{
    border-color: {p.accent};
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

QTabBar::tab:selected {{
    color: {p.text_primary};
    border-bottom: 2px solid {p.accent};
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
    background: {p.border_strong};
    border-radius: 4px;
    min-height: 24px;
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
"""
