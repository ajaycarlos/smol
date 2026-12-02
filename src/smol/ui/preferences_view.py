"""Preferences and compression defaults dialog for SMOL."""

from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QPainter, QPen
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
    QPushButton,
    QRadioButton,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from smol.config.defaults import (
    DEFAULT_DONUT_SCALE,
    DEFAULT_DWELL_MS,
    MAX_DONUT_SCALE,
    MIN_DONUT_SCALE,
    TARGET_PRESETS,
)
from smol.config.store import (
    compute_target_bytes,
    format_trigger_key_label,
    normalize_trigger_key,
)
from smol.ui.donut_overlay import DonutOverlay, DonutState
from smol.ui.theme import ThemePalette, get_theme_palette
from smol.utils.binary_resolver import get_ffmpeg_info, get_ghostscript_info


class _MediaSettingsTab(QWidget):
    """Reusable settings panel for Images, PDFs, Documents/Archives, or Audio/Video."""

    def __init__(
        self,
        section_data: Dict[str, Any],
        category: str = "image",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.category = category
        self.is_image = category == "image"
        self._build_ui(section_data)

    def _build_ui(self, data: Dict[str, Any]) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(14)

        # Compression mode
        mode_lbl = QLabel("COMPRESSION MODE")
        mode_lbl.setObjectName("SectionHeading")
        layout.addWidget(mode_lbl)

        self.target_mode_radio = QRadioButton("Target max size (never exceed if readable)")
        self.smallest_mode_radio = QRadioButton("Smallest reasonable size (smart optimization)")
        mode_group = QButtonGroup(self)
        mode_group.addButton(self.target_mode_radio)
        mode_group.addButton(self.smallest_mode_radio)

        is_smallest = data.get("mode") == "smallest"
        self.smallest_mode_radio.setChecked(is_smallest)
        self.target_mode_radio.setChecked(not is_smallest)

        layout.addWidget(self.target_mode_radio)
        layout.addWidget(self.smallest_mode_radio)

        # Target size presets + Custom
        preset_lbl = QLabel("TARGET SIZE CEILING")
        preset_lbl.setObjectName("SectionHeading")
        layout.addWidget(preset_lbl)

        chips_row = QHBoxLayout()
        chips_row.setSpacing(6)
        self.preset_group = QButtonGroup(self)
        self._preset_buttons: Dict[str, QPushButton] = {}

        preset_names = [label for label, _ in TARGET_PRESETS] + ["Custom"]
        current_preset = str(data.get("preset", "200 KB"))
        for name in preset_names:
            btn = QPushButton(name)
            btn.setObjectName("ChipButton")
            btn.setCheckable(True)
            btn.setChecked(name == current_preset)
            self.preset_group.addButton(btn)
            self._preset_buttons[name] = btn
            chips_row.addWidget(btn)
            btn.clicked.connect(self._sync_enabled_state)
        layout.addLayout(chips_row)

        # Custom target row
        self.custom_row_widget = QWidget()
        custom_row = QHBoxLayout(self.custom_row_widget)
        custom_row.setContentsMargins(0, 0, 0, 0)
        custom_row.setSpacing(8)
        custom_row.addWidget(QLabel("Custom max size:"))

        self.custom_spin = QDoubleSpinBox()
        self.custom_spin.setRange(1.0, 102400.0)
        self.custom_spin.setDecimals(1)
        self.custom_spin.setValue(float(data.get("custom_value", 200)))
        custom_row.addWidget(self.custom_spin)

        self.custom_unit_combo = QComboBox()
        self.custom_unit_combo.addItems(["KB", "MB"])
        unit_idx = self.custom_unit_combo.findText(str(data.get("custom_unit", "KB")).upper())
        if unit_idx >= 0:
            self.custom_unit_combo.setCurrentIndex(unit_idx)
        custom_row.addWidget(self.custom_unit_combo)
        custom_row.addStretch()
        layout.addWidget(self.custom_row_widget)

        # Platform quick limits
        plat_row = QHBoxLayout()
        plat_row.setSpacing(8)
        plat_lbl = QLabel("Platform Ceilings:")
        plat_lbl.setObjectName("SubtitleLabel")
        plat_row.addWidget(plat_lbl)

        self.platform_combo = QComboBox()
        self.platform_combo.addItem("Select platform limit…", None)
        from smol.config.defaults import PLATFORM_QUICK_LIMITS
        for p_id, p_label, p_bytes in PLATFORM_QUICK_LIMITS:
            self.platform_combo.addItem(p_label, (p_label, p_bytes))
        self.platform_combo.currentIndexChanged.connect(self._on_platform_ceiling_selected)
        plat_row.addWidget(self.platform_combo)
        plat_row.addStretch()
        layout.addLayout(plat_row)

        # Quality preference
        qual_lbl = QLabel("QUALITY PREFERENCE")
        qual_lbl.setObjectName("SectionHeading")
        layout.addWidget(qual_lbl)

        self.quality_combo = QComboBox()
        self.quality_combo.addItem("High Readability (gentle compression)", "high_readability")
        self.quality_combo.addItem("Balanced (recommended)", "balanced")
        self.quality_combo.addItem("Max Compact (aggressive downsampling)", "max_compact")
        pref_val = data.get("quality_preference", "balanced")
        for i in range(self.quality_combo.count()):
            if self.quality_combo.itemData(i) == pref_val:
                self.quality_combo.setCurrentIndex(i)
                break
        layout.addWidget(self.quality_combo)

        self.preserve_meta_cb: Optional[QCheckBox] = None
        if self.category == "image":
            self.preserve_meta_cb = QCheckBox("Preserve EXIF camera metadata (increases file size slightly)")
            self.preserve_meta_cb.setChecked(bool(data.get("preserve_metadata", False)))
            layout.addWidget(self.preserve_meta_cb)
        elif self.category == "pdf":
            gs_path, gs_ver = get_ghostscript_info()
            gs_banner = QFrame()
            gs_banner.setObjectName("StatusBanner")
            gs_layout = QVBoxLayout(gs_banner)
            gs_layout.setContentsMargins(10, 8, 10, 8)
            if gs_path:
                txt = f"Ghostscript detected: {gs_path}" + (f" (v{gs_ver})" if gs_ver else "")
            else:
                txt = (
                    "Ghostscript not found. Install Ghostscript or place bundled binary "
                    "in binaries/ to enable PDF compression."
                )
            gs_lbl = QLabel(txt)
            gs_lbl.setObjectName("SubtitleLabel")
            gs_lbl.setWordWrap(True)
            gs_layout.addWidget(gs_lbl)
            layout.addWidget(gs_banner)
        elif self.category == "document":
            doc_banner = QFrame()
            doc_banner.setObjectName("StatusBanner")
            doc_layout = QVBoxLayout(doc_banner)
            doc_layout.setContentsMargins(10, 8, 10, 8)
            doc_lbl = QLabel(
                "Built-in container engine optimizes embedded images in DOCX, PPTX, XLSX, ODT, "
                "ODS, ODP, and EPUB, minifies SVG XML, and repacks ZIP archives at Deflate level 9."
            )
            doc_lbl.setObjectName("SubtitleLabel")
            doc_lbl.setWordWrap(True)
            doc_layout.addWidget(doc_lbl)
            layout.addWidget(doc_banner)
        elif self.category == "media":
            ff_path, ff_ver = get_ffmpeg_info()
            ff_banner = QFrame()
            ff_banner.setObjectName("StatusBanner")
            ff_layout = QVBoxLayout(ff_banner)
            ff_layout.setContentsMargins(10, 8, 10, 8)
            if ff_path:
                txt = (
                    f"FFmpeg detected: {ff_path}"
                    + (f" (v{ff_ver})" if ff_ver else "")
                    + " — supports MP4, MOV, MKV, WEBM, MP3, M4A, OGG, and OPUS."
                )
            else:
                txt = (
                    "FFmpeg not found. Install FFmpeg or place bundled binary "
                    "in binaries/ to enable audio and video compression."
                )
            ff_lbl = QLabel(txt)
            ff_lbl.setObjectName("SubtitleLabel")
            ff_lbl.setWordWrap(True)
            ff_layout.addWidget(ff_lbl)
            layout.addWidget(ff_banner)

        layout.addStretch()
        self.target_mode_radio.toggled.connect(self._sync_enabled_state)
        self._sync_enabled_state()

    def _on_platform_ceiling_selected(self, index: int) -> None:
        data = self.platform_combo.currentData()
        if not data:
            return
        _, p_bytes = data
        self.target_mode_radio.setChecked(True)
        if "Custom" in self._preset_buttons:
            for btn in self._preset_buttons.values():
                btn.setChecked(False)
            self._preset_buttons["Custom"].setChecked(True)
        if p_bytes >= 1000 * 1000:
            self.custom_unit_combo.setCurrentText("MB")
            self.custom_spin.setValue(round(p_bytes / 1000000.0, 1))
        else:
            self.custom_unit_combo.setCurrentText("KB")
            self.custom_spin.setValue(round(p_bytes / 1000.0, 1))
        self._sync_enabled_state()

    def _selected_preset(self) -> str:
        for name, btn in self._preset_buttons.items():
            if btn.isChecked():
                return name
        return "200 KB"

    def _sync_enabled_state(self) -> None:
        target_enabled = self.target_mode_radio.isChecked()
        for btn in self._preset_buttons.values():
            btn.setEnabled(target_enabled)
        is_custom = self._selected_preset() == "Custom"
        self.custom_row_widget.setVisible(is_custom)
        self.custom_spin.setEnabled(target_enabled and is_custom)
        self.custom_unit_combo.setEnabled(target_enabled and is_custom)

    def to_dict(self) -> Dict[str, Any]:
        preset = self._selected_preset()
        custom_val = float(self.custom_spin.value())
        custom_unit = self.custom_unit_combo.currentText()
        result: Dict[str, Any] = {
            "mode": "target_size" if self.target_mode_radio.isChecked() else "smallest",
            "preset": preset,
            "custom_value": custom_val,
            "custom_unit": custom_unit,
            "target_bytes": compute_target_bytes(preset, custom_val, custom_unit),
            "quality_preference": self.quality_combo.currentData(),
        }
        if self.preserve_meta_cb is not None:
            result["preserve_metadata"] = self.preserve_meta_cb.isChecked()
        return result


class DonutPreviewCanvas(QWidget):
    """Live QPainter preview of SMOL's donut in folded or expanded-wings state."""

    def __init__(
        self,
        expanded: bool = False,
        size_scale: float = DEFAULT_DONUT_SCALE,
        placement: str = "center",
        wing_kind: str = "size",
        custom_target: Optional[Dict[str, Any]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._expanded = bool(expanded)
        self._size_scale = float(size_scale)
        self._placement = placement if placement in ("center", "edge", "corner") else "center"
        self._wing_kind = wing_kind if wing_kind in ("size", "actions") else "size"
        self._palette: ThemePalette = get_theme_palette()
        self._renderer = DonutOverlay(size_scale=self._size_scale, embedded=True, parent=self)
        self._renderer.hide()
        self._renderer.set_enable_sounds(False)
        if custom_target:
            self._renderer.set_custom_target(
                custom_target.get("target_bytes"),
                value=custom_target.get("value"),
                unit=custom_target.get("unit"),
                configured=bool(custom_target.get("configured", False)),
            )
        if self._expanded:
            self.setMinimumSize(290, 245)
        else:
            self.setMinimumSize(185, 245)

    @property
    def size_scale(self) -> float:
        return self._size_scale

    @property
    def placement(self) -> str:
        return self._placement

    @property
    def wing_kind(self) -> str:
        return self._wing_kind

    def set_size_scale(self, scale: float) -> None:
        clamped = max(MIN_DONUT_SCALE, min(MAX_DONUT_SCALE, float(scale)))
        if abs(clamped - self._size_scale) < 1e-4:
            return
        self._size_scale = clamped
        self._renderer.set_size_scale(clamped)
        self.update()

    def set_placement(self, placement: str) -> None:
        if placement not in ("center", "edge", "corner") or placement == self._placement:
            return
        self._placement = placement
        self.update()

    def set_wing_kind(self, wing_kind: str) -> None:
        if wing_kind not in ("size", "actions") or wing_kind == self._wing_kind:
            return
        self._wing_kind = wing_kind
        self.update()

    def _configure_renderer(self) -> Tuple[float, float, float]:
        """Configure the offscreen DonutOverlay renderer and return (cx_w, cy_w, zoom)."""
        w = max(120.0, float(self.width()))
        h = max(120.0, float(self.height()))
        r = self._renderer
        r._size_scale = self._size_scale
        r._scale_current = 1.0
        r._phase = 0.0
        r._branch_open = False
        r._branch_progress = 0.0

        if not self._expanded:
            r._state = DonutState.SUMMONED
            r._drag_active = False
            r._action_drag_active = False
            r._radial_progress = 0.0
            r._action_progress = 0.0
            r._status_title = "SMOL"
            r._status_subtitle = "Drop file"
            r._simulated_rooms = None
            return w / 2.0, h / 2.0, 1.0

        zoom = 0.72
        pad = 8.0
        edge_offset = max(r._core_mask_radius_px() * zoom + 10.0, r._core_edge_margin_px() * zoom)
        if self._placement == "edge":
            cx_w = edge_offset
            cy_w = h / 2.0
            rooms = (
                max(20.0, (cx_w - pad) / zoom),
                max(20.0, (w - cx_w - pad) / zoom),
                max(20.0, (cy_w - pad) / zoom),
                max(20.0, (h - cy_w - pad) / zoom),
            )
        elif self._placement == "corner":
            cx_w = edge_offset
            cy_w = edge_offset
            rooms = (
                max(20.0, (cx_w - pad) / zoom),
                max(20.0, (w - cx_w - pad) / zoom),
                max(20.0, (cy_w - pad) / zoom),
                max(20.0, (h - cy_w - pad) / zoom),
            )
        else:
            cx_w = w / 2.0
            cy_w = h / 2.0
            rooms = (1000.0, 1000.0, 1000.0, 1000.0)

        r._simulated_rooms = rooms
        if self._wing_kind == "actions":
            r._state = DonutState.SUMMONED
            r._drag_active = False
            r._action_drag_active = True
            r._radial_progress = 0.0
            r._action_progress = 1.0
            r._hovered_action_index = None
            r._action_hover_weights = [0.0] * len(r._action_wings)
            r._status_title = "Actions"
            r._status_subtitle = "Drag past to move"
        else:
            r._state = DonutState.HOVER_READY
            r._drag_active = True
            r._action_drag_active = False
            r._radial_progress = 1.0
            r._action_progress = 0.0
            r._hovered_segment_index = None
            r._segment_hover_weights = [0.0] * len(r._segments)
            r._status_title = "SMOL"
            r._status_subtitle = "Drop file"
        return cx_w, cy_w, zoom

    def refresh_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        w = float(self.width())
        h = float(self.height())
        box = QRectF(1.0, 1.0, max(10.0, w - 2.0), max(10.0, h - 2.0))
        p = self._palette

        # Desktop-like preview surface (explicitly themed border & dot grid)
        painter.setPen(QPen(QColor(p.preview_border), 1.0))
        painter.setBrush(QColor(p.preview_bg))
        painter.drawRoundedRect(box, 12.0, 12.0)

        # Subtle dot grid so scale changes feel grounded
        grid_color = QColor(p.preview_grid)
        grid_color.setAlpha(90)
        painter.setPen(QPen(grid_color, 1.2))
        step = 22
        for gx in range(18, int(w) - 10, step):
            for gy in range(18, int(h) - 10, step):
                painter.drawPoint(gx, gy)

        # Highlight simulated screen edge/corner walls when demonstrating sponge adaptation
        if self._expanded and self._placement in ("edge", "corner"):
            wall_color = QColor(p.accent)
            wall_color.setAlpha(185)
            wall_pen = QPen(wall_color, 2.5, Qt.DashLine, Qt.RoundCap)
            painter.setPen(wall_pen)
            painter.drawLine(3, 8, 3, int(h) - 8)
            if self._placement == "corner":
                painter.drawLine(8, 3, int(w) - 8, 3)

        cx_w, cy_w, zoom = self._configure_renderer()
        painter.save()
        painter.setClipRect(box.adjusted(2.0, 2.0, -2.0, -2.0))
        painter.translate(cx_w, cy_w)
        painter.scale(zoom, zoom)
        self._renderer.render_overlay_contents(painter, 0.0, 0.0, include_hit_backing=False)
        painter.restore()


class PreferencesView(QDialog):
    """Preferences configuration window."""

    def __init__(self, config: Dict[str, Any], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._config = deepcopy(config)
        self.setWindowTitle("SMOL Preferences")
        self.setMinimumSize(620, 520)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        tabs = QTabWidget()
        self.image_tab = _MediaSettingsTab(self._config.get("image", {}), category="image")
        self.pdf_tab = _MediaSettingsTab(self._config.get("pdf", {}), category="pdf")
        self.document_tab = _MediaSettingsTab(self._config.get("document", {}), category="document")
        self.media_tab = _MediaSettingsTab(self._config.get("media", {}), category="media")
        self.donut_tab = self._build_donut_tab()
        self.general_tab = self._build_general_tab()

        tabs.addTab(self.image_tab, "Images")
        tabs.addTab(self.pdf_tab, "PDFs")
        tabs.addTab(self.document_tab, "Docs && ZIP")
        tabs.addTab(self.media_tab, "Audio && Video")
        tabs.addTab(self.donut_tab, "Donut && Preview")
        tabs.addTab(self.general_tab, "General && Hotkey")
        root.addWidget(tabs)

        footer = QHBoxLayout()
        footer.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("Save Settings")
        save_btn.setObjectName("PrimaryButton")
        save_btn.clicked.connect(self.accept)
        footer.addWidget(cancel_btn)
        footer.addWidget(save_btn)
        root.addLayout(footer)

    def _build_donut_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)

        # Size adjustment card
        size_hdr = QLabel("DONUT SIZE")
        size_hdr.setObjectName("SectionHeading")
        layout.addWidget(size_hdr)

        slider_row = QHBoxLayout()
        slider_row.setSpacing(10)

        min_pct = int(round(MIN_DONUT_SCALE * 100))
        max_pct = int(round(MAX_DONUT_SCALE * 100))
        cur_scale = float(self._config.get("donut_scale", DEFAULT_DONUT_SCALE))
        cur_pct = max(min_pct, min(max_pct, int(round(cur_scale * 100))))

        self.donut_size_slider = QSlider(Qt.Horizontal)
        self.donut_size_slider.setRange(min_pct, max_pct)
        self.donut_size_slider.setSingleStep(5)
        self.donut_size_slider.setPageStep(10)
        self.donut_size_slider.setTickPosition(QSlider.TicksBelow)
        self.donut_size_slider.setTickInterval(10)
        self.donut_size_slider.setValue(cur_pct)
        slider_row.addWidget(self.donut_size_slider, 1)

        self.donut_size_label = QLabel("")
        self.donut_size_label.setMinimumWidth(110)
        self.donut_size_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.donut_size_label.setStyleSheet("font-weight: 600;")
        slider_row.addWidget(self.donut_size_label)

        reset_size_btn = QPushButton("Reset")
        reset_size_btn.clicked.connect(lambda: self.donut_size_slider.setValue(100))
        slider_row.addWidget(reset_size_btn)
        layout.addLayout(slider_row)

        # Quick size chips
        size_chips_row = QHBoxLayout()
        size_chips_row.setSpacing(6)
        self._size_preset_buttons: Dict[int, QPushButton] = {}
        for chip_label, chip_pct in (("Compact (80%)", 80), ("Default (100%)", 100), ("Large (125%)", 125), ("XL (145%)", 145)):
            btn = QPushButton(chip_label)
            btn.setObjectName("ChipButton")
            btn.setCheckable(True)
            btn.clicked.connect(lambda _checked=False, p=chip_pct: self.donut_size_slider.setValue(p))
            self._size_preset_buttons[chip_pct] = btn
            size_chips_row.addWidget(btn)
        size_chips_row.addStretch(1)
        layout.addLayout(size_chips_row)

        # Preview controls row (sponge/edge adaptation + wing type)
        preview_ctrl_row = QHBoxLayout()
        preview_ctrl_row.setSpacing(8)

        adapt_lbl = QLabel("SPONGE / EDGE:")
        adapt_lbl.setObjectName("SectionHeading")
        preview_ctrl_row.addWidget(adapt_lbl)

        self._preview_place_group = QButtonGroup(self)
        self._preview_place_buttons: Dict[str, QPushButton] = {}
        for p_label, p_key in (("Center", "center"), ("Screen Edge", "edge"), ("Corner", "corner")):
            btn = QPushButton(p_label)
            btn.setObjectName("ChipButton")
            btn.setCheckable(True)
            btn.setChecked(p_key == "center")
            btn.clicked.connect(lambda _checked=False, k=p_key: self._set_preview_placement(k))
            self._preview_place_group.addButton(btn)
            self._preview_place_buttons[p_key] = btn
            preview_ctrl_row.addWidget(btn)

        preview_ctrl_row.addStretch(1)

        self._preview_wing_group = QButtonGroup(self)
        self._preview_wing_buttons: Dict[str, QPushButton] = {}
        for w_label, w_key in (("Size Wings", "size"), ("Action Wings", "actions")):
            btn = QPushButton(w_label)
            btn.setObjectName("ChipButton")
            btn.setCheckable(True)
            btn.setChecked(w_key == "size")
            btn.clicked.connect(lambda _checked=False, k=w_key: self._set_preview_wing_kind(k))
            self._preview_wing_group.addButton(btn)
            self._preview_wing_buttons[w_key] = btn
            preview_ctrl_row.addWidget(btn)

        layout.addLayout(preview_ctrl_row)

        # Live dual preview panels
        previews_row = QHBoxLayout()
        previews_row.setSpacing(12)

        folded_col = QVBoxLayout()
        folded_col.setSpacing(4)
        folded_hdr = QLabel("FOLDED (1:1 SCALE)")
        folded_hdr.setObjectName("SectionHeading")
        folded_col.addWidget(folded_hdr)
        self.folded_preview = DonutPreviewCanvas(
            expanded=False,
            size_scale=cur_pct / 100.0,
            custom_target=self._config.get("custom_target"),
        )
        folded_col.addWidget(self.folded_preview, 1)
        previews_row.addLayout(folded_col, 2)

        expanded_col = QVBoxLayout()
        expanded_col.setSpacing(4)
        expanded_hdr = QLabel("EXPANDED WINGS & SPONGE ADAPTATION")
        expanded_hdr.setObjectName("SectionHeading")
        expanded_col.addWidget(expanded_hdr)
        self.expanded_preview = DonutPreviewCanvas(
            expanded=True,
            size_scale=cur_pct / 100.0,
            placement="center",
            wing_kind="size",
            custom_target=self._config.get("custom_target"),
        )
        expanded_col.addWidget(self.expanded_preview, 1)
        previews_row.addLayout(expanded_col, 3)

        layout.addLayout(previews_row, 1)

        tip = QLabel(
            "Tip: Drag the donut itself to open icon-only Action Wings (Settings, Hide, Quit) "
            "— or keep dragging past them to reposition."
        )
        tip.setObjectName("SubtitleLabel")
        tip.setWordWrap(True)
        layout.addWidget(tip)

        self.donut_size_slider.valueChanged.connect(self._on_donut_size_changed)
        self._on_donut_size_changed(cur_pct)
        return widget

    def _on_donut_size_changed(self, pct: int) -> None:
        scale = round(float(pct) / 100.0, 2)
        if pct == 100:
            desc = "Default"
        elif pct < 90:
            desc = "Compact"
        elif pct > 120:
            desc = "Large"
        else:
            desc = "Custom"
        self.donut_size_label.setText(f"{pct}% ({desc})")
        for chip_pct, btn in self._size_preset_buttons.items():
            btn.blockSignals(True)
            btn.setChecked(chip_pct == pct)
            btn.blockSignals(False)
        self.folded_preview.set_size_scale(scale)
        self.expanded_preview.set_size_scale(scale)

    def _set_preview_placement(self, placement: str) -> None:
        self.expanded_preview.set_placement(placement)

    def _set_preview_wing_kind(self, wing_kind: str) -> None:
        self.expanded_preview.set_wing_kind(wing_kind)

    def _build_general_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(14)

        form = QFormLayout()
        form.setSpacing(10)

        self.key_combo = QComboBox()
        preset_keys = [
            ("Ctrl (Left or Right)", "ctrl"),
            ("Alt (Left or Right)", "alt"),
            ("Shift (Left or Right)", "shift"),
            ("Super / Win", "super"),
            ("Left Ctrl only", "ctrl_l"),
            ("Right Ctrl only", "ctrl_r"),
            ("Left Alt only", "alt_l"),
            ("Right Alt only", "alt_r"),
            ("Custom key…", "custom"),
        ]
        for label, value in preset_keys:
            self.key_combo.addItem(label, value)

        current_key = normalize_trigger_key(self._config.get("trigger_key", "ctrl"))
        matched_idx = self.key_combo.findData(current_key)
        if matched_idx >= 0:
            self.key_combo.setCurrentIndex(matched_idx)
        else:
            self.key_combo.setCurrentIndex(self.key_combo.findData("custom"))

        self.custom_key_widget = QWidget()
        custom_key_row = QHBoxLayout(self.custom_key_widget)
        custom_key_row.setContentsMargins(0, 0, 0, 0)
        custom_key_row.setSpacing(6)
        self.custom_key_edit = QLineEdit(current_key if matched_idx < 0 else "f8")
        self.custom_key_edit.setPlaceholderText("e.g. f8, caps_lock, z")
        self.capture_key_btn = QPushButton("Press Key…")
        self.capture_key_btn.setCheckable(True)
        self.capture_key_btn.clicked.connect(self._toggle_key_capture)
        custom_key_row.addWidget(self.custom_key_edit, 1)
        custom_key_row.addWidget(self.capture_key_btn)

        key_col = QVBoxLayout()
        key_col.setSpacing(6)
        key_col.addWidget(self.key_combo)
        key_col.addWidget(self.custom_key_widget)
        self.key_combo.currentIndexChanged.connect(self._sync_custom_key_visibility)
        self._sync_custom_key_visibility()
        form.addRow("Trigger key (hold + drag):", key_col)

        self.dwell_spin = QSpinBox()
        self.dwell_spin.setRange(100, 1500)
        self.dwell_spin.setSingleStep(50)
        self.dwell_spin.setSuffix(" ms")
        self.dwell_spin.setValue(int(self._config.get("dwell_ms", DEFAULT_DWELL_MS)))
        self.dwell_spin.setToolTip(
            "How long trigger key + drag must be held before summoning the donut (prevents accidental selection-lasso triggers)."
        )
        form.addRow("Hold-dwell guard:", self.dwell_spin)

        self.theme_combo = QComboBox()
        self.theme_combo.addItem("Auto (match system)", "auto")
        self.theme_combo.addItem("Dark", "dark")
        self.theme_combo.addItem("Light", "light")
        theme_val = str(self._config.get("theme", "auto")).lower()
        for i in range(self.theme_combo.count()):
            if self.theme_combo.itemData(i) == theme_val:
                self.theme_combo.setCurrentIndex(i)
                break
        form.addRow("Appearance:", self.theme_combo)

        self.suffix_edit = QLineEdit(str(self._config.get("output_suffix", "_smol")))
        self.suffix_edit.setPlaceholderText("_smol")
        form.addRow("Output filename suffix:", self.suffix_edit)

        dir_row = QHBoxLayout()
        self.output_dir_edit = QLineEdit(str(self._config.get("output_directory", "")))
        self.output_dir_edit.setPlaceholderText("Same folder as original file")
        browse_btn = QPushButton("Browse")
        browse_btn.clicked.connect(self._browse_output_dir)
        clear_btn = QPushButton("Reset")
        clear_btn.clicked.connect(lambda: self.output_dir_edit.setText(""))
        dir_row.addWidget(self.output_dir_edit)
        dir_row.addWidget(browse_btn)
        dir_row.addWidget(clear_btn)
        form.addRow("Output folder:", dir_row)

        layout.addLayout(form)

        self.notifications_cb = QCheckBox("Show desktop tray notifications when batches finish")
        self.notifications_cb.setChecked(bool(self._config.get("show_notifications", True)))
        layout.addWidget(self.notifications_cb)

        self.sounds_cb = QCheckBox("Enable crisp micro-sound effects on petal hover and snap")
        self.sounds_cb.setChecked(bool(self._config.get("enable_sounds", True)))
        layout.addWidget(self.sounds_cb)

        # Watched dropzone folder section
        watch_hdr = QLabel("WATCHED DROPZONE FOLDER")
        watch_hdr.setObjectName("SectionHeading")
        layout.addWidget(watch_hdr)

        self.watch_folder_cb = QCheckBox("Automatically compress files dropped into a designated watch folder")
        self.watch_folder_cb.setChecked(bool(self._config.get("watch_folder_enabled", False)))
        layout.addWidget(self.watch_folder_cb)

        watch_path_row = QHBoxLayout()
        self.watch_folder_edit = QLineEdit()
        self.watch_folder_edit.setPlaceholderText("Select folder to watch (e.g., ~/Downloads/Dropzone)…")
        self.watch_folder_edit.setText(str(self._config.get("watch_folder_path", "") or ""))
        browse_watch_btn = QPushButton("Browse…")
        browse_watch_btn.clicked.connect(self._browse_watch_folder)
        clear_watch_btn = QPushButton("Clear")
        clear_watch_btn.clicked.connect(lambda: self.watch_folder_edit.clear())
        watch_path_row.addWidget(self.watch_folder_edit, 1)
        watch_path_row.addWidget(browse_watch_btn)
        watch_path_row.addWidget(clear_watch_btn)
        layout.addLayout(watch_path_row)

        self.replace_original_cb = QCheckBox("Replace original files (safely moves to OS Trash with Undo support)")
        self.replace_original_cb.setChecked(bool(self._config.get("safe_replace_original", False)))
        layout.addWidget(self.replace_original_cb)

        safety_note = QLabel(
            "Safety guarantee: SMOL writes to temporary files first and never overwrites original files."
        )
        safety_note.setObjectName("SubtitleLabel")
        safety_note.setWordWrap(True)
        layout.addWidget(safety_note)
        layout.addStretch()
        return widget

    def _sync_custom_key_visibility(self) -> None:
        is_custom = self.key_combo.currentData() == "custom"
        self.custom_key_widget.setVisible(is_custom)

    def _toggle_key_capture(self, checked: bool) -> None:
        if checked:
            self.capture_key_btn.setText("Listening…")
            self.grabKeyboard()
        else:
            self.capture_key_btn.setText("Press Key…")
            self.releaseKeyboard()

    def _release_capture_if_active(self) -> None:
        if hasattr(self, "capture_key_btn") and self.capture_key_btn.isChecked():
            self.capture_key_btn.setChecked(False)
            self._toggle_key_capture(False)

    def done(self, result: int) -> None:
        self._release_capture_if_active()
        super().done(result)

    def hideEvent(self, event) -> None:
        self._release_capture_if_active()
        super().hideEvent(event)

    def keyPressEvent(self, event) -> None:
        if hasattr(self, "capture_key_btn") and self.capture_key_btn.isChecked():
            key_code = event.key()
            if key_code == Qt.Key_Escape:
                self.capture_key_btn.setChecked(False)
                self._toggle_key_capture(False)
                event.accept()
                return
            mapped = self._qt_key_to_token(key_code, event.text())
            if mapped:
                self.custom_key_edit.setText(mapped)
            self.capture_key_btn.setChecked(False)
            self._toggle_key_capture(False)
            event.accept()
            return
        super().keyPressEvent(event)

    @staticmethod
    def _qt_key_to_token(key_code: int, text: str) -> str:
        special = {
            Qt.Key_Control: "ctrl",
            Qt.Key_Alt: "alt",
            Qt.Key_AltGr: "alt_gr",
            Qt.Key_Shift: "shift",
            Qt.Key_Meta: "super",
            Qt.Key_Super_L: "super_l",
            Qt.Key_Super_R: "super_r",
            Qt.Key_CapsLock: "caps_lock",
            Qt.Key_Tab: "tab",
            Qt.Key_Space: "space",
            Qt.Key_Return: "enter",
            Qt.Key_Enter: "enter",
            Qt.Key_Backspace: "backspace",
            Qt.Key_Delete: "delete",
            Qt.Key_Insert: "insert",
            Qt.Key_Home: "home",
            Qt.Key_End: "end",
            Qt.Key_PageUp: "page_up",
            Qt.Key_PageDown: "page_down",
        }
        if key_code in special:
            return special[key_code]
        if Qt.Key_F1 <= key_code <= Qt.Key_F20:
            return f"f{key_code - Qt.Key_F1 + 1}"
        if text and text.strip():
            return normalize_trigger_key(text.strip())
        return ""

    def _browse_output_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Choose Output Folder")
        if chosen:
            self.output_dir_edit.setText(str(Path(chosen)))

    def _browse_watch_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Select Dropzone Folder to Watch",
            self.watch_folder_edit.text() or str(Path.home()),
        )
        if chosen:
            self.watch_folder_edit.setText(str(Path(chosen)))

    def updated_config(self) -> Dict[str, Any]:
        """Collect validated dictionary of updated user preferences."""
        cfg = deepcopy(self._config)
        selected_key = self.key_combo.currentData()
        if selected_key == "custom":
            cfg["trigger_key"] = normalize_trigger_key(self.custom_key_edit.text())
        else:
            cfg["trigger_key"] = normalize_trigger_key(str(selected_key))
        cfg.pop("activation_key", None)
        cfg["dwell_ms"] = int(self.dwell_spin.value())
        cfg["donut_scale"] = round(float(self.donut_size_slider.value()) / 100.0, 2)
        cfg["theme"] = self.theme_combo.currentData()
        cfg["output_suffix"] = self.suffix_edit.text().strip() or "_smol"
        cfg["output_directory"] = self.output_dir_edit.text().strip()
        cfg["show_notifications"] = self.notifications_cb.isChecked()
        cfg["enable_sounds"] = self.sounds_cb.isChecked()
        cfg["watch_folder_enabled"] = self.watch_folder_cb.isChecked()
        cfg["watch_folder_path"] = self.watch_folder_edit.text().strip()
        cfg["safe_replace_original"] = self.replace_original_cb.isChecked()
        cfg["image"] = self.image_tab.to_dict()
        cfg["pdf"] = self.pdf_tab.to_dict()
        cfg["document"] = self.document_tab.to_dict()
        cfg["media"] = self.media_tab.to_dict()
        for media_key in ("image", "pdf", "document", "media"):
            sec = cfg[media_key]
            if sec.get("preset") == "Custom":
                cfg["custom_target"] = {
                    "value": float(sec["custom_value"]),
                    "unit": str(sec["custom_unit"]).upper(),
                    "target_bytes": int(sec["target_bytes"]),
                    "configured": True,
                }
                break
        return cfg

    def trigger_key_display(self) -> str:
        """Return display label for the currently selected trigger key."""
        selected_key = self.key_combo.currentData()
        raw = self.custom_key_edit.text() if selected_key == "custom" else str(selected_key)
        return format_trigger_key_label(raw)
