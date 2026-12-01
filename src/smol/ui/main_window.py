"""Main desktop client dashboard for SMOL.

Provides a clean left navigation rail with SMOL's signature brand lockup,
grouped around everyday usability: Overview, Presets & Formats, Activity & Results,
Donut & Shortcuts, and Engines & About.
"""

from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PyQt5.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import (
    QCloseEvent,
    QColor,
    QConicalGradient,
    QFont,
    QKeySequence,
    QLinearGradient,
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
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QShortcut,
    QSpinBox,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from smol import __version__
from smol.config.defaults import (
    DEFAULT_DONUT_SCALE,
    KB_BYTES,
    MAX_DONUT_SCALE,
    MB_BYTES,
    MIN_DONUT_SCALE,
    TARGET_PRESETS,
    TRIGGER_KEYS,
)
from smol.config.store import compute_target_bytes, format_trigger_key_label
from smol.platform.base import PlatformCapabilities
from smol.ui.batch_queue_view import BatchQueueView
from smol.ui.results_view import ResultsView
from smol.utils.binary_resolver import get_ffmpeg_info, get_ghostscript_info
from smol.utils.formatting import format_bytes
from smol.utils.resources import load_brand_fonts


class BrandDonutMark(QWidget):
    """Vector-rendered SMOL donut emblem matching the floating overlay palette."""

    def __init__(self, size: int = 34, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._size = max(20, int(size))
        self._gradient_angle = 42.0
        self.setFixedSize(self._size, self._size)

    def set_gradient_angle(self, angle: float) -> None:
        self._gradient_angle = float(angle) % 360.0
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
        halo.setColorAt(0.0, QColor(99, 102, 241, 90))
        halo.setColorAt(0.65, QColor(56, 189, 248, 36))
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
    """Crisp SMOL wordmark rendered in the bundled Cantarell brand font and donut palette."""

    def __init__(self, parent: Optional[QWidget] = None, align_center: bool = False) -> None:
        super().__init__(parent)
        self.setFixedHeight(26)
        self.setMinimumWidth(86)
        self._text = "SMOL"
        self._align_center = align_center

    def text(self) -> str:
        return self._text

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        font = QFont("Cantarell")
        font.setPixelSize(21)
        font.setWeight(QFont.ExtraBold)
        font.setLetterSpacing(QFont.PercentageSpacing, 106)
        painter.setFont(font)

        rect = QRectF(0.0, 0.0, float(self.width()), float(self.height()))
        grad_x1 = float(self.width()) * 0.2 if self._align_center else 0.0
        grad_x2 = float(self.width()) * 0.8 if self._align_center else 82.0
        grad = QLinearGradient(grad_x1, 0.0, grad_x2, float(self.height()))
        grad.setColorAt(0.0, QColor("#818cf8"))
        grad.setColorAt(0.55, QColor("#6366f1"))
        grad.setColorAt(1.0, QColor("#38bdf8"))
        painter.setPen(QPen(grad, 1.0))
        align = Qt.AlignCenter if self._align_center else (Qt.AlignLeft | Qt.AlignVCenter)
        painter.drawText(rect, align, self._text)


class _PresetCategoryControls:
    """Typed container holding controls for a single compression category card."""

    def __init__(
        self,
        mode_combo: QComboBox,
        preset_combo: QComboBox,
        custom_spin: QDoubleSpinBox,
        custom_unit: QComboBox,
        quality_combo: QComboBox,
        metadata_chk: Optional[QCheckBox] = None,
    ) -> None:
        self.mode_combo = mode_combo
        self.preset_combo = preset_combo
        self.custom_spin = custom_spin
        self.custom_unit = custom_unit
        self.quality_combo = quality_combo
        self.metadata_chk = metadata_chk


class MainWindow(QMainWindow):
    """Desktop dashboard window for SMOL controls, presets, queue, and results."""

    preferences_requested = pyqtSignal()
    onboarding_requested = pyqtSignal()
    summon_donut_requested = pyqtSignal()
    reset_donut_position_requested = pyqtSignal()
    config_updated = pyqtSignal(dict)
    minimized_to_tray = pyqtSignal()
    quit_requested = pyqtSignal()
    uninstall_requested = pyqtSignal(bool)
    clipboard_compress_requested = pyqtSignal()
    undo_requested = pyqtSignal()

    _NAV_META: List[Tuple[str, str]] = [
        ("Overview", "Hold Ctrl + Drag file → Drop into donut"),
        ("Presets & Formats", "Configure default target sizes, quality profiles, and output naming"),
        ("Activity & Results", "Monitor live compression progress and review saved files"),
        ("Donut & Shortcuts", "Customize trigger key, hold dwell, appearance, and donut placement"),
        ("Engines & About", "Supported file formats, local engines, and platform notes"),
    ]

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        load_brand_fonts()
        self.setWindowTitle("SMOL — Hold. Drag. Drop.")
        self.setMinimumSize(820, 580)
        self.resize(920, 650)
        self._hide_on_close = False
        self._current_config: Dict[str, Any] = {}
        self._nav_buttons: List[QPushButton] = []
        self._build_ui()

        # In-app shortcut fallback (useful on Wayland or when global hook is unavailable)
        summon_sc = QShortcut(QKeySequence("Ctrl+Shift+S"), self)
        summon_sc.activated.connect(self.summon_donut_requested.emit)
        quit_sc = QShortcut(QKeySequence("Ctrl+Q"), self)
        quit_sc.activated.connect(self.quit_requested.emit)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        shell = QHBoxLayout(central)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        shell.addWidget(self._build_sidebar())

        content_wrap = QWidget()
        content_layout = QVBoxLayout(content_wrap)
        content_layout.setContentsMargins(24, 18, 24, 18)
        content_layout.setSpacing(12)

        content_layout.addLayout(self._build_top_bar())
        content_layout.addWidget(self._build_status_banner())

        self.stack = QStackedWidget()
        self.home_page = self._build_home_page()
        self.presets_page = self._build_presets_page()
        self.batch_results_page = self._build_batch_results_page()
        self.trigger_page = self._build_trigger_page()
        self.about_page = self._build_about_page()

        self.stack.addWidget(self.home_page)
        self.stack.addWidget(self.presets_page)
        self.stack.addWidget(self.batch_results_page)
        self.stack.addWidget(self.trigger_page)
        self.stack.addWidget(self.about_page)
        content_layout.addWidget(self.stack, 1)

        shell.addWidget(content_wrap, 1)

        self._clip_shortcut = QShortcut(QKeySequence("Ctrl+Shift+V"), self)
        self._clip_shortcut.activated.connect(self.clipboard_compress_requested.emit)
        self._undo_shortcut = QShortcut(QKeySequence("Ctrl+Z"), self)
        self._undo_shortcut.activated.connect(self.undo_requested.emit)

        self._select_nav_index(0)

    def _build_sidebar(self) -> QFrame:
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(226)

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(14, 16, 14, 14)
        layout.setSpacing(6)

        # Brand lockup at top of sidebar (donut mark + Cantarell SMOL wordmark)
        brand_frame = QFrame()
        brand_frame.setObjectName("SidebarBrand")
        brand_row = QHBoxLayout(brand_frame)
        brand_row.setContentsMargins(4, 2, 4, 14)
        brand_row.setSpacing(10)

        self.brand_logo_widget = BrandDonutMark(size=36)
        brand_row.addWidget(self.brand_logo_widget, 0, Qt.AlignVCenter)

        brand_text_col = QVBoxLayout()
        brand_text_col.setSpacing(0)
        self.brand_wordmark_lbl = BrandWordmarkLabel()
        brand_text_col.addWidget(self.brand_wordmark_lbl)

        brand_sub = QLabel("Local File Compressor")
        brand_sub.setObjectName("SubtitleLabel")
        brand_text_col.addWidget(brand_sub)
        brand_row.addLayout(brand_text_col, 1)
        layout.addWidget(brand_frame)

        layout.addSpacing(8)
        workspace_hdr = QLabel("WORKSPACE")
        workspace_hdr.setObjectName("SectionHeading")
        layout.addWidget(workspace_hdr)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)

        def add_nav_btn(idx: int, label: str) -> None:
            btn = QPushButton(label)
            btn.setObjectName("NavButton")
            btn.setCheckable(True)
            btn.clicked.connect(lambda _checked=False, i=idx: self._select_nav_index(i))
            self._nav_group.addButton(btn, idx)
            self._nav_buttons.append(btn)
            layout.addWidget(btn)

        add_nav_btn(0, "Overview")
        add_nav_btn(1, "Presets && Formats")
        add_nav_btn(2, "Activity && Results")

        layout.addSpacing(10)
        settings_hdr = QLabel("SETTINGS & INFO")
        settings_hdr.setObjectName("SectionHeading")
        layout.addWidget(settings_hdr)

        add_nav_btn(3, "Donut && Shortcuts")
        add_nav_btn(4, "Engines && About")

        layout.addStretch(1)

        self.sidebar_prefs_btn = QPushButton("Preferences…")
        self.sidebar_prefs_btn.clicked.connect(self.preferences_requested.emit)
        layout.addWidget(self.sidebar_prefs_btn)

        self.guide_btn = QPushButton("Welcome Guide")
        self.guide_btn.setObjectName("GhostButton")
        self.guide_btn.clicked.connect(self.onboarding_requested.emit)
        layout.addWidget(self.guide_btn)

        ver_lbl = QLabel(f"v{__version__} · 100% Offline")
        ver_lbl.setObjectName("SubtitleLabel")
        ver_lbl.setAlignment(Qt.AlignCenter)
        layout.addWidget(ver_lbl)

        return sidebar

    def _build_top_bar(self) -> QHBoxLayout:
        header = QHBoxLayout()
        header.setSpacing(10)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self.page_title_lbl = QLabel("Overview")
        self.page_title_lbl.setObjectName("TitleLabel")
        self.tagline_lbl = QLabel("Hold Ctrl + Drag file → Drop into donut")
        self.tagline_lbl.setObjectName("SubtitleLabel")
        title_col.addWidget(self.page_title_lbl)
        title_col.addWidget(self.tagline_lbl)
        header.addLayout(title_col, 1)

        self.donut_btn = QPushButton("Summon SMOL")
        self.donut_btn.setCheckable(True)
        self.donut_btn.setToolTip(
            "Pin or hide the floating SMOL donut overlay (Ctrl+Shift+S). "
            "Use it to test the donut overlay or as a manual fallback when OS drag detection "
            "is restricted (e.g., on Wayland or elevated windows)."
        )
        self.donut_btn.clicked.connect(self.summon_donut_requested.emit)
        header.addWidget(self.donut_btn)

        self.clip_btn = QPushButton("Clipboard 📋")
        self.clip_btn.setToolTip("Compress image currently on clipboard (Ctrl+Shift+V)")
        self.clip_btn.clicked.connect(self.clipboard_compress_requested.emit)
        header.addWidget(self.clip_btn)

        self.prefs_btn = QPushButton("Preferences")
        self.prefs_btn.setObjectName("PrimaryButton")
        self.prefs_btn.clicked.connect(self.preferences_requested.emit)
        header.addWidget(self.prefs_btn)
        return header

    def _build_status_banner(self) -> QFrame:
        self.status_banner = QFrame()
        self.status_banner.setObjectName("StatusBanner")
        banner_layout = QHBoxLayout(self.status_banner)
        banner_layout.setContentsMargins(12, 7, 12, 7)
        banner_layout.setSpacing(10)

        self.status_dot = QLabel("●")
        self.status_dot.setStyleSheet("color: #10b981; font-size: 11px;")
        banner_layout.addWidget(self.status_dot, 0, Qt.AlignVCenter)

        text_col = QVBoxLayout()
        text_col.setSpacing(1)
        self.status_title = QLabel("Initializing...")
        self.status_title.setStyleSheet("font-weight: 600; font-size: 12px;")
        self.status_detail = QLabel("")
        self.status_detail.setObjectName("SubtitleLabel")
        self.status_detail.setWordWrap(True)
        text_col.addWidget(self.status_title)
        text_col.addWidget(self.status_detail)
        banner_layout.addLayout(text_col, 1)
        return self.status_banner

    @staticmethod
    def _wrap_scroll(container: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.viewport().setAutoFillBackground(False)
        scroll.viewport().setStyleSheet("background-color: transparent;")
        container.setStyleSheet("background-color: transparent;")
        scroll.setWidget(container)
        return scroll

    def _build_home_page(self) -> QWidget:
        container = QWidget()
        root = QVBoxLayout(container)
        root.setContentsMargins(0, 0, 4, 0)
        root.setSpacing(12)

        # 1. Hero Launchpad Card
        hero = QFrame()
        hero.setObjectName("HeroCard")
        hero_layout = QVBoxLayout(hero)
        hero_layout.setContentsMargins(18, 16, 18, 16)
        hero_layout.setSpacing(10)

        hero_title = QLabel("Drop files onto the floating donut anywhere")
        hero_title.setStyleSheet("font-size: 16px; font-weight: 700;")
        hero_layout.addWidget(hero_title)

        # Clear 3-step visual strip for everyday users
        steps_row = QHBoxLayout()
        steps_row.setSpacing(8)
        for num, title, desc in (
            ("1", "Hold Key + Drag", "Summons donut at cursor"),
            ("2", "Pick a Size Petal", "50 KB – 1 MB or Custom"),
            ("3", "Saved Safely", "Originals stay untouched"),
        ):
            pill = QFrame()
            pill.setObjectName("StepPill")
            pill.setMinimumHeight(58)
            p_lay = QVBoxLayout(pill)
            p_lay.setContentsMargins(10, 8, 10, 8)
            p_lay.setSpacing(3)
            t_lbl = QLabel(f"{num}. {title}")
            t_lbl.setStyleSheet("font-weight: 700; font-size: 12px;")
            t_lbl.setMinimumHeight(18)
            d_lbl = QLabel(desc)
            d_lbl.setObjectName("SubtitleLabel")
            d_lbl.setMinimumHeight(18)
            p_lay.addWidget(t_lbl)
            p_lay.addWidget(d_lbl)
            steps_row.addWidget(pill, 1)
        hero_layout.addLayout(steps_row)

        self.donut_hint_lbl = QLabel(
            "Hold your trigger key + drag a file anywhere to summon the donut, "
            "or click Summon SMOL (Ctrl+Shift+S) to pin it across multiple drops. "
            "Drag the donut center to reveal icon-only Settings / Hide / Quit wings, "
            "or keep dragging past them to move it."
        )
        self.donut_hint_lbl.setObjectName("SubtitleLabel")
        self.donut_hint_lbl.setWordWrap(True)
        hero_layout.addWidget(self.donut_hint_lbl)

        cta_row = QHBoxLayout()
        cta_row.setSpacing(10)
        self.home_summon_btn = QPushButton("Summon SMOL")
        self.home_summon_btn.setObjectName("PrimaryButton")
        self.home_summon_btn.setCheckable(True)
        self.home_summon_btn.clicked.connect(self.summon_donut_requested.emit)
        cta_row.addWidget(self.home_summon_btn)

        self.reset_pos_btn = QPushButton("Reset Donut Position")
        self.reset_pos_btn.clicked.connect(self.reset_donut_position_requested.emit)
        cta_row.addWidget(self.reset_pos_btn)

        view_results_btn = QPushButton("Activity && Results")
        view_results_btn.clicked.connect(lambda: self._select_nav_index(2))
        cta_row.addWidget(view_results_btn)
        cta_row.addStretch(1)
        hero_layout.addLayout(cta_row)
        root.addWidget(hero)

        # 2. Active Summary Cards (Defaults + Shortcut/Placement)
        summary_row = QHBoxLayout()
        summary_row.setSpacing(12)

        presets_card = QFrame()
        presets_card.setObjectName("Card")
        pc_layout = QVBoxLayout(presets_card)
        pc_layout.setContentsMargins(14, 12, 14, 12)
        pc_layout.setSpacing(6)
        pc_top = QHBoxLayout()
        pc_head = QLabel("ACTIVE COMPRESSION DEFAULTS")
        pc_head.setObjectName("SectionHeading")
        pc_top.addWidget(pc_head, 1)
        edit_presets_btn = QPushButton("Edit…")
        edit_presets_btn.setObjectName("GhostButton")
        edit_presets_btn.clicked.connect(lambda: self._select_nav_index(1))
        pc_top.addWidget(edit_presets_btn)
        pc_layout.addLayout(pc_top)

        self.preset_summary_lbl = QLabel("")
        self.preset_summary_lbl.setWordWrap(True)
        pc_layout.addWidget(self.preset_summary_lbl)
        summary_row.addWidget(presets_card, 1)

        trigger_card = QFrame()
        trigger_card.setObjectName("Card")
        tc_layout = QVBoxLayout(trigger_card)
        tc_layout.setContentsMargins(14, 12, 14, 12)
        tc_layout.setSpacing(6)
        tc_top = QHBoxLayout()
        tc_head = QLabel("SHORTCUT & PLACEMENT")
        tc_head.setObjectName("SectionHeading")
        tc_top.addWidget(tc_head, 1)
        edit_trig_btn = QPushButton("Customize…")
        edit_trig_btn.setObjectName("GhostButton")
        edit_trig_btn.clicked.connect(lambda: self._select_nav_index(3))
        tc_top.addWidget(edit_trig_btn)
        tc_layout.addLayout(tc_top)

        self.trigger_summary_lbl = QLabel("")
        self.trigger_summary_lbl.setWordWrap(True)
        tc_layout.addWidget(self.trigger_summary_lbl)
        summary_row.addWidget(trigger_card, 1)
        root.addLayout(summary_row)

        # 3. Supported Formats at a Glance
        formats_card = QFrame()
        formats_card.setObjectName("Card")
        fc_layout = QVBoxLayout(formats_card)
        fc_layout.setContentsMargins(14, 12, 14, 14)
        fc_layout.setSpacing(8)
        fc_head = QLabel("SUPPORTED LOCAL FORMATS")
        fc_head.setObjectName("SectionHeading")
        fc_layout.addWidget(fc_head)

        grid = QGridLayout()
        grid.setSpacing(8)
        format_tiles = [
            ("Images", "JPG, PNG, WEBP, AVIF, GIF, TIFF", "#818cf8"),
            ("PDF Documents", "PDF (via Ghostscript)", "#fb7185"),
            ("Docs & Archives", "DOCX, PPTX, XLSX, ODT/S/P, EPUB, SVG, ZIP", "#38bdf8"),
            ("Audio & Video", "MP4, MOV, MKV, WEBM, MP3, M4A, OGG, OPUS", "#34d399"),
        ]
        for idx, (cat_title, exts, color) in enumerate(format_tiles):
            tile = QFrame()
            tile.setObjectName("FormatTile")
            tl = QVBoxLayout(tile)
            tl.setContentsMargins(10, 8, 10, 8)
            tl.setSpacing(2)
            lbl_t = QLabel(cat_title)
            lbl_t.setStyleSheet(f"color: {color}; font-weight: 700; font-size: 12px;")
            lbl_e = QLabel(exts)
            lbl_e.setObjectName("SubtitleLabel")
            lbl_e.setWordWrap(True)
            tl.addWidget(lbl_t)
            tl.addWidget(lbl_e)
            grid.addWidget(tile, idx // 2, idx % 2)
        fc_layout.addLayout(grid)
        root.addWidget(formats_card)
        root.addStretch(1)
        return self._wrap_scroll(container)

    def _build_preset_card(
        self,
        heading: str,
        include_metadata: bool = False,
        status_note: Optional[str] = None,
    ) -> Tuple[QFrame, _PresetCategoryControls]:
        card = QFrame()
        card.setObjectName("Card")
        form = QFormLayout(card)
        form.setContentsMargins(16, 14, 16, 14)
        form.setSpacing(9)

        hdr = QLabel(heading)
        hdr.setObjectName("SectionHeading")
        form.addRow(hdr)

        if status_note:
            note_lbl = QLabel(status_note)
            note_lbl.setObjectName("SubtitleLabel")
            note_lbl.setWordWrap(True)
            form.addRow(note_lbl)

        mode_combo = QComboBox()
        mode_combo.addItem("Target max file size", "target_size")
        mode_combo.addItem("Smallest reasonable size", "smallest")
        form.addRow("Default mode:", mode_combo)

        preset_combo = QComboBox()
        for label, _ in TARGET_PRESETS:
            preset_combo.addItem(label)
        preset_combo.addItem("Custom")
        form.addRow("Target preset:", preset_combo)

        plat_combo = QComboBox()
        plat_combo.addItem("Platform Quick Limits…", None)
        from smol.config.defaults import PLATFORM_QUICK_LIMITS
        for p_id, p_label, p_bytes in PLATFORM_QUICK_LIMITS:
            plat_combo.addItem(p_label, (p_label, p_bytes))

        def _on_plat_changed():
            data = plat_combo.currentData()
            if not data:
                return
            _, p_bytes = data
            mode_combo.setCurrentIndex(0)
            custom_idx = preset_combo.findText("Custom")
            if custom_idx >= 0:
                preset_combo.setCurrentIndex(custom_idx)
            if p_bytes >= 1000 * 1000:
                custom_unit.setCurrentText("MB")
                custom_spin.setValue(round(p_bytes / 1000000.0, 1))
            else:
                custom_unit.setCurrentText("KB")
                custom_spin.setValue(round(p_bytes / 1000.0, 1))

        plat_combo.currentIndexChanged.connect(_on_plat_changed)
        form.addRow("Quick ceiling:", plat_combo)

        custom_row = QHBoxLayout()
        custom_spin = QDoubleSpinBox()
        custom_spin.setRange(1.0, 100000.0)
        custom_spin.setDecimals(1)
        custom_unit = QComboBox()
        custom_unit.addItems(["KB", "MB"])
        custom_row.addWidget(custom_spin, 1)
        custom_row.addWidget(custom_unit)
        form.addRow("Custom size:", custom_row)

        quality_combo = QComboBox()
        quality_combo.addItem("High readability", "high_readability")
        quality_combo.addItem("Balanced (recommended)", "balanced")
        quality_combo.addItem("Max compact", "max_compact")
        form.addRow("Quality profile:", quality_combo)

        metadata_chk: Optional[QCheckBox] = None
        if include_metadata:
            metadata_chk = QCheckBox("Preserve EXIF/image metadata when possible")
            form.addRow("", metadata_chk)

        controls = _PresetCategoryControls(
            mode_combo=mode_combo,
            preset_combo=preset_combo,
            custom_spin=custom_spin,
            custom_unit=custom_unit,
            quality_combo=quality_combo,
            metadata_chk=metadata_chk,
        )
        return card, controls

    def _build_presets_page(self) -> QWidget:
        container = QWidget()
        root = QVBoxLayout(container)
        root.setContentsMargins(0, 0, 4, 0)
        root.setSpacing(12)

        intro = QLabel(
            "Choose default target ceilings and quality profiles per file type. "
            "Dropping onto any radial donut petal (50 KB – 1 MB, Smallest, or Custom) overrides these for that drop."
        )
        intro.setObjectName("SubtitleLabel")
        intro.setWordWrap(True)
        root.addWidget(intro)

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
        root.addWidget(img_card)

        gs_path, gs_ver = get_ghostscript_info()
        gs_note = (
            f"Ghostscript ready ({gs_ver or 'detected'})"
            if gs_path
            else "Ghostscript not detected — install Ghostscript or bundle it in binaries/ for PDF compression."
        )
        pdf_card, pdf_ctrl = self._build_preset_card(
            "PDF DOCUMENTS (GHOSTSCRIPT)",
            status_note=gs_note,
        )
        self.pdf_mode_combo = pdf_ctrl.mode_combo
        self.pdf_preset_combo = pdf_ctrl.preset_combo
        self.pdf_custom_spin = pdf_ctrl.custom_spin
        self.pdf_custom_unit = pdf_ctrl.custom_unit
        self.pdf_quality_combo = pdf_ctrl.quality_combo
        root.addWidget(pdf_card)

        doc_card, doc_ctrl = self._build_preset_card(
            "OFFICE DOCS, EPUB, SVG & ZIP",
            status_note="Optimizes embedded media inside DOCX/PPTX/XLSX/ODT/EPUB and repacks ZIP losslessly.",
        )
        self.doc_mode_combo = doc_ctrl.mode_combo
        self.doc_preset_combo = doc_ctrl.preset_combo
        self.doc_custom_spin = doc_ctrl.custom_spin
        self.doc_custom_unit = doc_ctrl.custom_unit
        self.doc_quality_combo = doc_ctrl.quality_combo
        root.addWidget(doc_card)

        ff_path, ff_ver = get_ffmpeg_info()
        ff_note = (
            f"FFmpeg ready ({ff_ver or 'detected'})"
            if ff_path
            else "FFmpeg not detected — install FFmpeg to compress MP4, MOV, MKV, WEBM, MP3, M4A, OGG, and OPUS."
        )
        media_card, media_ctrl = self._build_preset_card(
            "AUDIO & VIDEO (FFMPEG)",
            status_note=ff_note,
        )
        self.media_mode_combo = media_ctrl.mode_combo
        self.media_preset_combo = media_ctrl.preset_combo
        self.media_custom_spin = media_ctrl.custom_spin
        self.media_custom_unit = media_ctrl.custom_unit
        self.media_quality_combo = media_ctrl.quality_combo
        root.addWidget(media_card)

        # Output card
        out_card = QFrame()
        out_card.setObjectName("Card")
        out_form = QFormLayout(out_card)
        out_form.setContentsMargins(16, 14, 16, 14)
        out_form.setSpacing(10)

        out_hdr = QLabel("OUTPUT NAMING & DESTINATION")
        out_hdr.setObjectName("SectionHeading")
        out_form.addRow(out_hdr)

        self.suffix_edit = QLineEdit()
        self.suffix_edit.setPlaceholderText("_smol")
        out_form.addRow("Filename suffix:", self.suffix_edit)

        dir_row = QHBoxLayout()
        self.output_dir_edit = QLineEdit()
        self.output_dir_edit.setPlaceholderText("Same folder as original file")
        browse_btn = QPushButton("Browse…")
        browse_btn.clicked.connect(self._browse_output_dir)
        clear_dir_btn = QPushButton("Reset")
        clear_dir_btn.clicked.connect(lambda: self.output_dir_edit.setText(""))
        dir_row.addWidget(self.output_dir_edit, 1)
        dir_row.addWidget(browse_btn)
        dir_row.addWidget(clear_dir_btn)
        out_form.addRow("Output folder:", dir_row)

        safety_lbl = QLabel("Originals are never overwritten — compressed outputs always write safely to a new filename.")
        safety_lbl.setObjectName("SubtitleLabel")
        safety_lbl.setWordWrap(True)
        out_form.addRow(safety_lbl)
        root.addWidget(out_card)

        actions = QHBoxLayout()
        actions.addStretch(1)
        apply_btn = QPushButton("Apply Preset Changes")
        apply_btn.setObjectName("PrimaryButton")
        apply_btn.clicked.connect(self._emit_presets_update)
        actions.addWidget(apply_btn)
        root.addLayout(actions)
        root.addStretch(1)

        return self._wrap_scroll(container)

    def _browse_output_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Choose Output Folder")
        if chosen:
            self.output_dir_edit.setText(str(Path(chosen)))

    def _build_batch_results_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.tabs = QTabWidget()
        self.results_view = ResultsView()
        self.queue_view = BatchQueueView()
        self.tabs.addTab(self.results_view, "Results")
        self.tabs.addTab(self.queue_view, "Batch Queue")
        layout.addWidget(self.tabs, 1)
        return page

    def _build_trigger_page(self) -> QWidget:
        container = QWidget()
        root = QVBoxLayout(container)
        root.setContentsMargins(0, 0, 4, 0)
        root.setSpacing(12)

        # Card 1: Shortcut & Drag Guard
        trig_card = QFrame()
        trig_card.setObjectName("Card")
        form = QFormLayout(trig_card)
        form.setContentsMargins(16, 14, 16, 14)
        form.setSpacing(10)

        hdr = QLabel("TRIGGER KEY & ANTI-LASSO DWELL")
        hdr.setObjectName("SectionHeading")
        form.addRow(hdr)

        self.trigger_combo = QComboBox()
        for key in TRIGGER_KEYS:
            self.trigger_combo.addItem(format_trigger_key_label(key), key)
        form.addRow("Trigger key:", self.trigger_combo)

        self.trigger_conflict_hint = QLabel()
        self.trigger_conflict_hint.setObjectName("SubtitleLabel")
        self.trigger_conflict_hint.setWordWrap(True)
        form.addRow("Conflict hint:", self.trigger_conflict_hint)

        def _update_trig_hint():
            key = str(self.trigger_combo.currentData())
            if key == "ctrl":
                self.trigger_conflict_hint.setText(
                    "💡 Tip: 'Ctrl' is used for lasso select and Ctrl+C/V. "
                    "SMOL uses a 300 ms dwell delay to avoid conflicts. If lasso conflicts occur, try Alt or 350ms."
                )
            elif key == "alt":
                self.trigger_conflict_hint.setText(
                    "💡 Tip: 'Alt' provides excellent isolation from desktop file manager selections on Linux and Windows."
                )
            elif key == "shift":
                self.trigger_conflict_hint.setText(
                    "💡 Tip: 'Shift' is also used for range selections; hold firmly until the donut appears."
                )
            elif key == "super":
                self.trigger_conflict_hint.setText(
                    "💡 Tip: 'Super' / Win key opens the start menu on a quick tap; hold down while dragging."
                )
            else:
                self.trigger_conflict_hint.setText("💡 Custom trigger key configured.")

        self.trigger_combo.currentIndexChanged.connect(_update_trig_hint)
        _update_trig_hint()

        self.dwell_spin = QSpinBox()
        self.dwell_spin.setRange(100, 2000)
        self.dwell_spin.setSingleStep(50)
        self.dwell_spin.setSuffix(" ms")
        form.addRow("Dwell delay:", self.dwell_spin)

        dwell_help = QLabel(
            "Wait time before the donut appears while holding the trigger key and dragging — "
            "prevents accidental popups during normal desktop selection."
        )
        dwell_help.setObjectName("SubtitleLabel")
        dwell_help.setWordWrap(True)
        form.addRow(dwell_help)

        self.notifications_chk = QCheckBox("Show desktop notifications after compression")
        form.addRow("", self.notifications_chk)
        root.addWidget(trig_card)

        # Card 2: Donut Appearance & Placement
        look_card = QFrame()
        look_card.setObjectName("Card")
        look_form = QFormLayout(look_card)
        look_form.setContentsMargins(16, 14, 16, 14)
        look_form.setSpacing(10)

        look_hdr = QLabel("APPEARANCE & PLACEMENT")
        look_hdr.setObjectName("SectionHeading")
        look_form.addRow(look_hdr)

        self.theme_combo = QComboBox()
        self.theme_combo.addItem("Auto (match system)", "auto")
        self.theme_combo.addItem("Dark", "dark")
        self.theme_combo.addItem("Light", "light")
        look_form.addRow("Theme:", self.theme_combo)

        pos_row = QHBoxLayout()
        self.placed_pos_lbl = QLabel("Spawns at cursor")
        self.placed_pos_lbl.setObjectName("SubtitleLabel")
        pos_row.addWidget(self.placed_pos_lbl, 1)
        reset_btn = QPushButton("Reset Position")
        reset_btn.clicked.connect(self.reset_donut_position_requested.emit)
        pos_row.addWidget(reset_btn)
        look_form.addRow("Donut placement:", pos_row)

        size_row = QHBoxLayout()
        self.donut_size_spin = QSpinBox()
        self.donut_size_spin.setRange(
            int(round(MIN_DONUT_SCALE * 100)),
            int(round(MAX_DONUT_SCALE * 100)),
        )
        self.donut_size_spin.setSingleStep(5)
        self.donut_size_spin.setSuffix("%")
        self.donut_size_spin.setValue(int(round(DEFAULT_DONUT_SCALE * 100)))
        size_row.addWidget(self.donut_size_spin)
        preview_btn = QPushButton("Live Wing Preview…")
        preview_btn.clicked.connect(self.preferences_requested.emit)
        size_row.addWidget(preview_btn)
        size_row.addStretch(1)
        look_form.addRow("Donut size:", size_row)
        root.addWidget(look_card)

        actions = QHBoxLayout()
        actions.addStretch(1)
        apply_btn = QPushButton("Apply Behavior Settings")
        apply_btn.setObjectName("PrimaryButton")
        apply_btn.clicked.connect(self._emit_behavior_update)
        actions.addWidget(apply_btn)
        root.addLayout(actions)
        root.addStretch(1)
        return self._wrap_scroll(container)

    def _build_about_page(self) -> QWidget:
        container = QWidget()
        root = QVBoxLayout(container)
        root.setContentsMargins(0, 0, 4, 0)
        root.setSpacing(12)

        about_card = QFrame()
        about_card.setObjectName("Card")
        about_row = QHBoxLayout(about_card)
        about_row.setContentsMargins(16, 14, 16, 14)
        about_row.setSpacing(14)

        about_row.addWidget(BrandDonutMark(size=48), 0, Qt.AlignTop)
        about_col = QVBoxLayout()
        about_col.setSpacing(4)
        hdr = QLabel(f"SMOL v{__version__} — LOCAL FILE COMPRESSOR")
        hdr.setObjectName("SectionHeading")
        about_col.addWidget(hdr)

        desc = QLabel(
            "SMOL is a lightweight, 100% offline drag-and-drop compressor. "
            "Zero cloud uploads, zero background file indexing, atomic temporary-file writes, "
            "and original files are never overwritten."
        )
        desc.setWordWrap(True)
        about_col.addWidget(desc)

        owner_lbl = QLabel("Owner: ajaycarlos · ajaycarlos.is-a.dev")
        owner_lbl.setObjectName("SubtitleLabel")
        about_col.addWidget(owner_lbl)
        about_row.addLayout(about_col, 1)
        root.addWidget(about_card)

        engines_card = QFrame()
        engines_card.setObjectName("Card")
        eng_layout = QVBoxLayout(engines_card)
        eng_layout.setContentsMargins(16, 14, 16, 14)
        eng_layout.setSpacing(6)

        eng_hdr = QLabel("LOCAL COMPRESSION ENGINES")
        eng_hdr.setObjectName("SectionHeading")
        eng_layout.addWidget(eng_hdr)

        from smol.ui.engine_health import EngineHealthWidget
        self.about_engine_health = EngineHealthWidget()
        eng_layout.addWidget(self.about_engine_health)

        gs_path, gs_ver = get_ghostscript_info()
        ff_path, ff_ver = get_ffmpeg_info()
        gs_status = f"Detected ({gs_ver or 'available'}) at {gs_path}" if gs_path else "Not found (install Ghostscript for PDF compression)"
        ff_status = f"Detected ({ff_ver or 'available'}) at {ff_path}" if ff_path else "Not found (install FFmpeg for audio/video compression)"

        eng_body = QLabel(
            f"• Images (Pillow): Ready — JPG, JPEG, PNG, WEBP, AVIF, GIF (static & animated), TIFF\n"
            f"• PDFs (Ghostscript): {gs_status}\n"
            "• Documents & Archives (Built-in ZIP/XML): Ready — DOCX, PPTX, XLSX, ODT, ODS, ODP, EPUB, SVG, ZIP\n"
            f"• Audio & Video (FFmpeg): {ff_status}"
        )
        eng_body.setObjectName("SubtitleLabel")
        eng_body.setWordWrap(True)
        eng_layout.addWidget(eng_body)
        root.addWidget(engines_card)

        platform_card = QFrame()
        platform_card.setObjectName("Card")
        plat_layout = QVBoxLayout(platform_card)
        plat_layout.setContentsMargins(16, 14, 16, 14)
        plat_layout.setSpacing(6)

        plat_hdr = QLabel("PLATFORM SUPPORT STATUS")
        plat_hdr.setObjectName("SectionHeading")
        plat_layout.addWidget(plat_hdr)

        plat_body = QLabel(
            "• Linux Mint (X11 / Cinnamon): Tested & supported (global trigger + drag, radial donut, all local engines).\n"
            "• Linux Wayland: Global hooks restricted by compositor security; manual Summon SMOL (Ctrl+Shift+S) supported.\n"
            "• Windows 7 / 10 / 11: Experimental / untested — Windows hooks and build scripts are included, pending verification on Windows."
        )
        plat_body.setObjectName("SubtitleLabel")
        plat_body.setWordWrap(True)
        plat_layout.addWidget(plat_body)
        root.addWidget(platform_card)

        # Deeply nested maintenance / uninstall disclosure (collapsed by default)
        self.advanced_toggle_btn = QPushButton("Advanced & Maintenance ▸")
        self.advanced_toggle_btn.setObjectName("NavButton")
        self.advanced_toggle_btn.setCheckable(True)
        self.advanced_toggle_btn.setChecked(False)
        root.addWidget(self.advanced_toggle_btn, 0, Qt.AlignLeft)

        self.advanced_maintenance_card = QFrame()
        self.advanced_maintenance_card.setObjectName("Card")
        self.advanced_maintenance_card.setVisible(False)
        adv_layout = QVBoxLayout(self.advanced_maintenance_card)
        adv_layout.setContentsMargins(16, 14, 16, 14)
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
        self.uninstall_btn.setStyleSheet(
            "QPushButton { color: #fda4af; border: 1px solid #9f1239; "
            "background-color: rgba(159, 18, 57, 0.16); padding: 6px 14px; border-radius: 6px; }"
            "QPushButton:hover { background-color: rgba(225, 29, 72, 0.28); border-color: #fb7185; }"
        )
        self.uninstall_btn.clicked.connect(self._prompt_uninstall)
        adv_layout.addWidget(self.uninstall_btn, 0, Qt.AlignLeft)

        self.advanced_toggle_btn.toggled.connect(self._on_advanced_maintenance_toggled)
        root.addWidget(self.advanced_maintenance_card)
        root.addStretch(1)
        return self._wrap_scroll(container)

    def _on_advanced_maintenance_toggled(self, expanded: bool) -> None:
        self.advanced_maintenance_card.setVisible(bool(expanded))
        self.advanced_toggle_btn.setText(
            "Advanced & Maintenance ▾" if expanded else "Advanced & Maintenance ▸"
        )

    def _prompt_uninstall(self) -> None:
        from smol.utils.uninstaller import collect_uninstall_targets

        plan = collect_uninstall_targets()
        dlg = QDialog(self)
        dlg.setWindowTitle("Uninstall SMOL")
        dlg.setMinimumWidth(440)

        layout = QVBoxLayout(dlg)
        layout.setContentsMargins(18, 16, 18, 16)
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

        remove_cfg_cb = QCheckBox("Also remove saved preferences and config.json")
        remove_cfg_cb.setChecked(True)
        layout.addWidget(remove_cfg_cb)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setDefault(True)
        cancel_btn.clicked.connect(dlg.reject)
        confirm_btn = QPushButton("Uninstall SMOL")
        confirm_btn.setStyleSheet(
            "QPushButton { color: #fff1f2; background-color: #be123c; border: 1px solid #fb7185; "
            "padding: 6px 14px; border-radius: 6px; font-weight: 600; }"
            "QPushButton:hover { background-color: #e11d48; }"
        )
        confirm_btn.clicked.connect(dlg.accept)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(confirm_btn)
        layout.addLayout(btn_row)

        if dlg.exec_() == QDialog.Accepted:
            self.uninstall_requested.emit(remove_cfg_cb.isChecked())

    def _select_nav_index(self, idx: int) -> None:
        safe_idx = max(0, min(len(self._NAV_META) - 1, int(idx)))
        self.stack.setCurrentIndex(safe_idx)
        title, _default_sub = self._NAV_META[safe_idx]
        self.page_title_lbl.setText(title)
        if safe_idx == 0 and self._current_config:
            key_label = format_trigger_key_label(str(self._current_config.get("trigger_key", "ctrl")))
            dwell = int(self._current_config.get("dwell_ms", 300))
            self.tagline_lbl.setText(f"Hold {key_label} + Drag file ({dwell} ms) → Drop into donut")
        else:
            self.tagline_lbl.setText(_default_sub)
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
        metadata_chk: Optional[QCheckBox] = None,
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

    def _emit_presets_update(self) -> None:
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

        suffix = self.suffix_edit.text().strip() or "_smol"
        cfg["output_suffix"] = suffix
        cfg["output_directory"] = self.output_dir_edit.text().strip()
        self.config_updated.emit(cfg)

    def _emit_behavior_update(self) -> None:
        cfg = deepcopy(self._current_config) if self._current_config else {}
        cfg["trigger_key"] = str(self.trigger_combo.currentData() or "ctrl")
        cfg["dwell_ms"] = int(self.dwell_spin.value())
        cfg["theme"] = str(self.theme_combo.currentData() or "auto")
        cfg["show_notifications"] = self.notifications_chk.isChecked()
        cfg["donut_scale"] = round(float(self.donut_size_spin.value()) / 100.0, 2)
        self.config_updated.emit(cfg)

    @staticmethod
    def _describe_section(section: Dict[str, Any], default_bytes: int) -> str:
        if section.get("mode") == "smallest":
            desc = "Smallest reasonable"
        else:
            desc = f"≤ {format_bytes(int(section.get('target_bytes', default_bytes)))}"
        qual = str(section.get("quality_preference", "balanced")).replace("_", " ")
        return f"{desc} ({qual})"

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
        metadata_chk: Optional[QCheckBox] = None,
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
        key_label = format_trigger_key_label(str(config.get("trigger_key", "ctrl")))
        dwell = int(config.get("dwell_ms", 300))
        if self.stack.currentIndex() == 0:
            self.tagline_lbl.setText(f"Hold {key_label} + Drag file ({dwell} ms) → Drop into donut")

        img = config.get("image", {})
        pdf = config.get("pdf", {})
        doc = config.get("document", {})
        media = config.get("media", {})
        self.preset_summary_lbl.setText(
            f"Images: {self._describe_section(img, 200 * KB_BYTES)}\n"
            f"PDFs: {self._describe_section(pdf, 500 * KB_BYTES)}\n"
            f"Docs & ZIP: {self._describe_section(doc, 500 * KB_BYTES)}\n"
            f"Audio & Video: {self._describe_section(media, MB_BYTES)}"
        )

        pos = config.get("donut_position")
        if isinstance(pos, (list, tuple)) and len(pos) == 2:
            pos_text = f"Pinned at ({pos[0]}, {pos[1]})"
            self.reset_pos_btn.setEnabled(True)
        else:
            pos_text = "Spawns at cursor"
            self.reset_pos_btn.setEnabled(False)

        donut_pct = int(round(float(config.get("donut_scale", DEFAULT_DONUT_SCALE)) * 100))
        self.trigger_summary_lbl.setText(
            f"Trigger key: {key_label} ({dwell} ms dwell)\n"
            f"Placement: {pos_text}\n"
            f"Donut size: {donut_pct}%"
        )
        self.placed_pos_lbl.setText(pos_text)

        self._sync_media_controls(
            img,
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
            pdf,
            "500 KB",
            500.0,
            self.pdf_mode_combo,
            self.pdf_preset_combo,
            self.pdf_custom_spin,
            self.pdf_custom_unit,
            self.pdf_quality_combo,
        )
        self._sync_media_controls(
            doc,
            "500 KB",
            500.0,
            self.doc_mode_combo,
            self.doc_preset_combo,
            self.doc_custom_spin,
            self.doc_custom_unit,
            self.doc_quality_combo,
        )
        self._sync_media_controls(
            media,
            "1 MB",
            1.0,
            self.media_mode_combo,
            self.media_preset_combo,
            self.media_custom_spin,
            self.media_custom_unit,
            self.media_quality_combo,
        )

        self.suffix_edit.setText(str(config.get("output_suffix", "_smol")))
        self.output_dir_edit.setText(str(config.get("output_directory", "")))

        self._set_combo_by_data(self.trigger_combo, str(config.get("trigger_key", "ctrl")))
        self.dwell_spin.setValue(dwell)
        self._set_combo_by_data(self.theme_combo, str(config.get("theme", "auto")))
        self.notifications_chk.setChecked(bool(config.get("show_notifications", True)))
        self.donut_size_spin.setValue(donut_pct)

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
        if listener_available and caps.global_hooks_supported:
            self.status_dot.setStyleSheet("color: #10b981; font-size: 11px;")
            self.status_title.setText(f"{caps.platform_name}: {caps.status_summary}")
            self.status_detail.setText(caps.detail_note)
        elif caps.global_hooks_supported and not listener_available:
            self.status_dot.setStyleSheet("color: #f59e0b; font-size: 11px;")
            self.status_title.setText(f"{caps.platform_name}: Global hotkey listener limited")
            note = listener_error or caps.detail_note
            self.status_detail.setText(note)
        else:
            self.status_dot.setStyleSheet("color: #38bdf8; font-size: 11px;")
            self.status_title.setText(f"{caps.platform_name}: {caps.status_summary}")
            note = listener_error or caps.detail_note
            self.status_detail.setText(note)

    def set_donut_visible(self, visible: bool) -> None:
        """Synchronize Summon SMOL button labels and toggled states with overlay visibility."""
        label = "Hide SMOL" if visible else "Summon SMOL"
        for btn in (self.donut_btn, self.home_summon_btn):
            btn.blockSignals(True)
            btn.setChecked(bool(visible))
            btn.setText(label)
            btn.blockSignals(False)

    def set_hide_on_close(self, enabled: bool) -> None:
        """Control whether closing the window hides to the system tray instead of exiting."""
        self._hide_on_close = bool(enabled)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._hide_on_close:
            event.ignore()
            self.hide()
            self.minimized_to_tray.emit()
            return
        super().closeEvent(event)

    def switch_to_queue_tab(self) -> None:
        self._select_nav_index(2)
        self.tabs.setCurrentWidget(self.queue_view)

    def switch_to_results_tab(self) -> None:
        self._select_nav_index(2)
        self.tabs.setCurrentWidget(self.results_view)
