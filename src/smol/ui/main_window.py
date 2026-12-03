"""Main desktop client window for SMOL v4.0.0.

Provides a spacious, decluttered desktop utility interface with a collapsible
left navigation sidebar, live Light/Dark theme synchronization, subtle motion,
and clean views tailored to SMOL's compression workflow:
Home, General, Presets, Donut & Shortcuts, Theme, and About.
"""

from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PyQt5.QtCore import (
    QEasingCurve,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    pyqtSignal,
)
from PyQt5.QtGui import (
    QCloseEvent,
    QColor,
    QConicalGradient,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDropEvent,
    QFont,
    QKeySequence,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPen,
    QRadialGradient,
)
from PyQt5.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QShortcut,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from smol import __version__
from smol.config.defaults import (
    DEFAULT_DONUT_SCALE,
    DEFAULT_DWELL_MS,
    KB_BYTES,
    MAX_DONUT_SCALE,
    MB_BYTES,
    MIN_DONUT_SCALE,
    PLATFORM_QUICK_LIMITS,
    TARGET_PRESETS,
    TRIGGER_KEYS,
)
from smol.config.store import (
    compute_target_bytes,
    format_trigger_key_label,
    get_default_config_path,
    normalize_trigger_key,
)
from smol.core.validators import is_supported_drop_path
from smol.platform.base import PlatformCapabilities
from smol.ui.batch_queue_view import BatchQueueView
from smol.ui.icons import draw_vector_icon, make_vector_qicon
from smol.ui.preferences_view import DonutPreviewCanvas
from smol.ui.results_view import ResultsView
from smol.ui.theme import (
    ACCENT_PRESETS,
    ThemePalette,
    get_theme_palette,
    normalize_accent_color,
)
from smol.ui.widgets import (
    AccentSwatchButton,
    AnimatedStackedWidget,
    CheckmarkCheckBox,
    SettingRow,
    ToggleSwitch,
)
from smol.utils.binary_resolver import get_ffmpeg_info, get_ghostscript_info
from smol.utils.file_ops import open_url_external, reveal_in_file_manager
from smol.utils.formatting import format_bytes
from smol.utils.resources import load_brand_fonts

GITHUB_REPO_URL = "https://github.com/ajaycarlos/smol"
BUY_ME_A_COFFEE_URL = "https://buymeacoffee.com/ajaycarlos"


class BrandDonutMark(QWidget):
    """Vector-rendered SMOL donut emblem matching the floating overlay palette."""

    def __init__(self, size: int = 34, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._size = max(20, int(size))
        self._gradient_angle = 42.0
        self._palette: ThemePalette = get_theme_palette()
        self.setFixedSize(self._size, self._size)

    def set_gradient_angle(self, angle: float) -> None:
        self._gradient_angle = float(angle) % 360.0
        self.update()

    def refresh_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        radius = self._size * 0.36
        thickness = max(3.5, radius * (13.0 / 42.0))

        halo_r = radius + thickness * 0.65
        halo = QRadialGradient(QPointF(cx, cy), halo_r)
        halo_alpha = 90 if self._palette.mode == "dark" else 48
        halo.setColorAt(0.0, QColor(99, 102, 241, halo_alpha))
        halo.setColorAt(0.65, QColor(56, 189, 248, 28))
        halo.setColorAt(1.0, QColor(56, 189, 248, 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(QPointF(cx, cy), halo_r, halo_r)

        inner_r = max(4.0, radius - thickness * 0.45)
        painter.setBrush(QColor("#14182a"))
        painter.drawEllipse(QPointF(cx, cy), inner_r, inner_r)

        ring_rect = QRectF(cx - radius, cy - radius, radius * 2.0, radius * 2.0)
        painter.setPen(QPen(QColor(255, 255, 255, 32), thickness, Qt.SolidLine, Qt.RoundCap))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(ring_rect)

        grad = QConicalGradient(QPointF(cx, cy), self._gradient_angle)
        grad.setColorAt(0.00, QColor("#6366f1"))
        grad.setColorAt(0.50, QColor("#38bdf8"))
        grad.setColorAt(1.00, QColor("#6366f1"))
        painter.setPen(QPen(grad, thickness, Qt.SolidLine, Qt.RoundCap))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(ring_rect)


class BrandWordmarkLabel(QWidget):
    """Crisp SMOL wordmark rendered in the bundled Cantarell brand font."""

    def __init__(self, parent: Optional[QWidget] = None, align_center: bool = False) -> None:
        super().__init__(parent)
        self.setFixedHeight(24)
        self.setMinimumWidth(78)
        self._text = "SMOL"
        self._align_center = align_center
        self._palette: ThemePalette = get_theme_palette()

    def text(self) -> str:
        return self._text

    def refresh_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        font = QFont("Cantarell")
        font.setPixelSize(19)
        font.setWeight(QFont.ExtraBold)
        font.setLetterSpacing(QFont.PercentageSpacing, 105)
        painter.setFont(font)

        rect = QRectF(0.0, 0.0, float(self.width()), float(self.height()))
        if self._palette.mode == "light":
            grad = QLinearGradient(0.0, 0.0, 76.0, float(self.height()))
            grad.setColorAt(0.0, QColor("#4338ca"))
            grad.setColorAt(0.6, QColor("#4f46e5"))
            grad.setColorAt(1.0, QColor("#0284c7"))
        else:
            grad_x1 = float(self.width()) * 0.2 if self._align_center else 0.0
            grad_x2 = float(self.width()) * 0.8 if self._align_center else 76.0
            grad = QLinearGradient(grad_x1, 0.0, grad_x2, float(self.height()))
            grad.setColorAt(0.0, QColor("#818cf8"))
            grad.setColorAt(0.55, QColor("#6366f1"))
            grad.setColorAt(1.0, QColor("#38bdf8"))
        painter.setPen(QPen(grad, 1.0))
        align = Qt.AlignCenter if self._align_center else (Qt.AlignLeft | Qt.AlignVCenter)
        painter.drawText(rect, align, self._text)


class _DropBadgeCircle(QWidget):
    """Centered circular icon badge inside HomeDropCard."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(56, 56)
        self._palette: ThemePalette = get_theme_palette()
        self._active = False

    def set_active(self, active: bool) -> None:
        self._active = bool(active)
        self.update()

    def refresh_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        p = self._palette
        bg = QColor(p.accent if self._active else p.accent_soft)
        fg = QColor(p.text_on_accent if self._active else p.accent)
        painter.setPen(QPen(QColor(p.accent_border), 1.0))
        painter.setBrush(bg)
        painter.drawEllipse(QRectF(1.0, 1.0, 54.0, 54.0))
        draw_vector_icon(painter, "upload", QRectF(15.0, 15.0, 26.0, 26.0), fg, stroke_width=2.0)


class HomeDropCard(QFrame):
    """Spacious, uncluttered Home drop & click-to-select area inspired by filee."""

    files_dropped = pyqtSignal(list)
    clicked = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("HomeDropCard")
        self.setAcceptDrops(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(186)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 22)
        lay.setSpacing(10)
        lay.addStretch(1)

        badge_row = QHBoxLayout()
        badge_row.addStretch(1)
        self.badge_icon = _DropBadgeCircle()
        badge_row.addWidget(self.badge_icon)
        badge_row.addStretch(1)
        lay.addLayout(badge_row)

        self.title_lbl = QLabel("Drop files here")
        self.title_lbl.setAlignment(Qt.AlignCenter)
        self.title_lbl.setStyleSheet("font-size: 16px; font-weight: 700;")
        lay.addWidget(self.title_lbl)

        self.subtitle_lbl = QLabel(
            "Or hold Ctrl while dragging files in your file manager. The donut opens at your cursor."
        )
        self.subtitle_lbl.setObjectName("SubtitleLabel")
        self.subtitle_lbl.setAlignment(Qt.AlignCenter)
        self.subtitle_lbl.setWordWrap(True)
        lay.addWidget(self.subtitle_lbl)

        self.action_hint_lbl = QLabel("Click to select files")
        self.action_hint_lbl.setObjectName("SubtitleLabel")
        self.action_hint_lbl.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.action_hint_lbl)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch(1)
        self.choose_files_btn = QPushButton("Choose Files…")
        self.choose_files_btn.setCursor(Qt.PointingHandCursor)
        self.choose_files_btn.clicked.connect(self.clicked.emit)
        btn_row.addWidget(self.choose_files_btn)

        self.home_summon_btn = QPushButton("Summon SMOL")
        self.home_summon_btn.setCheckable(True)
        self.home_summon_btn.setCursor(Qt.PointingHandCursor)
        btn_row.addWidget(self.home_summon_btn)
        btn_row.addStretch(1)
        lay.addLayout(btn_row)
        lay.addStretch(1)

    def set_trigger_hint(self, trigger_label: str) -> None:
        self.subtitle_lbl.setText(
            f"Or hold {trigger_label} while dragging files in your file manager. "
            "The donut opens at your cursor."
        )

    def _repolish(self) -> None:
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def enterEvent(self, event) -> None:  # type: ignore[override]
        self.setProperty("hoverActive", True)
        self._repolish()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        self.setProperty("hoverActive", False)
        self._repolish()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    @staticmethod
    def _extract_supported_paths(event) -> List[Path]:
        mime = event.mimeData()
        if not mime or not mime.hasUrls():
            return []
        paths: List[Path] = []
        for url in mime.urls():
            if url.isLocalFile():
                p = Path(url.toLocalFile())
                if is_supported_drop_path(p):
                    paths.append(p)
        return paths

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # type: ignore[override]
        if self._extract_supported_paths(event):
            self.setProperty("dragActive", True)
            self.badge_icon.set_active(True)
            self._repolish()
            event.acceptProposedAction()
            return
        event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:  # type: ignore[override]
        self.setProperty("dragActive", False)
        self.badge_icon.set_active(False)
        self._repolish()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # type: ignore[override]
        self.setProperty("dragActive", False)
        self.badge_icon.set_active(False)
        self._repolish()
        paths = self._extract_supported_paths(event)
        if paths:
            event.acceptProposedAction()
            self.files_dropped.emit(paths)
            return
        event.ignore()


class _PresetCategoryControls:
    """Typed container holding controls for a single compression category card."""

    def __init__(
        self,
        mode_combo: QComboBox,
        preset_combo: QComboBox,
        custom_spin: QDoubleSpinBox,
        custom_unit: QComboBox,
        quality_combo: QComboBox,
        metadata_chk: Optional[ToggleSwitch] = None,
        status_note_lbl: Optional[QLabel] = None,
    ) -> None:
        self.mode_combo = mode_combo
        self.preset_combo = preset_combo
        self.custom_spin = custom_spin
        self.custom_unit = custom_unit
        self.quality_combo = quality_combo
        self.metadata_chk = metadata_chk
        self.status_note_lbl = status_note_lbl


class MainWindow(QMainWindow):
    """Clean, decluttered desktop dashboard window for SMOL v4.0.0."""

    preferences_requested = pyqtSignal()
    onboarding_requested = pyqtSignal()
    summon_donut_requested = pyqtSignal()
    reset_donut_position_requested = pyqtSignal()
    retry_hooks_requested = pyqtSignal()
    files_dropped = pyqtSignal(list)
    files_selected_for_donut = pyqtSignal(list)
    cancel_donut_selection_requested = pyqtSignal()
    config_updated = pyqtSignal(dict)
    minimized_to_tray = pyqtSignal()
    quit_requested = pyqtSignal()
    uninstall_requested = pyqtSignal(bool)
    clipboard_compress_requested = pyqtSignal()
    undo_requested = pyqtSignal()

    _SIDEBAR_EXPANDED_W = 224
    _SIDEBAR_COLLAPSED_W = 64

    _NAV_ITEMS: List[Tuple[str, str, str]] = [
        ("Home", "home", "Drop files or review recent compressions"),
        ("General", "general", "Output safety, tray behavior, history, and watch folder"),
        ("Presets", "presets", "Default target ceilings and quality profiles per file type"),
        ("Donut && Shortcuts", "donut", "Summon gesture, anti-lasso dwell, size, and hotkeys"),
        ("Theme", "theme", "Appearance, accent colour, and motion preferences"),
        ("About", "about", "Version, local compression engines, and maintenance"),
    ]

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        load_brand_fonts()
        self.setWindowTitle("SMOL")
        self.setMinimumSize(840, 590)
        self.resize(960, 660)

        self._hide_on_close = False
        self._current_config: Dict[str, Any] = {}
        self._palette: ThemePalette = get_theme_palette()
        self._reduce_animations = False
        self._sidebar_collapsed = False
        self._syncing_ui = False

        self._nav_buttons: List[QPushButton] = []
        self._nav_icon_names: List[str] = []
        self._nav_labels: List[str] = []
        self._sidebar_anim: Optional[QPropertyAnimation] = None
        self._swatch_buttons: Dict[str, AccentSwatchButton] = {}
        self._theme_mode_buttons: Dict[str, QPushButton] = {}
        self._trigger_key_chips: Dict[str, QPushButton] = {}
        self._preset_tab_buttons: List[QPushButton] = []

        self._build_ui()
        self.refresh_theme(self._palette)

        summon_sc = QShortcut(QKeySequence("Ctrl+Shift+S"), self)
        summon_sc.activated.connect(self.summon_donut_requested.emit)
        quit_sc = QShortcut(QKeySequence("Ctrl+Q"), self)
        quit_sc.activated.connect(self.quit_requested.emit)
        self._clip_shortcut = QShortcut(QKeySequence("Ctrl+Shift+V"), self)
        self._clip_shortcut.activated.connect(self.clipboard_compress_requested.emit)
        self._undo_shortcut = QShortcut(QKeySequence("Ctrl+Z"), self)
        self._undo_shortcut.activated.connect(self.undo_requested.emit)
        self._esc_shortcut = QShortcut(QKeySequence(Qt.Key_Escape), self)
        self._esc_shortcut.activated.connect(self.cancel_donut_selection_requested.emit)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        shell = QHBoxLayout(central)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        shell.addWidget(self._build_sidebar())

        content_wrap = QWidget()
        content_layout = QVBoxLayout(content_wrap)
        content_layout.setContentsMargins(28, 22, 28, 20)
        content_layout.setSpacing(14)

        content_layout.addLayout(self._build_top_bar())

        self.stack = AnimatedStackedWidget()
        self.home_page = self._build_home_page()
        self.general_page = self._build_general_page()
        self.presets_page = self._build_presets_page()
        self.trigger_page = self._build_trigger_page()
        self.theme_page = self._build_theme_page()
        self.about_page = self._build_about_page()

        self.stack.addWidget(self.home_page)
        self.stack.addWidget(self.general_page)
        self.stack.addWidget(self.presets_page)
        self.stack.addWidget(self.trigger_page)
        self.stack.addWidget(self.theme_page)
        self.stack.addWidget(self.about_page)
        content_layout.addWidget(self.stack, 1)

        shell.addWidget(content_wrap, 1)
        self._select_nav_index(0)

    def _build_sidebar(self) -> QFrame:
        self.sidebar = QFrame()
        self.sidebar.setObjectName("Sidebar")
        self.sidebar.setMinimumWidth(self._SIDEBAR_EXPANDED_W)
        self.sidebar.setMaximumWidth(self._SIDEBAR_EXPANDED_W)

        layout = QVBoxLayout(self.sidebar)
        layout.setContentsMargins(12, 16, 12, 14)
        layout.setSpacing(4)

        # Brand header
        brand_frame = QFrame()
        brand_frame.setObjectName("SidebarBrand")
        brand_row = QHBoxLayout(brand_frame)
        brand_row.setContentsMargins(6, 2, 4, 12)
        brand_row.setSpacing(10)

        self.brand_logo_widget = BrandDonutMark(size=32)
        brand_row.addWidget(self.brand_logo_widget, 0, Qt.AlignVCenter)

        self.brand_text_widget = QWidget()
        brand_text_col = QVBoxLayout(self.brand_text_widget)
        brand_text_col.setContentsMargins(0, 0, 0, 0)
        brand_text_col.setSpacing(0)
        self.brand_wordmark_lbl = BrandWordmarkLabel()
        brand_text_col.addWidget(self.brand_wordmark_lbl)

        self.brand_sub_lbl = QLabel("Hold. Drag. Drop.")
        self.brand_sub_lbl.setObjectName("SubtitleLabel")
        brand_text_col.addWidget(self.brand_sub_lbl)
        brand_row.addWidget(self.brand_text_widget, 1)
        layout.addWidget(brand_frame)

        # Navigation rail
        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)

        for idx, (label, icon_name, _desc) in enumerate(self._NAV_ITEMS):
            btn = QPushButton(label)
            btn.setObjectName("NavButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setIconSize(QSize(18, 18))
            btn.setToolTip(label.replace("&&", "&"))
            btn.clicked.connect(lambda _checked=False, i=idx: self._select_nav_index(i))
            self._nav_group.addButton(btn, idx)
            self._nav_buttons.append(btn)
            self._nav_icon_names.append(icon_name)
            self._nav_labels.append(label)
            layout.addWidget(btn)

        layout.addStretch(1)

        # Collapsible sidebar toggle button (bottom-left like filee)
        self.sidebar_toggle_btn = QPushButton("")
        self.sidebar_toggle_btn.setObjectName("GhostButton")
        self.sidebar_toggle_btn.setCursor(Qt.PointingHandCursor)
        self.sidebar_toggle_btn.setIconSize(QSize(18, 18))
        self.sidebar_toggle_btn.setFixedHeight(34)
        self.sidebar_toggle_btn.setToolTip("Collapse or expand sidebar")
        self.sidebar_toggle_btn.clicked.connect(self.toggle_sidebar)
        layout.addWidget(self.sidebar_toggle_btn, 0, Qt.AlignLeft)

        # Compact footer links
        self.footer_links_widget = QWidget()
        footer_col = QVBoxLayout(self.footer_links_widget)
        footer_col.setContentsMargins(0, 4, 0, 2)
        footer_col.setSpacing(6)

        self.sidebar_github_btn = QPushButton("GitHub")
        self.sidebar_github_btn.setObjectName("SidebarFooterBtn")
        self.sidebar_github_btn.setCursor(Qt.PointingHandCursor)
        self.sidebar_github_btn.setIconSize(QSize(14, 14))
        self.sidebar_github_btn.setToolTip(GITHUB_REPO_URL)
        self.sidebar_github_btn.clicked.connect(
            lambda _c=False: open_url_external(GITHUB_REPO_URL)
        )
        footer_col.addWidget(self.sidebar_github_btn)

        self.sidebar_coffee_btn = QPushButton("Buy Me a Coffee")
        self.sidebar_coffee_btn.setObjectName("SidebarFooterBtn")
        self.sidebar_coffee_btn.setCursor(Qt.PointingHandCursor)
        self.sidebar_coffee_btn.setIconSize(QSize(14, 14))
        self.sidebar_coffee_btn.setToolTip(BUY_ME_A_COFFEE_URL)
        self.sidebar_coffee_btn.clicked.connect(
            lambda _c=False: open_url_external(BUY_ME_A_COFFEE_URL)
        )
        footer_col.addWidget(self.sidebar_coffee_btn)
        layout.addWidget(self.footer_links_widget)

        self.sidebar_version_lbl = QLabel(f"Version {__version__}")
        self.sidebar_version_lbl.setObjectName("VersionLabel")
        self.sidebar_version_lbl.setContentsMargins(6, 2, 6, 0)
        layout.addWidget(self.sidebar_version_lbl)

        return self.sidebar

    def _build_top_bar(self) -> QHBoxLayout:
        header = QHBoxLayout()
        header.setSpacing(10)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self.page_title_lbl = QLabel("Home")
        self.page_title_lbl.setObjectName("TitleLabel")
        self.tagline_lbl = QLabel("Drop files or review recent compressions")
        self.tagline_lbl.setObjectName("SubtitleLabel")
        title_col.addWidget(self.page_title_lbl)
        title_col.addWidget(self.tagline_lbl)
        header.addLayout(title_col, 1)

        # Compact status pill (clean dot + concise label; full detail in tooltip & Shortcuts page)
        self.status_banner = QFrame()
        self.status_banner.setObjectName("StatusBanner")
        st_lay = QHBoxLayout(self.status_banner)
        st_lay.setContentsMargins(10, 5, 12, 5)
        st_lay.setSpacing(7)

        self.status_dot = QLabel("●")
        st_lay.addWidget(self.status_dot, 0, Qt.AlignVCenter)

        self.status_title = QLabel("Ready")
        self.status_title.setStyleSheet("font-weight: 600; font-size: 12px;")
        st_lay.addWidget(self.status_title, 0, Qt.AlignVCenter)

        self.status_detail = QLabel("")
        self.status_detail.setObjectName("SubtitleLabel")
        self.status_detail.setVisible(False)
        st_lay.addWidget(self.status_detail)

        header.addWidget(self.status_banner)

        self.donut_btn = QPushButton("Summon SMOL")
        self.donut_btn.setObjectName("PrimaryButton")
        self.donut_btn.setCheckable(True)
        self.donut_btn.setCursor(Qt.PointingHandCursor)
        self.donut_btn.setToolTip(
            "Pin or hide the floating SMOL donut overlay (Ctrl+Shift+S). "
            "Use it to test the donut or as a manual fallback when global drag hooks are limited."
        )
        self.donut_btn.clicked.connect(self.summon_donut_requested.emit)
        header.addWidget(self.donut_btn)

        self.clip_btn = QPushButton("Clipboard")
        self.clip_btn.setCursor(Qt.PointingHandCursor)
        self.clip_btn.setIconSize(QSize(15, 15))
        self.clip_btn.setToolTip("Compress image currently on clipboard (Ctrl+Shift+V)")
        self.clip_btn.clicked.connect(self.clipboard_compress_requested.emit)
        header.addWidget(self.clip_btn)

        return header

    @staticmethod
    def _wrap_scroll(container: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.viewport().setAutoFillBackground(False)
        scroll.viewport().setObjectName("ScrollViewport")
        container.setObjectName("ScrollContent")
        scroll.setWidget(container)
        return scroll

    @staticmethod
    def _make_divider() -> QFrame:
        line = QFrame()
        line.setObjectName("Divider")
        line.setFrameShape(QFrame.HLine)
        return line

    def _build_home_page(self) -> QWidget:
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(0, 4, 0, 0)
        root.setSpacing(16)

        self.home_drop_card = HomeDropCard()
        self.home_drop_card.files_dropped.connect(self.files_dropped.emit)
        self.home_drop_card.clicked.connect(self._open_file_picker)
        self.home_summon_btn = self.home_drop_card.home_summon_btn
        self.home_summon_btn.clicked.connect(self.summon_donut_requested.emit)
        root.addWidget(self.home_drop_card)

        # Compact inline queue section (visible while compressing or when user opens queue)
        self.queue_card = QFrame()
        self.queue_card.setObjectName("Card")
        self.queue_card.setVisible(False)
        qc_lay = QVBoxLayout(self.queue_card)
        qc_lay.setContentsMargins(14, 12, 14, 12)
        qc_lay.setSpacing(6)
        self.queue_view = BatchQueueView()
        self.queue_view.setMaximumHeight(210)
        qc_lay.addWidget(self.queue_view)
        root.addWidget(self.queue_card)

        self.results_view = ResultsView()
        root.addWidget(self.results_view, 1)

        return page

    def home_drop_center_global(self) -> QPoint:
        """Return global screen center coordinates of the Home dropzone card."""
        card = self.home_drop_card
        if self.isVisible() and card.isVisible() and card.width() > 20 and card.height() > 20:
            return card.mapToGlobal(card.rect().center())
        from PyQt5.QtWidgets import QApplication

        screen = QApplication.primaryScreen()
        if screen is not None:
            return screen.availableGeometry().center()
        return self.frameGeometry().center()

    def _open_file_picker(self) -> None:
        chosen, _ = QFileDialog.getOpenFileNames(
            self,
            "Select files to compress with SMOL",
            str(Path.home()),
            "Supported Files (*.jpg *.jpeg *.png *.webp *.avif *.gif *.tif *.tiff *.pdf "
            "*.docx *.pptx *.xlsx *.odt *.ods *.odp *.epub *.svg *.zip "
            "*.mp4 *.mov *.mkv *.webm *.mp3 *.m4a *.ogg *.opus);;All Files (*)",
            options=QFileDialog.Options(),
        )
        if chosen:
            self.files_selected_for_donut.emit([Path(p) for p in chosen])

    def _build_general_page(self) -> QWidget:
        container = QWidget()
        root = QVBoxLayout(container)
        root.setContentsMargins(0, 4, 4, 0)
        root.setSpacing(14)

        # Card 1: Launch & Tray Behavior
        behav_card = QFrame()
        behav_card.setObjectName("Card")
        bl = QVBoxLayout(behav_card)
        bl.setContentsMargins(18, 16, 18, 16)
        bl.setSpacing(12)

        self.launch_login_switch = ToggleSwitch()
        self.launch_login_switch.toggled.connect(self._emit_general_update)
        bl.addWidget(
            SettingRow(
                "Start SMOL when I sign in",
                "Runs silently in the tray so the floating donut is always ready.",
                self.launch_login_switch,
            )
        )
        bl.addWidget(self._make_divider())

        self.close_behavior_combo = QComboBox()
        self.close_behavior_combo.setMinimumWidth(190)
        self.close_behavior_combo.addItem("Ask every time", "ask")
        self.close_behavior_combo.addItem("Hide to system tray", "tray")
        self.close_behavior_combo.addItem("Quit SMOL", "quit")
        self.close_behavior_combo.currentIndexChanged.connect(self._emit_general_update)
        bl.addWidget(
            SettingRow(
                "When I close the window",
                "Keep SMOL running in the background or exit completely.",
                self.close_behavior_combo,
            )
        )
        bl.addWidget(self._make_divider())

        self.notifications_chk = ToggleSwitch()
        self.notifications_chk.toggled.connect(self._emit_general_update)
        bl.addWidget(
            SettingRow(
                "Desktop notifications",
                "Show a tray notification when a compression batch finishes.",
                self.notifications_chk,
            )
        )
        bl.addWidget(self._make_divider())

        self.sounds_chk = ToggleSwitch()
        self.sounds_chk.toggled.connect(self._emit_general_update)
        bl.addWidget(
            SettingRow(
                "Micro-sound effects",
                "Subtle audio ticks when hovering or snapping onto donut petals.",
                self.sounds_chk,
            )
        )
        root.addWidget(behav_card)

        # Card 2: Output & Safety
        out_card = QFrame()
        out_card.setObjectName("Card")
        ol = QVBoxLayout(out_card)
        ol.setContentsMargins(18, 16, 18, 16)
        ol.setSpacing(12)

        out_hdr = QLabel("OUTPUT & SAFETY")
        out_hdr.setObjectName("SectionHeading")
        ol.addWidget(out_hdr)

        dir_controls = QWidget()
        dir_row = QHBoxLayout(dir_controls)
        dir_row.setContentsMargins(0, 0, 0, 0)
        dir_row.setSpacing(6)
        self.output_dir_edit = QLineEdit()
        self.output_dir_edit.setMinimumWidth(220)
        self.output_dir_edit.setPlaceholderText("Same folder as source file")
        self.output_dir_edit.editingFinished.connect(self._emit_general_update)
        browse_out_btn = QPushButton("Browse…")
        browse_out_btn.clicked.connect(self._browse_output_dir)
        reset_out_btn = QPushButton("Reset")
        reset_out_btn.clicked.connect(self._clear_output_dir)
        dir_row.addWidget(self.output_dir_edit, 1)
        dir_row.addWidget(browse_out_btn)
        dir_row.addWidget(reset_out_btn)
        ol.addWidget(
            SettingRow(
                "Default save location",
                "Choose a fixed output folder or leave blank to save beside originals.",
                dir_controls,
            )
        )
        ol.addWidget(self._make_divider())

        self.suffix_edit = QLineEdit()
        self.suffix_edit.setFixedWidth(140)
        self.suffix_edit.setPlaceholderText("_smol")
        self.suffix_edit.editingFinished.connect(self._emit_general_update)
        ol.addWidget(
            SettingRow(
                "Filename suffix",
                "Appended to compressed files when using your default presets.",
                self.suffix_edit,
            )
        )
        ol.addWidget(self._make_divider())

        self.replace_original_chk = ToggleSwitch()
        self.replace_original_chk.toggled.connect(self._emit_general_update)
        ol.addWidget(
            SettingRow(
                "Move originals to Trash and replace",
                "Originals stay recoverable in your OS Trash / Recycle Bin (undo with Ctrl+Z).",
                self.replace_original_chk,
            )
        )
        root.addWidget(out_card)

        # Card 3: Recent History
        hist_card = QFrame()
        hist_card.setObjectName("Card")
        hl = QVBoxLayout(hist_card)
        hl.setContentsMargins(18, 16, 18, 16)
        hl.setSpacing(12)

        hist_hdr = QLabel("RECENT COMPRESSION HISTORY")
        hist_hdr.setObjectName("SectionHeading")
        hl.addWidget(hist_hdr)

        self.keep_history_chk = ToggleSwitch()
        self.keep_history_chk.toggled.connect(self._emit_general_update)
        hl.addWidget(
            SettingRow(
                "Keep recent compressions",
                "Show completed compressions in the Home list and tray menu.",
                self.keep_history_chk,
            )
        )
        hl.addWidget(self._make_divider())

        hist_ctrl = QWidget()
        hc_row = QHBoxLayout(hist_ctrl)
        hc_row.setContentsMargins(0, 0, 0, 0)
        hc_row.setSpacing(8)
        self.history_limit_spin = QSpinBox()
        self.history_limit_spin.setRange(10, 500)
        self.history_limit_spin.setSingleStep(10)
        self.history_limit_spin.setValue(100)
        self.history_limit_spin.valueChanged.connect(self._emit_general_update)
        hc_row.addWidget(self.history_limit_spin)

        clear_hist_btn = QPushButton("Clear history")
        clear_hist_btn.clicked.connect(self.results_view.clear)
        hc_row.addWidget(clear_hist_btn)
        hl.addWidget(
            SettingRow(
                "History limit",
                "Maximum items kept in Recent compressions.",
                hist_ctrl,
            )
        )
        root.addWidget(hist_card)

        # Card 4: Watch Folder
        watch_card = QFrame()
        watch_card.setObjectName("Card")
        wl = QVBoxLayout(watch_card)
        wl.setContentsMargins(18, 16, 18, 16)
        wl.setSpacing(12)

        watch_hdr = QLabel("WATCH DROPZONE FOLDER")
        watch_hdr.setObjectName("SectionHeading")
        wl.addWidget(watch_hdr)

        self.watch_folder_chk = ToggleSwitch()
        self.watch_folder_chk.toggled.connect(self._emit_general_update)
        wl.addWidget(
            SettingRow(
                "Auto-compress files dropped in watch folder",
                "Files placed in the selected folder are compressed automatically.",
                self.watch_folder_chk,
            )
        )

        watch_ctrl = QWidget()
        wc_row = QHBoxLayout(watch_ctrl)
        wc_row.setContentsMargins(0, 0, 0, 0)
        wc_row.setSpacing(6)
        self.watch_folder_edit = QLineEdit()
        self.watch_folder_edit.setMinimumWidth(220)
        self.watch_folder_edit.setPlaceholderText("Choose a folder to watch…")
        self.watch_folder_edit.editingFinished.connect(self._emit_general_update)
        browse_watch_btn = QPushButton("Browse…")
        browse_watch_btn.clicked.connect(self._browse_watch_folder)
        clear_watch_btn = QPushButton("Clear")
        clear_watch_btn.clicked.connect(self._clear_watch_folder)
        wc_row.addWidget(self.watch_folder_edit, 1)
        wc_row.addWidget(browse_watch_btn)
        wc_row.addWidget(clear_watch_btn)
        wl.addWidget(
            SettingRow(
                "Dropzone folder",
                "Downloads or copies wait until writing completes.",
                watch_ctrl,
            )
        )
        root.addWidget(watch_card)

        # Card 5: Settings Folder
        cfg_card = QFrame()
        cfg_card.setObjectName("Card")
        cl = QVBoxLayout(cfg_card)
        cl.setContentsMargins(18, 14, 18, 14)
        cfg_path = get_default_config_path().parent
        open_cfg_btn = QPushButton("Open")
        open_cfg_btn.clicked.connect(lambda: reveal_in_file_manager(cfg_path))
        cl.addWidget(
            SettingRow(
                "Settings folder",
                str(cfg_path),
                open_cfg_btn,
            )
        )
        root.addWidget(cfg_card)
        root.addStretch(1)

        return self._wrap_scroll(container)

    def _browse_output_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Choose Output Folder")
        if chosen:
            self.output_dir_edit.setText(str(Path(chosen)))
            self._emit_general_update()

    def _clear_output_dir(self) -> None:
        self.output_dir_edit.setText("")
        self._emit_general_update()

    def _browse_watch_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Choose Watch Folder",
            self.watch_folder_edit.text() or str(Path.home()),
        )
        if chosen:
            self.watch_folder_edit.setText(str(Path(chosen)))
            self._emit_general_update()

    def _clear_watch_folder(self) -> None:
        self.watch_folder_edit.setText("")
        self._emit_general_update()

    def _build_preset_card(
        self,
        heading: str,
        include_metadata: bool = False,
        status_note: Optional[str] = None,
    ) -> Tuple[QFrame, _PresetCategoryControls]:
        card = QFrame()
        card.setObjectName("Card")
        form = QFormLayout(card)
        form.setContentsMargins(20, 18, 20, 18)
        form.setSpacing(12)

        hdr = QLabel(heading)
        hdr.setObjectName("SectionHeading")
        form.addRow(hdr)

        status_note_lbl: Optional[QLabel] = None
        if status_note:
            status_note_lbl = QLabel(status_note)
            status_note_lbl.setObjectName("SubtitleLabel")
            status_note_lbl.setWordWrap(True)
            form.addRow(status_note_lbl)

        mode_combo = QComboBox()
        mode_combo.addItem("Target max file size", "target_size")
        mode_combo.addItem("Smallest reasonable size", "smallest")
        mode_combo.currentIndexChanged.connect(self._emit_presets_update)
        form.addRow("Default mode:", mode_combo)

        preset_combo = QComboBox()
        for label, _ in TARGET_PRESETS:
            preset_combo.addItem(label)
        preset_combo.addItem("Custom")
        preset_combo.currentIndexChanged.connect(self._emit_presets_update)
        form.addRow("Target preset:", preset_combo)

        plat_combo = QComboBox()
        plat_combo.addItem("Platform quick limits…", None)
        for _p_id, p_label, p_bytes in PLATFORM_QUICK_LIMITS:
            plat_combo.addItem(p_label, (p_label, p_bytes))

        custom_row = QHBoxLayout()
        custom_spin = QDoubleSpinBox()
        custom_spin.setRange(1.0, 100000.0)
        custom_spin.setDecimals(1)
        custom_spin.valueChanged.connect(self._emit_presets_update)
        custom_unit = QComboBox()
        custom_unit.addItems(["KB", "MB"])
        custom_unit.currentIndexChanged.connect(self._emit_presets_update)
        custom_row.addWidget(custom_spin, 1)
        custom_row.addWidget(custom_unit)

        def _on_plat_changed() -> None:
            data = plat_combo.currentData()
            if not data:
                return
            _, p_bytes = data
            self._syncing_ui = True
            try:
                mode_combo.setCurrentIndex(0)
                custom_idx = preset_combo.findText("Custom")
                if custom_idx >= 0:
                    preset_combo.setCurrentIndex(custom_idx)
                if p_bytes >= MB_BYTES:
                    custom_unit.setCurrentText("MB")
                    custom_spin.setValue(round(p_bytes / float(MB_BYTES), 1))
                else:
                    custom_unit.setCurrentText("KB")
                    custom_spin.setValue(round(p_bytes / float(KB_BYTES), 1))
            finally:
                self._syncing_ui = False
            self._emit_presets_update()

        plat_combo.currentIndexChanged.connect(_on_plat_changed)
        form.addRow("Quick ceiling:", plat_combo)
        form.addRow("Custom size:", custom_row)

        quality_combo = QComboBox()
        quality_combo.addItem("High readability", "high_readability")
        quality_combo.addItem("Balanced (recommended)", "balanced")
        quality_combo.addItem("Max compact", "max_compact")
        quality_combo.currentIndexChanged.connect(self._emit_presets_update)
        form.addRow("Quality profile:", quality_combo)

        metadata_chk: Optional[ToggleSwitch] = None
        if include_metadata:
            metadata_chk = ToggleSwitch()
            metadata_chk.toggled.connect(self._emit_presets_update)
            form.addRow(
                SettingRow(
                    "Preserve EXIF metadata",
                    "Keeps camera tags when possible (slightly larger file size).",
                    metadata_chk,
                )
            )

        controls = _PresetCategoryControls(
            mode_combo=mode_combo,
            preset_combo=preset_combo,
            custom_spin=custom_spin,
            custom_unit=custom_unit,
            quality_combo=quality_combo,
            metadata_chk=metadata_chk,
            status_note_lbl=status_note_lbl,
        )
        return card, controls

    def _build_presets_page(self) -> QWidget:
        container = QWidget()
        root = QVBoxLayout(container)
        root.setContentsMargins(0, 4, 4, 0)
        root.setSpacing(14)

        intro = QLabel(
            "Default ceilings used when dropping onto the Home zone or Watch folder. "
            "Dropping onto a radial donut petal always overrides these for that drop."
        )
        intro.setObjectName("SubtitleLabel")
        intro.setWordWrap(True)
        root.addWidget(intro)

        # Clean segmented selector bar
        seg_row = QHBoxLayout()
        seg_row.setSpacing(8)
        self._preset_tab_group = QButtonGroup(self)
        self._preset_tab_group.setExclusive(True)
        self._preset_stack = AnimatedStackedWidget()

        img_card, img_ctrl = self._build_preset_card(
            "IMAGES (JPG, PNG, WEBP, AVIF, GIF, TIFF)",
            include_metadata=True,
        )
        self.img_mode_combo = img_ctrl.mode_combo
        self.img_preset_combo = img_ctrl.preset_combo
        self.img_custom_spin = img_ctrl.custom_spin
        self.img_custom_unit = img_ctrl.custom_unit
        self.img_quality_combo = img_ctrl.quality_combo
        self.img_metadata_chk = img_ctrl.metadata_chk  # type: ignore[assignment]

        gs_path, gs_ver = get_ghostscript_info()
        gs_note = (
            f"Ghostscript ready ({gs_ver or 'detected'})"
            if gs_path
            else "Ghostscript not detected — install Ghostscript to enable PDF compression."
        )
        pdf_card, pdf_ctrl = self._build_preset_card("PDF DOCUMENTS (GHOSTSCRIPT)", status_note=gs_note)
        self.pdf_mode_combo = pdf_ctrl.mode_combo
        self.pdf_preset_combo = pdf_ctrl.preset_combo
        self.pdf_custom_spin = pdf_ctrl.custom_spin
        self.pdf_custom_unit = pdf_ctrl.custom_unit
        self.pdf_quality_combo = pdf_ctrl.quality_combo
        self.pdf_status_note = pdf_ctrl.status_note_lbl

        doc_card, doc_ctrl = self._build_preset_card(
            "OFFICE DOCS, EPUB, SVG & ZIP",
            status_note="Optimizes embedded images inside DOCX/PPTX/XLSX/ODT/EPUB and repacks ZIP losslessly.",
        )
        self.doc_mode_combo = doc_ctrl.mode_combo
        self.doc_preset_combo = doc_ctrl.preset_combo
        self.doc_custom_spin = doc_ctrl.custom_spin
        self.doc_custom_unit = doc_ctrl.custom_unit
        self.doc_quality_combo = doc_ctrl.quality_combo

        ff_path, ff_ver = get_ffmpeg_info()
        ff_note = (
            f"FFmpeg ready ({ff_ver or 'detected'})"
            if ff_path
            else "FFmpeg not detected — install FFmpeg to compress MP4, MOV, MKV, WEBM, MP3, M4A, OGG, and OPUS."
        )
        media_card, media_ctrl = self._build_preset_card("AUDIO & VIDEO (FFMPEG)", status_note=ff_note)
        self.media_mode_combo = media_ctrl.mode_combo
        self.media_preset_combo = media_ctrl.preset_combo
        self.media_custom_spin = media_ctrl.custom_spin
        self.media_custom_unit = media_ctrl.custom_unit
        self.media_quality_combo = media_ctrl.quality_combo
        self.media_status_note = media_ctrl.status_note_lbl

        for idx, (tab_title, card) in enumerate(
            (
                ("Images", img_card),
                ("PDFs", pdf_card),
                ("Docs && ZIP", doc_card),
                ("Audio && Video", media_card),
            )
        ):
            btn = QPushButton(tab_title)
            btn.setObjectName("SegmentedButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, i=idx: self._select_preset_tab(i))
            self._preset_tab_group.addButton(btn, idx)
            self._preset_tab_buttons.append(btn)
            seg_row.addWidget(btn)
            self._preset_stack.addWidget(card)
        seg_row.addStretch(1)
        root.addLayout(seg_row)
        root.addWidget(self._preset_stack)

        self._select_preset_tab(0)
        root.addStretch(1)
        return self._wrap_scroll(container)

    def _select_preset_tab(self, idx: int) -> None:
        safe = max(0, min(self._preset_stack.count() - 1, idx))
        self._preset_stack.switch_to(safe)
        if 0 <= safe < len(self._preset_tab_buttons):
            self._preset_tab_buttons[safe].setChecked(True)

    def _build_trigger_page(self) -> QWidget:
        container = QWidget()
        root = QVBoxLayout(container)
        root.setContentsMargins(0, 4, 4, 0)
        root.setSpacing(14)

        # Card 1: Summon Gesture & Anti-Lasso Dwell
        trig_card = QFrame()
        trig_card.setObjectName("Card")
        tl = QVBoxLayout(trig_card)
        tl.setContentsMargins(18, 16, 18, 16)
        tl.setSpacing(12)

        hdr = QLabel("SUMMON GESTURE & DWELL GUARD")
        hdr.setObjectName("SectionHeading")
        tl.addWidget(hdr)

        # Visual key chips row + fallback combo
        key_chips_widget = QWidget()
        kc_row = QHBoxLayout(key_chips_widget)
        kc_row.setContentsMargins(0, 0, 0, 0)
        kc_row.setSpacing(6)
        self._trigger_key_group = QButtonGroup(self)
        self._trigger_key_group.setExclusive(True)
        for key_id in TRIGGER_KEYS:
            chip = QPushButton(format_trigger_key_label(key_id))
            chip.setObjectName("ChipButton")
            chip.setCheckable(True)
            chip.setCursor(Qt.PointingHandCursor)
            chip.clicked.connect(lambda _c=False, k=key_id: self._on_trigger_chip_clicked(k))
            self._trigger_key_group.addButton(chip)
            self._trigger_key_chips[key_id] = chip
            kc_row.addWidget(chip)

        self.trigger_combo = QComboBox()
        for key in TRIGGER_KEYS:
            self.trigger_combo.addItem(format_trigger_key_label(key), key)
        self.trigger_combo.currentIndexChanged.connect(self._on_trigger_combo_changed)
        kc_row.addWidget(self.trigger_combo)

        tl.addWidget(
            SettingRow(
                "Trigger modifier key",
                "Hold this key while dragging a file to summon the donut at your cursor.",
                key_chips_widget,
            )
        )

        self.trigger_conflict_hint = QLabel("")
        self.trigger_conflict_hint.setObjectName("SubtitleLabel")
        self.trigger_conflict_hint.setWordWrap(True)
        tl.addWidget(self.trigger_conflict_hint)
        tl.addWidget(self._make_divider())

        dwell_ctrl = QWidget()
        dc_row = QHBoxLayout(dwell_ctrl)
        dc_row.setContentsMargins(0, 0, 0, 0)
        dc_row.setSpacing(8)
        self.dwell_spin = QSpinBox()
        self.dwell_spin.setRange(100, 2000)
        self.dwell_spin.setSingleStep(50)
        self.dwell_spin.setSuffix(" ms")
        self.dwell_spin.valueChanged.connect(self._emit_behavior_update)
        dc_row.addWidget(self.dwell_spin)
        tl.addWidget(
            SettingRow(
                "Hold-dwell guard",
                "Minimum drag hold before summoning so normal selection lassos never trigger.",
                dwell_ctrl,
            )
        )
        tl.addWidget(self._make_divider())

        hook_ctrl = QWidget()
        hc_row = QHBoxLayout(hook_ctrl)
        hc_row.setContentsMargins(0, 0, 0, 0)
        hc_row.setSpacing(8)
        self.hooks_status_lbl = QLabel("Global input detection is running.")
        self.hooks_status_lbl.setObjectName("SubtitleLabel")
        retry_btn = QPushButton("Retry Hooks")
        retry_btn.setCursor(Qt.PointingHandCursor)
        retry_btn.clicked.connect(self.retry_hooks_requested.emit)
        hc_row.addWidget(retry_btn)
        tl.addWidget(
            SettingRow(
                "Global drag detection",
                "",
                hook_ctrl,
            )
        )
        tl.addWidget(self.hooks_status_lbl)
        root.addWidget(trig_card)

        # Card 2: Donut Size & Live Wing Preview
        look_card = QFrame()
        look_card.setObjectName("Card")
        ll = QVBoxLayout(look_card)
        ll.setContentsMargins(18, 16, 18, 16)
        ll.setSpacing(12)

        look_hdr = QLabel("DONUT SIZE & PLACEMENT")
        look_hdr.setObjectName("SectionHeading")
        ll.addWidget(look_hdr)

        size_row = QHBoxLayout()
        size_row.setSpacing(10)
        min_pct = int(round(MIN_DONUT_SCALE * 100))
        max_pct = int(round(MAX_DONUT_SCALE * 100))

        self.donut_size_slider = QSlider(Qt.Horizontal)
        self.donut_size_slider.setRange(min_pct, max_pct)
        self.donut_size_slider.setSingleStep(5)
        self.donut_size_slider.setPageStep(10)
        self.donut_size_slider.setValue(int(round(DEFAULT_DONUT_SCALE * 100)))
        size_row.addWidget(self.donut_size_slider, 1)

        self.donut_size_spin = QSpinBox()
        self.donut_size_spin.setRange(min_pct, max_pct)
        self.donut_size_spin.setSingleStep(5)
        self.donut_size_spin.setSuffix("%")
        self.donut_size_spin.setValue(int(round(DEFAULT_DONUT_SCALE * 100)))
        size_row.addWidget(self.donut_size_spin)

        reset_size_btn = QPushButton("Reset")
        reset_size_btn.clicked.connect(lambda: self.donut_size_spin.setValue(100))
        size_row.addWidget(reset_size_btn)
        ll.addLayout(size_row)

        self.donut_size_slider.valueChanged.connect(self._on_donut_slider_moved)
        self.donut_size_spin.valueChanged.connect(self._on_donut_spin_changed)

        preview_row = QHBoxLayout()
        preview_row.setSpacing(12)
        self.folded_preview = DonutPreviewCanvas(expanded=False, size_scale=1.0)
        self.folded_preview.setMinimumHeight(210)
        self.expanded_preview = DonutPreviewCanvas(expanded=True, size_scale=1.0)
        self.expanded_preview.setMinimumHeight(210)
        preview_row.addWidget(self.folded_preview, 2)
        preview_row.addWidget(self.expanded_preview, 3)
        ll.addLayout(preview_row)

        ll.addWidget(self._make_divider())

        pos_ctrl = QWidget()
        pc_row = QHBoxLayout(pos_ctrl)
        pc_row.setContentsMargins(0, 0, 0, 0)
        pc_row.setSpacing(8)
        self.placed_pos_lbl = QLabel("Spawns at cursor")
        self.placed_pos_lbl.setObjectName("SubtitleLabel")
        pc_row.addWidget(self.placed_pos_lbl)
        self.reset_pos_btn = QPushButton("Reset Position")
        self.reset_pos_btn.clicked.connect(self.reset_donut_position_requested.emit)
        pc_row.addWidget(self.reset_pos_btn)
        ll.addWidget(
            SettingRow(
                "Pinned placement",
                "Drag past the donut action wings to pin SMOL anywhere on screen.",
                pos_ctrl,
            )
        )
        root.addWidget(look_card)

        # Card 3: Shortcuts Reference
        sc_card = QFrame()
        sc_card.setObjectName("Card")
        sl = QVBoxLayout(sc_card)
        sl.setContentsMargins(18, 16, 18, 16)
        sl.setSpacing(8)
        sc_hdr = QLabel("KEYBOARD & DROP MODIFIERS")
        sc_hdr.setObjectName("SectionHeading")
        sl.addWidget(sc_hdr)
        for keys, action_desc in (
            ("Ctrl + Shift + S", "Summon or hide the floating donut manually"),
            ("Ctrl + Shift + V", "Compress image currently on the clipboard"),
            ("Ctrl + Z", "Undo the last Trash-backed original replacement"),
            ("Hold Shift on drop", "Copy compressed output directly to clipboard"),
            ("Hold Alt on drop", "Safely move original to Trash and replace in-place"),
        ):
            r = QHBoxLayout()
            k_lbl = QLabel(keys)
            k_lbl.setStyleSheet("font-weight: 600;")
            k_lbl.setMinimumWidth(160)
            d_lbl = QLabel(action_desc)
            d_lbl.setObjectName("SubtitleLabel")
            r.addWidget(k_lbl)
            r.addWidget(d_lbl, 1)
            sl.addLayout(r)
        root.addWidget(sc_card)
        root.addStretch(1)

        self._update_trigger_hint()
        return self._wrap_scroll(container)

    def _on_trigger_chip_clicked(self, key_id: str) -> None:
        idx = self.trigger_combo.findData(key_id)
        if idx >= 0:
            self.trigger_combo.setCurrentIndex(idx)

    def _on_trigger_combo_changed(self) -> None:
        key = str(self.trigger_combo.currentData() or "ctrl")
        for k_id, btn in self._trigger_key_chips.items():
            btn.blockSignals(True)
            btn.setChecked(k_id == key)
            btn.blockSignals(False)
        self._update_trigger_hint()
        self._emit_behavior_update()

    def _update_trigger_hint(self) -> None:
        key = str(self.trigger_combo.currentData() or "ctrl")
        hints = {
            "ctrl": "Ctrl works smoothly across Linux & Windows; the 300 ms dwell prevents lasso conflicts.",
            "alt": "Alt avoids file manager selection-lasso shortcuts on Linux and Windows.",
            "shift": "Shift is also used for range selection — hold steadily until the donut appears.",
            "super": "Hold Super / Win while dragging to avoid tapping the Start / Overview menu.",
        }
        self.trigger_conflict_hint.setText(hints.get(key, "Custom trigger key configured."))

    def _on_donut_slider_moved(self, pct: int) -> None:
        if self.donut_size_spin.value() != pct:
            self.donut_size_spin.blockSignals(True)
            self.donut_size_spin.setValue(pct)
            self.donut_size_spin.blockSignals(False)
        scale = round(float(pct) / 100.0, 2)
        self.folded_preview.set_size_scale(scale)
        self.expanded_preview.set_size_scale(scale)
        if hasattr(self, "theme_preview_donut"):
            self.theme_preview_donut.set_size_scale(scale)
        self._emit_behavior_update()

    def _on_donut_spin_changed(self, pct: int) -> None:
        if self.donut_size_slider.value() != pct:
            self.donut_size_slider.blockSignals(True)
            self.donut_size_slider.setValue(pct)
            self.donut_size_slider.blockSignals(False)
        scale = round(float(pct) / 100.0, 2)
        self.folded_preview.set_size_scale(scale)
        self.expanded_preview.set_size_scale(scale)
        if hasattr(self, "theme_preview_donut"):
            self.theme_preview_donut.set_size_scale(scale)
        self._emit_behavior_update()

    def _build_theme_page(self) -> QWidget:
        container = QWidget()
        root = QHBoxLayout(container)
        root.setContentsMargins(0, 4, 4, 0)
        root.setSpacing(16)

        # Left column: Appearance, Accent, Reduce Animations
        left_col = QVBoxLayout()
        left_col.setSpacing(14)

        app_card = QFrame()
        app_card.setObjectName("Card")
        al = QVBoxLayout(app_card)
        al.setContentsMargins(18, 16, 18, 16)
        al.setSpacing(12)

        app_hdr = QLabel("APPEARANCE")
        app_hdr.setObjectName("SectionHeading")
        al.addWidget(app_hdr)

        self.theme_combo = QComboBox()
        self.theme_combo.addItem("System (Auto)", "auto")
        self.theme_combo.addItem("Dark", "dark")
        self.theme_combo.addItem("Light", "light")
        self.theme_combo.currentIndexChanged.connect(self._on_theme_combo_changed)
        al.addWidget(self.theme_combo)

        mode_row = QHBoxLayout()
        mode_row.setSpacing(8)
        self._theme_mode_group = QButtonGroup(self)
        self._theme_mode_group.setExclusive(True)
        for mode_label, mode_val in (("System", "auto"), ("Dark", "dark"), ("Light", "light")):
            btn = QPushButton(mode_label)
            btn.setObjectName("SegmentedButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, m=mode_val: self._select_theme_mode(m))
            self._theme_mode_group.addButton(btn)
            self._theme_mode_buttons[mode_val] = btn
            mode_row.addWidget(btn, 1)
        al.addLayout(mode_row)
        left_col.addWidget(app_card)

        acc_card = QFrame()
        acc_card.setObjectName("Card")
        acl = QVBoxLayout(acc_card)
        acl.setContentsMargins(18, 16, 18, 16)
        acl.setSpacing(12)

        acc_hdr = QLabel("ACCENT COLOUR")
        acc_hdr.setObjectName("SectionHeading")
        acl.addWidget(acc_hdr)

        swatch_row = QHBoxLayout()
        swatch_row.setSpacing(10)
        self._swatch_group = QButtonGroup(self)
        self._swatch_group.setExclusive(True)
        for preset_id, label, dark_hex, light_hex in ACCENT_PRESETS:
            sw = AccentSwatchButton(preset_id, label, dark_hex, light_hex)
            sw.clicked.connect(lambda _c=False, hex_val=dark_hex: self._select_accent(hex_val))
            self._swatch_group.addButton(sw)
            self._swatch_buttons[dark_hex.lower()] = sw
            swatch_row.addWidget(sw)
        swatch_row.addStretch(1)
        acl.addLayout(swatch_row)
        left_col.addWidget(acc_card)

        motion_card = QFrame()
        motion_card.setObjectName("Card")
        ml = QVBoxLayout(motion_card)
        ml.setContentsMargins(18, 16, 18, 16)
        self.reduce_animations_chk = ToggleSwitch()
        self.reduce_animations_chk.toggled.connect(self._emit_theme_update)
        ml.addWidget(
            SettingRow(
                "Reduce animations",
                "Turns off page transitions, sidebar slide, and subtle motion effects.",
                self.reduce_animations_chk,
            )
        )
        left_col.addWidget(motion_card)
        left_col.addStretch(1)
        root.addLayout(left_col, 3)

        # Right column: Live Preview Card (matching filee Theme preview)
        right_card = QFrame()
        right_card.setObjectName("Card")
        rl = QVBoxLayout(right_card)
        rl.setContentsMargins(18, 16, 18, 16)
        rl.setSpacing(12)

        prev_hdr = QLabel("PREVIEW")
        prev_hdr.setObjectName("SectionHeading")
        rl.addWidget(prev_hdr)

        self.theme_preview_donut = DonutPreviewCanvas(
            expanded=True,
            size_scale=1.0,
            placement="center",
            wing_kind="size",
        )
        self.theme_preview_donut.setMinimumSize(260, 260)
        rl.addWidget(self.theme_preview_donut, 1)

        prev_btn_row = QHBoxLayout()
        self.theme_summon_btn = QPushButton("Summon Live Donut")
        self.theme_summon_btn.setObjectName("PrimaryButton")
        self.theme_summon_btn.setCursor(Qt.PointingHandCursor)
        self.theme_summon_btn.clicked.connect(self.summon_donut_requested.emit)
        prev_btn_row.addWidget(self.theme_summon_btn, 1)
        rl.addLayout(prev_btn_row)

        root.addWidget(right_card, 2)
        return self._wrap_scroll(container)

    def _select_theme_mode(self, mode: str) -> None:
        idx = self.theme_combo.findData(mode)
        if idx >= 0:
            self.theme_combo.setCurrentIndex(idx)

    def _on_theme_combo_changed(self) -> None:
        mode = str(self.theme_combo.currentData() or "auto")
        for m_val, btn in self._theme_mode_buttons.items():
            btn.blockSignals(True)
            btn.setChecked(m_val == mode)
            btn.blockSignals(False)
        self._emit_theme_update()

    def _select_accent(self, dark_hex: str) -> None:
        norm = normalize_accent_color(dark_hex).lower()
        for key, sw in self._swatch_buttons.items():
            sw.blockSignals(True)
            sw.setChecked(key == norm)
            sw.blockSignals(False)
        self._emit_theme_update()

    def _build_about_page(self) -> QWidget:
        container = QWidget()
        root = QVBoxLayout(container)
        root.setContentsMargins(0, 4, 4, 0)
        root.setSpacing(14)

        about_card = QFrame()
        about_card.setObjectName("Card")
        about_row = QHBoxLayout(about_card)
        about_row.setContentsMargins(20, 18, 20, 18)
        about_row.setSpacing(16)

        self.about_donut_mark = BrandDonutMark(size=54)
        about_row.addWidget(self.about_donut_mark, 0, Qt.AlignTop)

        about_col = QVBoxLayout()
        about_col.setSpacing(6)
        title_line = QHBoxLayout()
        title_line.setSpacing(8)
        name_lbl = QLabel("SMOL")
        name_lbl.setStyleSheet("font-size: 18px; font-weight: 800;")
        title_line.addWidget(name_lbl)
        self.version_pill = QLabel(f"v{__version__}")
        title_line.addWidget(self.version_pill)
        title_line.addStretch(1)
        about_col.addLayout(title_line)

        desc = QLabel(
            "Hold. Drag. Drop. SMOL. A fast, 100% offline desktop file compressor. "
            "Zero cloud uploads, atomic temp-file writes, and originals are never overwritten."
        )
        desc.setWordWrap(True)
        about_col.addWidget(desc)

        owner_lbl = QLabel("Owner: ajaycarlos  ·  buymeacoffee.com/ajaycarlos")
        owner_lbl.setObjectName("SubtitleLabel")
        about_col.addWidget(owner_lbl)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        gh_btn = QPushButton("GitHub Repository")
        gh_btn.setCursor(Qt.PointingHandCursor)
        gh_btn.setToolTip(GITHUB_REPO_URL)
        gh_btn.clicked.connect(lambda _c=False: open_url_external(GITHUB_REPO_URL))
        btn_row.addWidget(gh_btn)

        coffee_btn = QPushButton("Buy Me a Coffee")
        coffee_btn.setCursor(Qt.PointingHandCursor)
        coffee_btn.setToolTip(BUY_ME_A_COFFEE_URL)
        coffee_btn.clicked.connect(lambda _c=False: open_url_external(BUY_ME_A_COFFEE_URL))
        btn_row.addWidget(coffee_btn)

        self.guide_btn = QPushButton("Welcome Guide")
        self.guide_btn.setCursor(Qt.PointingHandCursor)
        self.guide_btn.clicked.connect(self.onboarding_requested.emit)
        btn_row.addWidget(self.guide_btn)
        btn_row.addStretch(1)
        about_col.addLayout(btn_row)

        about_row.addLayout(about_col, 1)
        root.addWidget(about_card)

        engines_card = QFrame()
        engines_card.setObjectName("Card")
        eng_layout = QVBoxLayout(engines_card)
        eng_layout.setContentsMargins(20, 16, 20, 16)
        eng_layout.setSpacing(10)

        eng_hdr_row = QHBoxLayout()
        eng_hdr = QLabel("LOCAL COMPRESSION ENGINES")
        eng_hdr.setObjectName("SectionHeading")
        eng_hdr_row.addWidget(eng_hdr, 1)
        self.recheck_engines_btn = QPushButton("Check again")
        self.recheck_engines_btn.setCursor(Qt.PointingHandCursor)
        eng_hdr_row.addWidget(self.recheck_engines_btn)
        eng_layout.addLayout(eng_hdr_row)

        from smol.ui.engine_health import EngineHealthWidget
        self.about_engine_health = EngineHealthWidget()
        self.about_engine_health.engines_rechecked.connect(self._sync_engine_status_labels)
        self.recheck_engines_btn.clicked.connect(self._on_recheck_engines_clicked)
        eng_layout.addWidget(self.about_engine_health)

        self.about_engine_body = QLabel("")
        self.about_engine_body.setObjectName("SubtitleLabel")
        self.about_engine_body.setWordWrap(True)
        eng_layout.addWidget(self.about_engine_body)

        self.about_engine_feedback = QLabel("")
        self.about_engine_feedback.setObjectName("SubtitleLabel")
        self.about_engine_feedback.setWordWrap(True)
        self.about_engine_feedback.setVisible(False)
        eng_layout.addWidget(self.about_engine_feedback)

        self._sync_engine_status_labels()
        root.addWidget(engines_card)

        platform_card = QFrame()
        platform_card.setObjectName("Card")
        plat_layout = QVBoxLayout(platform_card)
        plat_layout.setContentsMargins(20, 16, 20, 16)
        plat_layout.setSpacing(6)

        plat_hdr = QLabel("CROSS-PLATFORM SUPPORT")
        plat_hdr.setObjectName("SectionHeading")
        plat_layout.addWidget(plat_hdr)

        plat_body = QLabel(
            "• Linux (X11 / Mint / Ubuntu): Full global trigger-key + drag, radial donut, and local engines.\n"
            "• Linux (Wayland): Global key hooks restricted by compositor; Home dropzone & Summon SMOL (Ctrl+Shift+S) supported.\n"
            "• Windows (7 SP1 / 10 / 11): Native Win32 drag detection, tray integration, and per-user Inno Setup / portable builds."
        )
        plat_body.setObjectName("SubtitleLabel")
        plat_body.setWordWrap(True)
        plat_layout.addWidget(plat_body)
        root.addWidget(platform_card)

        # Collapsed-by-default Advanced Maintenance disclosure
        self.advanced_toggle_btn = QPushButton("Advanced Maintenance ▸")
        self.advanced_toggle_btn.setObjectName("NavButton")
        self.advanced_toggle_btn.setCheckable(True)
        self.advanced_toggle_btn.setChecked(False)
        root.addWidget(self.advanced_toggle_btn, 0, Qt.AlignLeft)

        self.advanced_maintenance_card = QFrame()
        self.advanced_maintenance_card.setObjectName("Card")
        self.advanced_maintenance_card.setVisible(False)
        adv_layout = QVBoxLayout(self.advanced_maintenance_card)
        adv_layout.setContentsMargins(20, 16, 20, 16)
        adv_layout.setSpacing(8)

        adv_hdr = QLabel("APPLICATION MAINTENANCE")
        adv_hdr.setObjectName("SectionHeading")
        adv_layout.addWidget(adv_hdr)

        adv_desc = QLabel(
            "Remove SMOL's local configuration, single-instance lock, autostart entry, "
            "desktop shortcuts, and packaged application files from this device."
        )
        adv_desc.setObjectName("SubtitleLabel")
        adv_desc.setWordWrap(True)
        adv_layout.addWidget(adv_desc)

        self.uninstall_btn = QPushButton("Uninstall SMOL…")
        self.uninstall_btn.setObjectName("DangerOutlineButton")
        self.uninstall_btn.clicked.connect(self._prompt_uninstall)
        adv_layout.addWidget(self.uninstall_btn, 0, Qt.AlignLeft)

        self.advanced_toggle_btn.toggled.connect(self._on_advanced_maintenance_toggled)
        root.addWidget(self.advanced_maintenance_card)
        root.addStretch(1)
        return self._wrap_scroll(container)

    def _on_advanced_maintenance_toggled(self, expanded: bool) -> None:
        self.advanced_maintenance_card.setVisible(bool(expanded))
        self.advanced_toggle_btn.setText(
            "Advanced Maintenance ▾" if expanded else "Advanced Maintenance ▸"
        )

    def _sync_engine_status_labels(self) -> Tuple[Optional[Path], Optional[Path]]:
        """Re-probe local engines and synchronize About & Presets engine status text."""
        gs_path, gs_ver = get_ghostscript_info()
        ff_path, ff_ver = get_ffmpeg_info()

        gs_status = (
            f"Ready ({gs_ver or 'detected'})"
            if gs_path
            else "Not detected (install Ghostscript for PDF compression)"
        )
        ff_status = (
            f"Ready ({ff_ver or 'detected'})"
            if ff_path
            else "Not detected (install FFmpeg for audio/video compression)"
        )
        self.about_engine_body.setText(
            f"• Images (Pillow): Ready — JPG, JPEG, PNG, WEBP, AVIF, GIF, TIFF\n"
            f"• PDFs (Ghostscript): {gs_status}\n"
            "• Documents & Archives (Built-in): Ready — DOCX, PPTX, XLSX, ODT, ODS, ODP, EPUB, SVG, ZIP\n"
            f"• Audio & Video (FFmpeg): {ff_status}"
        )

        if getattr(self, "pdf_status_note", None) is not None:
            self.pdf_status_note.setText(  # type: ignore[union-attr]
                f"Ghostscript ready ({gs_ver or 'detected'})"
                if gs_path
                else "Ghostscript not detected — install Ghostscript to enable PDF compression."
            )
        if getattr(self, "media_status_note", None) is not None:
            self.media_status_note.setText(  # type: ignore[union-attr]
                f"FFmpeg ready ({ff_ver or 'detected'})"
                if ff_path
                else "FFmpeg not detected — install FFmpeg to compress MP4, MOV, MKV, WEBM, MP3, M4A, OGG, and OPUS."
            )
        return gs_path, ff_path

    def refresh_engine_statuses(self) -> List[str]:
        """Re-run engine detection, update UI badges & labels, and return missing engine names."""
        gs_ready, ff_ready = self.about_engine_health.refresh()
        self._sync_engine_status_labels()
        missing: List[str] = []
        if not gs_ready:
            missing.append("Ghostscript")
        if not ff_ready:
            missing.append("FFmpeg")
        p = self._palette
        if not missing:
            self.about_engine_feedback.setText("All local compression engines are detected and ready.")
            self.about_engine_feedback.setStyleSheet(
                f"color: {p.success}; font-size: 12px; font-weight: 600;"
            )
            self.about_engine_feedback.setVisible(True)
        else:
            self.about_engine_feedback.setText(
                f"Missing local engine(s): {', '.join(missing)}. Click an Install pill or follow the prompt to install."
            )
            self.about_engine_feedback.setStyleSheet(
                f"color: {p.warning}; font-size: 12px; font-weight: 600;"
            )
            self.about_engine_feedback.setVisible(True)
        return missing

    def _on_recheck_engines_clicked(self) -> None:
        """Re-run engine checks and prompt the user with install guidance if any engine is missing."""
        missing = self.refresh_engine_statuses()
        if missing:
            from smol.ui.engine_health import EngineQuickFixDialog

            title_name = " & ".join(missing)
            dlg = EngineQuickFixDialog(
                title_name,
                palette=self._palette,
                parent=self,
                missing_engines=missing,
            )
            dlg.exec_()
            self.refresh_engine_statuses()

    def _build_uninstall_dialog(self, plan: Any) -> QDialog:
        """Build the Uninstall SMOL confirmation dialog with a high-contrast checkmark checkbox."""
        dlg = QDialog(self)
        dlg.setWindowTitle("Uninstall SMOL")
        dlg.setMinimumWidth(440)

        layout = QVBoxLayout(dlg)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)

        title = QLabel("Uninstall SMOL from this computer?")
        title.setStyleSheet("font-weight: 700; font-size: 14px;")
        layout.addWidget(title)

        details_lines = [
            f"• Lock & temp files: {plan.lock_file}",
            f"• Config folder: {plan.config_dir}",
        ]
        if plan.autostart_files or plan.windows_run_key_present:
            details_lines.append("• Autostart / login startup entries")
        if plan.shortcut_files:
            details_lines.append(f"• {len(plan.shortcut_files)} desktop/menu shortcut(s)")
        if plan.user_bundle_dirs:
            details_lines.append(
                f"• Application files: {', '.join(str(p) for p in plan.user_bundle_dirs)}"
            )
        for note in plan.manual_notes:
            details_lines.append(f"• Note: {note}")

        details = QLabel("\n".join(details_lines))
        details.setObjectName("SubtitleLabel")
        details.setWordWrap(True)
        layout.addWidget(details)

        remove_cfg_cb = CheckmarkCheckBox(
            "Also remove saved preferences and config.json",
            palette=self._palette,
            parent=dlg,
        )
        remove_cfg_cb.setChecked(True)
        layout.addWidget(remove_cfg_cb)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setDefault(True)
        cancel_btn.clicked.connect(dlg.reject)
        confirm_btn = QPushButton("Uninstall SMOL")
        confirm_btn.setObjectName("DangerSolidButton")
        confirm_btn.clicked.connect(dlg.accept)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(confirm_btn)
        layout.addLayout(btn_row)

        dlg.remove_cfg_cb = remove_cfg_cb  # type: ignore[attr-defined]
        return dlg

    def _prompt_uninstall(self) -> None:
        from smol.utils.uninstaller import collect_uninstall_targets

        plan = collect_uninstall_targets()
        dlg = self._build_uninstall_dialog(plan)
        if dlg.exec_() == QDialog.Accepted:
            self.uninstall_requested.emit(dlg.remove_cfg_cb.isChecked())  # type: ignore[attr-defined]

    def toggle_sidebar(self) -> None:
        """Collapse or expand the left navigation sidebar smoothly."""
        self.set_sidebar_collapsed(not self._sidebar_collapsed, persist=True)

    def set_sidebar_collapsed(self, collapsed: bool, persist: bool = False) -> None:
        collapsed = bool(collapsed)
        if collapsed == self._sidebar_collapsed and self.sidebar.minimumWidth() in (
            self._SIDEBAR_COLLAPSED_W,
            self._SIDEBAR_EXPANDED_W,
        ):
            return
        self._sidebar_collapsed = collapsed

        target_w = self._SIDEBAR_COLLAPSED_W if collapsed else self._SIDEBAR_EXPANDED_W
        self.brand_text_widget.setVisible(not collapsed)
        self.footer_links_widget.setVisible(not collapsed)
        self.sidebar_version_lbl.setVisible(not collapsed)

        for idx, btn in enumerate(self._nav_buttons):
            btn.setText("" if collapsed else self._nav_labels[idx])

        if self._sidebar_anim is not None:
            self._sidebar_anim.stop()

        if self._reduce_animations or not self.isVisible():
            self.sidebar.setMinimumWidth(target_w)
            self.sidebar.setMaximumWidth(target_w)
        else:
            start_w = self.sidebar.width()
            anim = QPropertyAnimation(self.sidebar, b"minimumWidth", self)
            anim.setDuration(170)
            anim.setStartValue(start_w)
            anim.setEndValue(target_w)
            anim.setEasingCurve(QEasingCurve.OutCubic)
            anim.valueChanged.connect(lambda val: self.sidebar.setMaximumWidth(int(val)))
            anim.finished.connect(
                lambda: (
                    self.sidebar.setMinimumWidth(target_w),
                    self.sidebar.setMaximumWidth(target_w),
                )
            )
            self._sidebar_anim = anim
            anim.start()

        if persist and not self._syncing_ui and self._current_config:
            cfg = deepcopy(self._current_config)
            cfg["sidebar_collapsed"] = collapsed
            self.config_updated.emit(cfg)

    def _select_nav_index(self, idx: int) -> None:
        safe_idx = max(0, min(len(self._NAV_ITEMS) - 1, int(idx)))
        self.stack.switch_to(safe_idx)
        title, _icon, default_sub = self._NAV_ITEMS[safe_idx]
        self.page_title_lbl.setText(title.replace("&&", "&"))
        if safe_idx == 0 and self._current_config:
            key_label = format_trigger_key_label(str(self._current_config.get("trigger_key", "ctrl")))
            dwell = int(self._current_config.get("dwell_ms", DEFAULT_DWELL_MS))
            self.tagline_lbl.setText(f"Hold {key_label} + Drag file ({dwell} ms) → Drop into donut")
        else:
            self.tagline_lbl.setText(default_sub)
        if 0 <= safe_idx < len(self._nav_buttons):
            self._nav_buttons[safe_idx].setChecked(True)

    @staticmethod
    def _collect_media_section(
        base_section: Dict[str, Any],
        mode_combo: QComboBox,
        preset_combo: QComboBox,
        custom_spin: QDoubleSpinBox,
        custom_unit: QComboBox,
        quality_combo: QComboBox,
        metadata_chk: Optional[ToggleSwitch] = None,
    ) -> Dict[str, Any]:
        sec = dict(base_section)
        sec["mode"] = str(mode_combo.currentData() or "target_size")
        sec["preset"] = preset_combo.currentText()
        sec["custom_value"] = float(custom_spin.value())
        sec["custom_unit"] = custom_unit.currentText()
        sec["quality_preference"] = str(quality_combo.currentData() or "balanced")
        if metadata_chk is not None:
            sec["preserve_metadata"] = metadata_chk.isChecked()
        sec["target_bytes"] = compute_target_bytes(
            sec["preset"], sec["custom_value"], sec["custom_unit"]
        )
        return sec

    def _emit_general_update(self) -> None:
        if self._syncing_ui:
            return
        cfg = deepcopy(self._current_config) if self._current_config else {}
        cfg["launch_on_login"] = self.launch_login_switch.isChecked()
        cfg["close_behavior"] = str(self.close_behavior_combo.currentData() or "ask")
        cfg["show_notifications"] = self.notifications_chk.isChecked()
        cfg["enable_sounds"] = self.sounds_chk.isChecked()
        cfg["output_directory"] = self.output_dir_edit.text().strip()
        cfg["output_suffix"] = self.suffix_edit.text().strip() or "_smol"
        cfg["safe_replace_original"] = self.replace_original_chk.isChecked()
        cfg["keep_history"] = self.keep_history_chk.isChecked()
        cfg["history_limit"] = int(self.history_limit_spin.value())
        cfg["watch_folder_enabled"] = self.watch_folder_chk.isChecked()
        cfg["watch_folder_path"] = self.watch_folder_edit.text().strip()
        self.config_updated.emit(cfg)

    def _emit_presets_update(self) -> None:
        if self._syncing_ui:
            return
        cfg = deepcopy(self._current_config) if self._current_config else {}
        cfg["image"] = self._collect_media_section(
            cfg.get("image", {}),
            self.img_mode_combo,
            self.img_preset_combo,
            self.img_custom_spin,
            self.img_custom_unit,
            self.img_quality_combo,
            metadata_chk=self.img_metadata_chk,
        )
        cfg["pdf"] = self._collect_media_section(
            cfg.get("pdf", {}),
            self.pdf_mode_combo,
            self.pdf_preset_combo,
            self.pdf_custom_spin,
            self.pdf_custom_unit,
            self.pdf_quality_combo,
        )
        cfg["document"] = self._collect_media_section(
            cfg.get("document", {}),
            self.doc_mode_combo,
            self.doc_preset_combo,
            self.doc_custom_spin,
            self.doc_custom_unit,
            self.doc_quality_combo,
        )
        cfg["media"] = self._collect_media_section(
            cfg.get("media", {}),
            self.media_mode_combo,
            self.media_preset_combo,
            self.media_custom_spin,
            self.media_custom_unit,
            self.media_quality_combo,
        )
        self.config_updated.emit(cfg)

    def _emit_behavior_update(self) -> None:
        if self._syncing_ui:
            return
        cfg = deepcopy(self._current_config) if self._current_config else {}
        cfg["trigger_key"] = str(self.trigger_combo.currentData() or "ctrl")
        cfg["dwell_ms"] = int(self.dwell_spin.value())
        cfg["donut_scale"] = round(float(self.donut_size_spin.value()) / 100.0, 2)
        self.config_updated.emit(cfg)

    def _emit_theme_update(self) -> None:
        if self._syncing_ui:
            return
        cfg = deepcopy(self._current_config) if self._current_config else {}
        cfg["theme"] = str(self.theme_combo.currentData() or "auto")
        selected_accent = "#6366f1"
        for key, sw in self._swatch_buttons.items():
            if sw.isChecked():
                selected_accent = key
                break
        cfg["accent_color"] = selected_accent
        cfg["reduce_animations"] = self.reduce_animations_chk.isChecked()
        self.config_updated.emit(cfg)

    def _sync_media_controls(
        self,
        section: Dict[str, Any],
        default_preset: str,
        default_val: float,
        mode_combo: QComboBox,
        preset_combo: QComboBox,
        custom_spin: QDoubleSpinBox,
        custom_unit: QComboBox,
        quality_combo: QComboBox,
        metadata_chk: Optional[ToggleSwitch] = None,
    ) -> None:
        self._set_combo_by_data(mode_combo, section.get("mode", "target_size"))
        preset_combo.setCurrentText(str(section.get("preset", default_preset)))
        custom_spin.setValue(float(section.get("custom_value", default_val)))
        custom_unit.setCurrentText(str(section.get("custom_unit", "KB")))
        self._set_combo_by_data(quality_combo, section.get("quality_preference", "balanced"))
        if metadata_chk is not None:
            metadata_chk.setChecked(bool(section.get("preserve_metadata", False)))

    def update_config_summary(self, config: Dict[str, Any]) -> None:
        self._current_config = deepcopy(config)
        self._syncing_ui = True
        try:
            key_str = normalize_trigger_key(str(config.get("trigger_key", "ctrl")))
            key_label = format_trigger_key_label(key_str)
            dwell = int(config.get("dwell_ms", DEFAULT_DWELL_MS))
            self.home_drop_card.set_trigger_hint(key_label)
            if self.stack.currentIndex() == 0:
                self.tagline_lbl.setText(f"Hold {key_label} + Drag file ({dwell} ms) → Drop into donut")

            pos = config.get("donut_position")
            if isinstance(pos, (list, tuple)) and len(pos) == 2:
                pos_text = f"Pinned at ({pos[0]}, {pos[1]})"
                self.reset_pos_btn.setEnabled(True)
            else:
                pos_text = "Spawns at cursor"
                self.reset_pos_btn.setEnabled(False)
            self.placed_pos_lbl.setText(pos_text)

            donut_scale = float(config.get("donut_scale", DEFAULT_DONUT_SCALE))
            donut_pct = int(round(donut_scale * 100))
            self.donut_size_spin.setValue(donut_pct)
            self.donut_size_slider.setValue(donut_pct)
            self.folded_preview.set_size_scale(donut_scale)
            self.expanded_preview.set_size_scale(donut_scale)
            self.theme_preview_donut.set_size_scale(donut_scale)

            # General controls
            self.launch_login_switch.setChecked(bool(config.get("launch_on_login", False)))
            self._set_combo_by_data(
                self.close_behavior_combo, str(config.get("close_behavior", "ask"))
            )
            self.notifications_chk.setChecked(bool(config.get("show_notifications", True)))
            self.sounds_chk.setChecked(bool(config.get("enable_sounds", True)))
            self.output_dir_edit.setText(str(config.get("output_directory", "")))
            self.suffix_edit.setText(str(config.get("output_suffix", "_smol")))
            self.replace_original_chk.setChecked(bool(config.get("safe_replace_original", False)))
            keep_hist = bool(config.get("keep_history", True))
            hist_limit = int(config.get("history_limit", 100))
            self.keep_history_chk.setChecked(keep_hist)
            self.history_limit_spin.setValue(hist_limit)
            self.results_view.set_history_policy(keep_hist, hist_limit)
            self.watch_folder_chk.setChecked(bool(config.get("watch_folder_enabled", False)))
            self.watch_folder_edit.setText(str(config.get("watch_folder_path", "")))

            # Presets controls
            self._sync_media_controls(
                config.get("image", {}),
                "200 KB",
                200.0,
                self.img_mode_combo,
                self.img_preset_combo,
                self.img_custom_spin,
                self.img_custom_unit,
                self.img_quality_combo,
                metadata_chk=self.img_metadata_chk,
            )
            self._sync_media_controls(
                config.get("pdf", {}),
                "500 KB",
                500.0,
                self.pdf_mode_combo,
                self.pdf_preset_combo,
                self.pdf_custom_spin,
                self.pdf_custom_unit,
                self.pdf_quality_combo,
            )
            self._sync_media_controls(
                config.get("document", {}),
                "500 KB",
                500.0,
                self.doc_mode_combo,
                self.doc_preset_combo,
                self.doc_custom_spin,
                self.doc_custom_unit,
                self.doc_quality_combo,
            )
            self._sync_media_controls(
                config.get("media", {}),
                "1 MB",
                1.0,
                self.media_mode_combo,
                self.media_preset_combo,
                self.media_custom_spin,
                self.media_custom_unit,
                self.media_quality_combo,
            )

            # Donut & Shortcuts controls
            if self.trigger_combo.findData(key_str) < 0:
                self.trigger_combo.addItem(key_label, key_str)
            self._set_combo_by_data(self.trigger_combo, key_str)
            for k_id, chip in self._trigger_key_chips.items():
                chip.setChecked(k_id == key_str)
            self._update_trigger_hint()
            self.dwell_spin.setValue(dwell)

            # Theme & motion controls
            theme_val = str(config.get("theme", "auto")).lower()
            self._set_combo_by_data(self.theme_combo, theme_val)
            for m_val, btn in self._theme_mode_buttons.items():
                btn.setChecked(m_val == theme_val)

            accent_norm = normalize_accent_color(config.get("accent_color")).lower()
            for key, sw in self._swatch_buttons.items():
                sw.setChecked(key == accent_norm)

            reduced = bool(config.get("reduce_animations", False))
            self.reduce_animations_chk.setChecked(reduced)
            self._apply_reduce_animations(reduced)

            collapsed = bool(config.get("sidebar_collapsed", False))
            self.set_sidebar_collapsed(collapsed, persist=False)
        finally:
            self._syncing_ui = False

    def _apply_reduce_animations(self, reduced: bool) -> None:
        self._reduce_animations = bool(reduced)
        self.stack.set_reduce_animations(self._reduce_animations)
        self._preset_stack.set_reduce_animations(self._reduce_animations)
        self.results_view.set_reduce_animations(self._reduce_animations)
        for sw in (
            self.launch_login_switch,
            self.notifications_chk,
            self.sounds_chk,
            self.replace_original_chk,
            self.keep_history_chk,
            self.watch_folder_chk,
            self.img_metadata_chk,
            self.reduce_animations_chk,
        ):
            sw.set_reduce_animations(self._reduce_animations)

    def refresh_theme(self, palette: ThemePalette) -> None:
        """Update all vector icons, custom painters, and status badges on theme change."""
        self._palette = palette
        for idx, btn in enumerate(self._nav_buttons):
            btn.setIcon(
                make_vector_qicon(
                    self._nav_icon_names[idx],
                    palette.text_muted,
                    size=18,
                    active_color_hex=palette.accent,
                )
            )
        self.sidebar_toggle_btn.setIcon(
            make_vector_qicon("sidebar", palette.text_muted, size=18)
        )
        self.sidebar_github_btn.setIcon(
            make_vector_qicon("github", palette.text_secondary, size=14)
        )
        self.sidebar_coffee_btn.setIcon(
            make_vector_qicon("coffee", palette.text_secondary, size=14)
        )
        self.clip_btn.setIcon(
            make_vector_qicon("clipboard", palette.text_secondary, size=15)
        )
        self.version_pill.setStyleSheet(
            f"background-color: {palette.accent_soft}; color: {palette.text_primary}; "
            f"border: 1px solid {palette.accent_border}; border-radius: 6px; "
            "padding: 2px 8px; font-size: 11px; font-weight: 700;"
        )
        self.brand_logo_widget.refresh_theme(palette)
        self.brand_wordmark_lbl.refresh_theme(palette)
        self.about_donut_mark.refresh_theme(palette)
        self.home_drop_card.badge_icon.refresh_theme(palette)
        self.results_view.refresh_theme(palette)
        self.queue_view.refresh_theme(palette)
        self.folded_preview.refresh_theme(palette)
        self.expanded_preview.refresh_theme(palette)
        self.theme_preview_donut.refresh_theme(palette)
        self.about_engine_health.refresh_theme(palette)

        for sw in self._swatch_buttons.values():
            sw.refresh_theme(palette)
        for ts in (
            self.launch_login_switch,
            self.notifications_chk,
            self.sounds_chk,
            self.replace_original_chk,
            self.keep_history_chk,
            self.watch_folder_chk,
            self.img_metadata_chk,
            self.reduce_animations_chk,
        ):
            ts.refresh_theme(palette)

    @staticmethod
    def _set_combo_by_data(combo: QComboBox, value: Any) -> None:
        idx = combo.findData(value)
        if idx >= 0:
            combo.setCurrentIndex(idx)

    def update_platform_status(
        self,
        caps: PlatformCapabilities,
        listener_available: bool,
        listener_error: Optional[str],
    ) -> None:
        p = self._palette
        if listener_available and caps.global_hooks_supported:
            self.status_dot.setStyleSheet(f"color: {p.success}; font-size: 11px;")
            self.status_title.setText(f"{caps.platform_name}: Ready")
            self.status_detail.setText(caps.detail_note)
            self.status_banner.setToolTip(f"{caps.status_summary}\n{caps.detail_note}")
            self.hooks_status_lbl.setText("Global input detection is running.")
        elif caps.global_hooks_supported and not listener_available:
            self.status_dot.setStyleSheet(f"color: {p.warning}; font-size: 11px;")
            self.status_title.setText(f"{caps.platform_name}: Limited")
            note = listener_error or caps.detail_note
            self.status_detail.setText(note)
            self.status_banner.setToolTip(f"Global hotkey listener limited\n{note}")
            self.hooks_status_lbl.setText(f"Global hooks limited: {note}")
        else:
            self.status_dot.setStyleSheet(f"color: {p.info}; font-size: 11px;")
            self.status_title.setText(f"{caps.platform_name}")
            note = listener_error or caps.detail_note
            self.status_detail.setText(note)
            self.status_banner.setToolTip(f"{caps.status_summary}\n{note}")
            self.hooks_status_lbl.setText(f"{caps.status_summary} — {note}")

    def set_donut_visible(self, visible: bool) -> None:
        """Synchronize Summon SMOL button labels and toggled state with overlay visibility."""
        label = "Hide SMOL" if visible else "Summon SMOL"
        for btn in (self.donut_btn, self.home_summon_btn):
            btn.blockSignals(True)
            btn.setChecked(bool(visible))
            btn.setText(label)
            btn.blockSignals(False)
        if hasattr(self, "theme_summon_btn"):
            self.theme_summon_btn.setText("Hide Live Donut" if visible else "Summon Live Donut")

    def set_hide_on_close(self, enabled: bool) -> None:
        """Control whether closing the window can minimize to tray instead of exiting."""
        self._hide_on_close = bool(enabled)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._hide_on_close:
            behavior = str(self._current_config.get("close_behavior", "ask")).lower()
            if behavior == "quit":
                event.accept()
                self.quit_requested.emit()
                return
            if behavior == "ask":
                dlg = QDialog(self)
                dlg.setWindowTitle("Close SMOL")
                dlg.setMinimumWidth(360)
                lay = QVBoxLayout(dlg)
                lay.setContentsMargins(20, 18, 20, 18)
                lay.setSpacing(12)
                lbl = QLabel("Keep SMOL running in the system tray?")
                lbl.setStyleSheet("font-weight: 700; font-size: 14px;")
                lay.addWidget(lbl)
                sub = QLabel(
                    "SMOL can stay ready in the tray for instant Ctrl+Drag compression, or quit completely."
                )
                sub.setObjectName("SubtitleLabel")
                sub.setWordWrap(True)
                lay.addWidget(sub)
                remember_cb = QCheckBox("Remember my choice")
                lay.addWidget(remember_cb)
                btn_row = QHBoxLayout()
                btn_row.addStretch(1)
                quit_b = QPushButton("Quit SMOL")
                tray_b = QPushButton("Hide to Tray")
                tray_b.setObjectName("PrimaryButton")
                tray_b.setDefault(True)
                choice = {"action": "cancel"}
                quit_b.clicked.connect(lambda: (choice.update(action="quit"), dlg.accept()))
                tray_b.clicked.connect(lambda: (choice.update(action="tray"), dlg.accept()))
                btn_row.addWidget(quit_b)
                btn_row.addWidget(tray_b)
                lay.addLayout(btn_row)
                dlg.exec_()
                if choice["action"] == "cancel":
                    event.ignore()
                    return
                if remember_cb.isChecked() and self._current_config:
                    updated = deepcopy(self._current_config)
                    updated["close_behavior"] = choice["action"]
                    self.config_updated.emit(updated)
                if choice["action"] == "quit":
                    event.accept()
                    self.quit_requested.emit()
                    return
            event.ignore()
            self.hide()
            self.minimized_to_tray.emit()
            return
        super().closeEvent(event)

    def switch_to_queue_tab(self) -> None:
        self._select_nav_index(0)
        self.queue_card.setVisible(True)

    def switch_to_results_tab(self) -> None:
        self._select_nav_index(0)
        self.queue_card.setVisible(False)
