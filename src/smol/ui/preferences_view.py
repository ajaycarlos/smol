"""Preferences and compression defaults dialog for SMOL."""

from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, Optional

from PyQt5.QtCore import Qt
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
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from smol.config.defaults import DEFAULT_DWELL_MS, TARGET_PRESETS
from smol.config.store import (
    compute_target_bytes,
    format_trigger_key_label,
    normalize_trigger_key,
)
from smol.utils.binary_resolver import get_ghostscript_info


class _MediaSettingsTab(QWidget):
    """Reusable settings panel for either Images or PDFs."""

    def __init__(
        self,
        section_data: Dict[str, Any],
        is_image: bool,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.is_image = is_image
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
        if self.is_image:
            self.preserve_meta_cb = QCheckBox("Preserve EXIF camera metadata (increases file size slightly)")
            self.preserve_meta_cb.setChecked(bool(data.get("preserve_metadata", False)))
            layout.addWidget(self.preserve_meta_cb)
        else:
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

        layout.addStretch()
        self.target_mode_radio.toggled.connect(self._sync_enabled_state)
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


class PreferencesView(QDialog):
    """Preferences configuration window."""

    def __init__(self, config: Dict[str, Any], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._config = deepcopy(config)
        self.setWindowTitle("SMOL Preferences")
        self.setMinimumSize(540, 440)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        tabs = QTabWidget()
        self.image_tab = _MediaSettingsTab(self._config.get("image", {}), is_image=True)
        self.pdf_tab = _MediaSettingsTab(self._config.get("pdf", {}), is_image=False)
        self.general_tab = self._build_general_tab()

        tabs.addTab(self.image_tab, "Images")
        tabs.addTab(self.pdf_tab, "PDFs")
        tabs.addTab(self.general_tab, "General & Hotkey")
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
        cfg["theme"] = self.theme_combo.currentData()
        cfg["output_suffix"] = self.suffix_edit.text().strip() or "_smol"
        cfg["output_directory"] = self.output_dir_edit.text().strip()
        cfg["show_notifications"] = self.notifications_cb.isChecked()
        cfg["image"] = self.image_tab.to_dict()
        cfg["pdf"] = self.pdf_tab.to_dict()
        for media_key in ("image", "pdf"):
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
