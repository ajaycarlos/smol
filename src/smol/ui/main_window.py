"""Main desktop client dashboard for SMOL.

Provides a clean left navigation rail paired with a focused compression workspace:
Home / Quick Start, Compression & Presets (Images & PDFs), Batch & Results,
Trigger & Desktop Behavior, and Platform & About.
"""

from copy import deepcopy
from typing import Any, Dict, List, Optional

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QCloseEvent, QKeySequence
from PyQt5.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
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
    COMPRESSION_MODES,
    DEFAULT_DONUT_SCALE,
    KB_BYTES,
    MAX_DONUT_SCALE,
    MB_BYTES,
    MIN_DONUT_SCALE,
    QUALITY_PREFERENCES,
    TARGET_PRESETS,
    TRIGGER_KEYS,
)
from smol.config.store import compute_target_bytes, format_trigger_key_label
from smol.platform.base import PlatformCapabilities
from smol.ui.batch_queue_view import BatchQueueView
from smol.ui.results_view import ResultsView
from smol.utils.formatting import format_bytes


class MainWindow(QMainWindow):
    """Desktop dashboard window for SMOL controls, presets, queue, and results."""

    preferences_requested = pyqtSignal()
    onboarding_requested = pyqtSignal()
    summon_donut_requested = pyqtSignal()
    reset_donut_position_requested = pyqtSignal()
    config_updated = pyqtSignal(dict)
    minimized_to_tray = pyqtSignal()
    quit_requested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("SMOL — Hold. Drag. Drop.")
        self.setMinimumSize(780, 560)
        self.resize(860, 620)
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
        content_layout.setContentsMargins(22, 18, 22, 18)
        content_layout.setSpacing(14)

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
        self._select_nav_index(0)

    def _build_sidebar(self) -> QFrame:
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(205)

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(14, 18, 14, 16)
        layout.setSpacing(6)

        brand = QLabel("SMOL")
        brand.setObjectName("TitleLabel")
        layout.addWidget(brand)

        sub = QLabel("Image & PDF Compressor")
        sub.setObjectName("SubtitleLabel")
        layout.addWidget(sub)
        layout.addSpacing(12)

        nav_heading = QLabel("WORKSPACE")
        nav_heading.setObjectName("SectionHeading")
        layout.addWidget(nav_heading)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        nav_items = [
            "Home",
            "Compression & Presets",
            "Batch & Results",
            "Trigger & Behavior",
            "Platform & About",
        ]
        for idx, label in enumerate(nav_items):
            btn = QPushButton(label)
            btn.setObjectName("NavButton")
            btn.setCheckable(True)
            btn.clicked.connect(lambda _checked=False, i=idx: self._select_nav_index(i))
            self._nav_group.addButton(btn, idx)
            self._nav_buttons.append(btn)
            layout.addWidget(btn)

        layout.addStretch(1)

        self.sidebar_prefs_btn = QPushButton("Preferences…")
        self.sidebar_prefs_btn.clicked.connect(self.preferences_requested.emit)
        layout.addWidget(self.sidebar_prefs_btn)

        self.guide_btn = QPushButton("Welcome Guide")
        self.guide_btn.setObjectName("GhostButton")
        self.guide_btn.clicked.connect(self.onboarding_requested.emit)
        layout.addWidget(self.guide_btn)

        return sidebar

    def _build_top_bar(self) -> QHBoxLayout:
        header = QHBoxLayout()
        header.setSpacing(10)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self.page_title_lbl = QLabel("Home")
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

        self.prefs_btn = QPushButton("Preferences")
        self.prefs_btn.setObjectName("PrimaryButton")
        self.prefs_btn.clicked.connect(self.preferences_requested.emit)
        header.addWidget(self.prefs_btn)
        return header

    def _build_status_banner(self) -> QFrame:
        self.status_banner = QFrame()
        self.status_banner.setObjectName("StatusBanner")
        banner_layout = QVBoxLayout(self.status_banner)
        banner_layout.setContentsMargins(12, 8, 12, 8)
        banner_layout.setSpacing(2)

        self.status_title = QLabel("Initializing...")
        self.status_title.setStyleSheet("font-weight: 600; font-size: 12px;")
        self.status_detail = QLabel("")
        self.status_detail.setObjectName("SubtitleLabel")
        self.status_detail.setWordWrap(True)
        banner_layout.addWidget(self.status_title)
        banner_layout.addWidget(self.status_detail)
        return self.status_banner

    def _build_home_page(self) -> QWidget:
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        hero = QFrame()
        hero.setObjectName("HeroCard")
        hero_layout = QVBoxLayout(hero)
        hero_layout.setContentsMargins(18, 16, 18, 16)
        hero_layout.setSpacing(8)

        hero_title = QLabel("Floating Drop Target — Ready Anywhere")
        hero_title.setStyleSheet("font-size: 16px; font-weight: 700;")
        hero_layout.addWidget(hero_title)

        self.donut_hint_lbl = QLabel(
            "Hold your trigger key + drag a file anywhere to summon the floating donut at your cursor, "
            "or click Summon SMOL (Ctrl+Shift+S) to pin it on screen. "
            "Drag the donut itself for Hide/Settings/Quit wings (drag further to move), or double-click + drag."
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

        view_results_btn = QPushButton("View Batch & Results")
        view_results_btn.clicked.connect(lambda: self._select_nav_index(2))
        cta_row.addWidget(view_results_btn)
        cta_row.addStretch(1)
        hero_layout.addLayout(cta_row)
        root.addWidget(hero)

        # Active summary cards
        summary_row = QHBoxLayout()
        summary_row.setSpacing(12)

        presets_card = QFrame()
        presets_card.setObjectName("Card")
        pc_layout = QVBoxLayout(presets_card)
        pc_layout.setContentsMargins(14, 12, 14, 12)
        pc_layout.setSpacing(4)
        pc_head = QLabel("ACTIVE TARGETS")
        pc_head.setObjectName("SectionHeading")
        pc_layout.addWidget(pc_head)
        self.preset_summary_lbl = QLabel("")
        self.preset_summary_lbl.setWordWrap(True)
        pc_layout.addWidget(self.preset_summary_lbl)
        summary_row.addWidget(presets_card, 1)

        trigger_card = QFrame()
        trigger_card.setObjectName("Card")
        tc_layout = QVBoxLayout(trigger_card)
        tc_layout.setContentsMargins(14, 12, 14, 12)
        tc_layout.setSpacing(4)
        tc_head = QLabel("TRIGGER & PLACEMENT")
        tc_head.setObjectName("SectionHeading")
        tc_layout.addWidget(tc_head)
        self.trigger_summary_lbl = QLabel("")
        self.trigger_summary_lbl.setWordWrap(True)
        tc_layout.addWidget(self.trigger_summary_lbl)
        summary_row.addWidget(trigger_card, 1)

        root.addLayout(summary_row)

        # Quick workflow card
        flow_card = QFrame()
        flow_card.setObjectName("Card")
        flow_layout = QVBoxLayout(flow_card)
        flow_layout.setContentsMargins(14, 12, 14, 12)
        flow_layout.setSpacing(6)
        flow_head = QLabel("HOW SMOL WORKS")
        flow_head.setObjectName("SectionHeading")
        flow_layout.addWidget(flow_head)

        steps_text = QLabel(
            "1. Hold Trigger Key + Drag a JPG, PNG, WEBP, or PDF — the donut spawns anchored at your cursor.\n"
            "2. Drop onto a radial size petal (50 KB – 1 MB, Smallest, or Custom), or center to cancel.\n"
            "3. Or click Summon SMOL to pin it across multiple drags; drag the donut for quick actions or to move."
        )
        steps_text.setObjectName("SubtitleLabel")
        steps_text.setWordWrap(True)
        flow_layout.addWidget(steps_text)
        root.addWidget(flow_card)
        root.addStretch(1)
        return page

    def _build_presets_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)

        container = QWidget()
        root = QVBoxLayout(container)
        root.setContentsMargins(0, 0, 4, 0)
        root.setSpacing(12)

        # Images card
        img_card = QFrame()
        img_card.setObjectName("Card")
        img_form = QFormLayout(img_card)
        img_form.setContentsMargins(16, 14, 16, 14)
        img_form.setSpacing(10)

        img_hdr = QLabel("IMAGE COMPRESSION (JPG, PNG, WEBP)")
        img_hdr.setObjectName("SectionHeading")
        img_form.addRow(img_hdr)

        self.img_mode_combo = QComboBox()
        self.img_mode_combo.addItem("Target max file size", "target_size")
        self.img_mode_combo.addItem("Smallest reasonable size", "smallest")
        img_form.addRow("Default mode:", self.img_mode_combo)

        self.img_preset_combo = QComboBox()
        for label, _ in TARGET_PRESETS:
            self.img_preset_combo.addItem(label)
        self.img_preset_combo.addItem("Custom")
        img_form.addRow("Target preset:", self.img_preset_combo)

        img_custom_row = QHBoxLayout()
        self.img_custom_spin = QDoubleSpinBox()
        self.img_custom_spin.setRange(1.0, 100000.0)
        self.img_custom_spin.setDecimals(1)
        self.img_custom_unit = QComboBox()
        self.img_custom_unit.addItems(["KB", "MB"])
        img_custom_row.addWidget(self.img_custom_spin, 1)
        img_custom_row.addWidget(self.img_custom_unit)
        img_form.addRow("Custom size:", img_custom_row)

        self.img_quality_combo = QComboBox()
        self.img_quality_combo.addItem("High readability", "high_readability")
        self.img_quality_combo.addItem("Balanced", "balanced")
        self.img_quality_combo.addItem("Max compact", "max_compact")
        img_form.addRow("Quality profile:", self.img_quality_combo)

        self.img_metadata_chk = QCheckBox("Preserve EXIF/image metadata when possible")
        img_form.addRow("", self.img_metadata_chk)
        root.addWidget(img_card)

        # PDF card
        pdf_card = QFrame()
        pdf_card.setObjectName("Card")
        pdf_form = QFormLayout(pdf_card)
        pdf_form.setContentsMargins(16, 14, 16, 14)
        pdf_form.setSpacing(10)

        pdf_hdr = QLabel("PDF COMPRESSION (GHOSTSCRIPT)")
        pdf_hdr.setObjectName("SectionHeading")
        pdf_form.addRow(pdf_hdr)

        self.pdf_mode_combo = QComboBox()
        self.pdf_mode_combo.addItem("Target max file size", "target_size")
        self.pdf_mode_combo.addItem("Smallest reasonable size", "smallest")
        pdf_form.addRow("Default mode:", self.pdf_mode_combo)

        self.pdf_preset_combo = QComboBox()
        for label, _ in TARGET_PRESETS:
            self.pdf_preset_combo.addItem(label)
        self.pdf_preset_combo.addItem("Custom")
        pdf_form.addRow("Target preset:", self.pdf_preset_combo)

        pdf_custom_row = QHBoxLayout()
        self.pdf_custom_spin = QDoubleSpinBox()
        self.pdf_custom_spin.setRange(1.0, 100000.0)
        self.pdf_custom_spin.setDecimals(1)
        self.pdf_custom_unit = QComboBox()
        self.pdf_custom_unit.addItems(["KB", "MB"])
        pdf_custom_row.addWidget(self.pdf_custom_spin, 1)
        pdf_custom_row.addWidget(self.pdf_custom_unit)
        pdf_form.addRow("Custom size:", pdf_custom_row)

        self.pdf_quality_combo = QComboBox()
        self.pdf_quality_combo.addItem("High readability", "high_readability")
        self.pdf_quality_combo.addItem("Balanced", "balanced")
        self.pdf_quality_combo.addItem("Max compact", "max_compact")
        pdf_form.addRow("Quality profile:", self.pdf_quality_combo)
        root.addWidget(pdf_card)

        # Output card
        out_card = QFrame()
        out_card.setObjectName("Card")
        out_form = QFormLayout(out_card)
        out_form.setContentsMargins(16, 14, 16, 14)
        out_form.setSpacing(10)

        out_hdr = QLabel("OUTPUT NAMING")
        out_hdr.setObjectName("SectionHeading")
        out_form.addRow(out_hdr)

        self.suffix_edit = QLineEdit()
        self.suffix_edit.setPlaceholderText("_smol")
        out_form.addRow("Filename suffix:", self.suffix_edit)
        root.addWidget(out_card)

        actions = QHBoxLayout()
        actions.addStretch(1)
        apply_btn = QPushButton("Apply Preset Changes")
        apply_btn.setObjectName("PrimaryButton")
        apply_btn.clicked.connect(self._emit_presets_update)
        actions.addWidget(apply_btn)
        root.addLayout(actions)
        root.addStretch(1)

        scroll.setWidget(container)
        return scroll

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
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        card = QFrame()
        card.setObjectName("Card")
        form = QFormLayout(card)
        form.setContentsMargins(16, 14, 16, 14)
        form.setSpacing(10)

        hdr = QLabel("TRIGGER KEY & ANTI-LASSO DWELL")
        hdr.setObjectName("SectionHeading")
        form.addRow(hdr)

        self.trigger_combo = QComboBox()
        for key in TRIGGER_KEYS:
            self.trigger_combo.addItem(format_trigger_key_label(key), key)
        form.addRow("Trigger key:", self.trigger_combo)

        self.dwell_spin = QSpinBox()
        self.dwell_spin.setRange(100, 2000)
        self.dwell_spin.setSingleStep(50)
        self.dwell_spin.setSuffix(" ms")
        form.addRow("Dwell delay:", self.dwell_spin)

        self.theme_combo = QComboBox()
        self.theme_combo.addItem("Auto (match system)", "auto")
        self.theme_combo.addItem("Dark", "dark")
        self.theme_combo.addItem("Light", "light")
        form.addRow("Theme:", self.theme_combo)

        self.notifications_chk = QCheckBox("Show desktop notifications after compression")
        form.addRow("", self.notifications_chk)

        pos_row = QHBoxLayout()
        self.placed_pos_lbl = QLabel("Spawns at cursor")
        self.placed_pos_lbl.setObjectName("SubtitleLabel")
        pos_row.addWidget(self.placed_pos_lbl, 1)
        reset_btn = QPushButton("Reset Position")
        reset_btn.clicked.connect(self.reset_donut_position_requested.emit)
        pos_row.addWidget(reset_btn)
        form.addRow("Donut placement:", pos_row)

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
        form.addRow("Donut size:", size_row)

        root.addWidget(card)

        actions = QHBoxLayout()
        actions.addStretch(1)
        apply_btn = QPushButton("Apply Behavior Settings")
        apply_btn.setObjectName("PrimaryButton")
        apply_btn.clicked.connect(self._emit_behavior_update)
        actions.addWidget(apply_btn)
        root.addLayout(actions)
        root.addStretch(1)
        return page

    def _build_about_page(self) -> QWidget:
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        about_card = QFrame()
        about_card.setObjectName("Card")
        about_layout = QVBoxLayout(about_card)
        about_layout.setContentsMargins(16, 14, 16, 14)
        about_layout.setSpacing(6)

        hdr = QLabel(f"SMOL v{__version__} — LOCAL FILE COMPRESSOR")
        hdr.setObjectName("SectionHeading")
        about_layout.addWidget(hdr)

        desc = QLabel(
            "SMOL is a lightweight, offline-only drag-and-drop compressor for JPG, PNG, WEBP, "
            "and PDF files. No cloud uploads, no background file indexing, and no unrelated media bloat."
        )
        desc.setWordWrap(True)
        about_layout.addWidget(desc)
        root.addWidget(about_card)

        platform_card = QFrame()
        platform_card.setObjectName("Card")
        plat_layout = QVBoxLayout(platform_card)
        plat_layout.setContentsMargins(16, 14, 16, 14)
        plat_layout.setSpacing(6)

        plat_hdr = QLabel("PLATFORM SUPPORT STATUS")
        plat_hdr.setObjectName("SectionHeading")
        plat_layout.addWidget(plat_hdr)

        plat_body = QLabel(
            "• Linux Mint (X11 / Cinnamon): Tested & supported (global trigger + drag, radial donut, Pillow & Ghostscript).\n"
            "• Linux Wayland: Global hooks restricted by compositor security; manual Summon SMOL (Ctrl+Shift+S) supported.\n"
            "• Windows 7 / 10 / 11: Experimental / untested — Windows hooks and build scripts are included, pending verification on Windows."
        )
        plat_body.setObjectName("SubtitleLabel")
        plat_body.setWordWrap(True)
        plat_layout.addWidget(plat_body)
        root.addWidget(platform_card)
        root.addStretch(1)
        return page

    def _select_nav_index(self, idx: int) -> None:
        titles = [
            "Home",
            "Compression & Presets",
            "Batch & Results",
            "Trigger & Behavior",
            "Platform & About",
        ]
        safe_idx = max(0, min(len(titles) - 1, int(idx)))
        self.stack.setCurrentIndex(safe_idx)
        self.page_title_lbl.setText(titles[safe_idx])
        if 0 <= safe_idx < len(self._nav_buttons):
            self._nav_buttons[safe_idx].setChecked(True)

    def _emit_presets_update(self) -> None:
        cfg = deepcopy(self._current_config) if self._current_config else {}
        img = dict(cfg.get("image", {}))
        img["mode"] = str(self.img_mode_combo.currentData() or "target_size")
        img["preset"] = self.img_preset_combo.currentText()
        img["custom_value"] = float(self.img_custom_spin.value())
        img["custom_unit"] = self.img_custom_unit.currentText()
        img["quality_preference"] = str(self.img_quality_combo.currentData() or "balanced")
        img["preserve_metadata"] = self.img_metadata_chk.isChecked()
        img["target_bytes"] = compute_target_bytes(
            img["preset"], img["custom_value"], img["custom_unit"]
        )
        cfg["image"] = img

        pdf = dict(cfg.get("pdf", {}))
        pdf["mode"] = str(self.pdf_mode_combo.currentData() or "target_size")
        pdf["preset"] = self.pdf_preset_combo.currentText()
        pdf["custom_value"] = float(self.pdf_custom_spin.value())
        pdf["custom_unit"] = self.pdf_custom_unit.currentText()
        pdf["quality_preference"] = str(self.pdf_quality_combo.currentData() or "balanced")
        pdf["target_bytes"] = compute_target_bytes(
            pdf["preset"], pdf["custom_value"], pdf["custom_unit"]
        )
        cfg["pdf"] = pdf

        suffix = self.suffix_edit.text().strip() or "_smol"
        cfg["output_suffix"] = suffix
        self.config_updated.emit(cfg)

    def _emit_behavior_update(self) -> None:
        cfg = deepcopy(self._current_config) if self._current_config else {}
        cfg["trigger_key"] = str(self.trigger_combo.currentData() or "ctrl")
        cfg["dwell_ms"] = int(self.dwell_spin.value())
        cfg["theme"] = str(self.theme_combo.currentData() or "auto")
        cfg["show_notifications"] = self.notifications_chk.isChecked()
        cfg["donut_scale"] = round(float(self.donut_size_spin.value()) / 100.0, 2)
        self.config_updated.emit(cfg)

    def update_config_summary(self, config: Dict[str, Any]) -> None:
        self._current_config = deepcopy(config)
        key_label = format_trigger_key_label(str(config.get("trigger_key", "ctrl")))
        dwell = int(config.get("dwell_ms", 300))
        self.tagline_lbl.setText(f"Hold {key_label} + Drag file ({dwell} ms) → Drop into donut")

        img = config.get("image", {})
        pdf = config.get("pdf", {})
        img_desc = (
            "Smallest reasonable"
            if img.get("mode") == "smallest"
            else f"≤ {format_bytes(int(img.get('target_bytes', 200 * KB_BYTES)))}"
        )
        pdf_desc = (
            "Smallest reasonable"
            if pdf.get("mode") == "smallest"
            else f"≤ {format_bytes(int(pdf.get('target_bytes', 500 * KB_BYTES)))}"
        )
        self.preset_summary_lbl.setText(
            f"Images: {img_desc} ({str(img.get('quality_preference', 'balanced')).replace('_', ' ')})\n"
            f"PDFs: {pdf_desc} ({str(pdf.get('quality_preference', 'balanced')).replace('_', ' ')})"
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
            f"Trigger: {key_label} ({dwell} ms dwell)\n"
            f"Placement: {pos_text} · Size: {donut_pct}%"
        )
        self.placed_pos_lbl.setText(pos_text)

        # Sync Presets page controls
        self._set_combo_by_data(self.img_mode_combo, img.get("mode", "target_size"))
        self.img_preset_combo.setCurrentText(str(img.get("preset", "200 KB")))
        self.img_custom_spin.setValue(float(img.get("custom_value", 200)))
        self.img_custom_unit.setCurrentText(str(img.get("custom_unit", "KB")))
        self._set_combo_by_data(self.img_quality_combo, img.get("quality_preference", "balanced"))
        self.img_metadata_chk.setChecked(bool(img.get("preserve_metadata", False)))

        self._set_combo_by_data(self.pdf_mode_combo, pdf.get("mode", "target_size"))
        self.pdf_preset_combo.setCurrentText(str(pdf.get("preset", "500 KB")))
        self.pdf_custom_spin.setValue(float(pdf.get("custom_value", 500)))
        self.pdf_custom_unit.setCurrentText(str(pdf.get("custom_unit", "KB")))
        self._set_combo_by_data(self.pdf_quality_combo, pdf.get("quality_preference", "balanced"))

        self.suffix_edit.setText(str(config.get("output_suffix", "_smol")))

        # Sync Trigger page controls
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
            self.status_title.setText(f"{caps.platform_name}: {caps.status_summary}")
            self.status_detail.setText(caps.detail_note)
        elif caps.global_hooks_supported and not listener_available:
            self.status_title.setText(f"{caps.platform_name}: Global hotkey listener limited")
            note = listener_error or caps.detail_note
            self.status_detail.setText(note)
        else:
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
