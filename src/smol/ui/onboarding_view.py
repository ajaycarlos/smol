"""First-run onboarding view explaining the 'Hold. Drag. Drop. SMOL.' workflow."""

from copy import deepcopy
from typing import Any, Dict, Optional

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from smol.config.defaults import TARGET_PRESETS, TRIGGER_KEYS
from smol.config.store import (
    compute_target_bytes,
    format_trigger_key_label,
    normalize_trigger_key,
)
from smol.ui.main_window import BrandDonutMark


class OnboardingView(QDialog):
    """Concise 4-step visual guide and instant preset setup with zero accounts."""

    def __init__(self, config: Dict[str, Any], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._config = deepcopy(config)
        self.setWindowTitle("Welcome to SMOL")
        self.setMinimumWidth(540)
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 20)
        layout.setSpacing(16)

        brand_hdr = QHBoxLayout()
        brand_hdr.setSpacing(12)
        brand_hdr.addWidget(BrandDonutMark(size=40), 0, Qt.AlignVCenter)
        header = QLabel("Hold. Drag. Drop. SMOL.")
        header.setObjectName("TitleLabel")
        brand_hdr.addWidget(header, 1, Qt.AlignVCenter)
        layout.addLayout(brand_hdr)

        sub = QLabel(
            "Instant, local-first compression for images (JPG, PNG, WEBP, AVIF, GIF, TIFF), "
            "PDFs, Office docs & EPUBs, SVG, ZIPs, and audio/video. "
            "No accounts, no uploads, and your originals are never overwritten."
        )
        sub.setObjectName("SubtitleLabel")
        sub.setWordWrap(True)
        layout.addWidget(sub)

        # 4-step visual guide
        steps_grid = QGridLayout()
        steps_grid.setSpacing(10)

        trigger_label = format_trigger_key_label(str(self._config.get("trigger_key", "ctrl")))
        steps = [
            ("1. Hold Key + Drag", f"Drag a file and hold {trigger_label} (~300 ms) to summon the donut without lasso conflicts."),
            ("2. Hover & Pick Size", "Approach the donut to fan out radial targets (50 KB – 1 MB or Smallest)."),
            ("3. Drop Into Ring", "Drop on a radial petal for that size, or the center for your default."),
            ("4. Get Smaller File", "Saved safely beside the original as <name>_<size>.<ext>."),
        ]

        for idx, (title_text, desc_text) in enumerate(steps):
            card = QFrame()
            card.setObjectName("Card")
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(12, 12, 12, 12)
            card_layout.setSpacing(4)

            t_lbl = QLabel(title_text)
            t_lbl.setStyleSheet("font-weight: 700; font-size: 13px;")
            d_lbl = QLabel(desc_text)
            d_lbl.setObjectName("SubtitleLabel")
            d_lbl.setWordWrap(True)

            card_layout.addWidget(t_lbl)
            card_layout.addWidget(d_lbl)
            steps_grid.addWidget(card, idx // 2, idx % 2)

        layout.addLayout(steps_grid)

        # Interactive First-Run Playground / Sandbox
        sandbox_card = QFrame()
        sandbox_card.setObjectName("Card")
        sandbox_card.setStyleSheet("background-color: #141724; border: 1px solid #2a2e45; border-radius: 8px;")
        sb_layout = QVBoxLayout(sandbox_card)
        sb_layout.setContentsMargins(14, 12, 14, 12)
        sb_layout.setSpacing(8)

        sb_title = QLabel("INTERACTIVE SANDBOX PLAYGROUND")
        sb_title.setObjectName("SectionHeading")
        sb_layout.addWidget(sb_title)

        sb_desc = QLabel(
            "Try SMOL right now in this sandbox! Click 'Simulate Drag (Sample 2.4 MB)' to experience the donut interaction:"
        )
        sb_desc.setObjectName("SubtitleLabel")
        sb_desc.setWordWrap(True)
        sb_layout.addWidget(sb_desc)

        sim_row = QHBoxLayout()
        self.sim_btn = QPushButton("Simulate Drag (Sample 2.4 MB) 🖼")
        self.sim_btn.setStyleSheet("font-weight: 600; padding: 6px 12px;")
        sim_row.addWidget(self.sim_btn)

        self.sim_status = QLabel("Ready — click to test drop")
        self.sim_status.setStyleSheet("color: #94a3b8; font-size: 12px;")
        sim_row.addWidget(self.sim_status, 1)
        sb_layout.addLayout(sim_row)

        self.sim_petals_row = QHBoxLayout()
        self.sim_petals_row.setSpacing(6)
        self._sim_buttons = []
        for p_label, p_reduction in (("50 KB", "-98%"), ("100 KB", "-96%"), ("200 KB", "-92%"), ("500 KB", "-79%"), ("1 MB", "-58%")):
            p_btn = QPushButton(f"{p_label}\n{p_reduction}")
            p_btn.setStyleSheet(
                "QPushButton { background-color: #1e2338; color: #e2e8f0; border: 1px solid #3b4268; border-radius: 6px; padding: 4px; font-size: 11px; font-weight: 700; }"
                "QPushButton:hover { background-color: #064e3b; color: #34d399; border-color: #10b981; }"
            )
            p_btn.setEnabled(False)
            p_btn.clicked.connect(lambda _, lbl=p_label, red=p_reduction: self._on_sim_petal_clicked(lbl, red))
            self.sim_petals_row.addWidget(p_btn)
            self._sim_buttons.append(p_btn)
        sb_layout.addLayout(self.sim_petals_row)

        self.sim_btn.clicked.connect(self._on_sim_drag_clicked)
        layout.addWidget(sandbox_card)

        # Instant preset setup
        setup_card = QFrame()
        setup_card.setObjectName("Card")
        setup_layout = QGridLayout(setup_card)
        setup_layout.setContentsMargins(14, 12, 14, 12)
        setup_layout.setSpacing(10)

        setup_title = QLabel("QUICK SETUP")
        setup_title.setObjectName("SectionHeading")
        setup_layout.addWidget(setup_title, 0, 0, 1, 2)

        setup_layout.addWidget(QLabel("Trigger key:"), 1, 0)
        self.key_combo = QComboBox()
        for key_token in TRIGGER_KEYS:
            self.key_combo.addItem(format_trigger_key_label(key_token), key_token)
        current_key = normalize_trigger_key(self._config.get("trigger_key", "ctrl"))
        idx = self.key_combo.findData(current_key)
        if idx >= 0:
            self.key_combo.setCurrentIndex(idx)
        setup_layout.addWidget(self.key_combo, 1, 1)

        self.conflict_hint_lbl = QLabel()
        self.conflict_hint_lbl.setObjectName("SubtitleLabel")
        self.conflict_hint_lbl.setWordWrap(True)
        self.key_combo.currentIndexChanged.connect(self._update_conflict_hint)
        setup_layout.addWidget(self.conflict_hint_lbl, 2, 0, 1, 2)
        self._update_conflict_hint()

        setup_layout.addWidget(QLabel("Default image target:"), 3, 0)
        self.img_preset_combo = QComboBox()
        for label, _ in TARGET_PRESETS:
            self.img_preset_combo.addItem(label)
        img_preset = self._config.get("image", {}).get("preset", "200 KB")
        img_idx = self.img_preset_combo.findText(img_preset)
        if img_idx >= 0:
            self.img_preset_combo.setCurrentIndex(img_idx)
        setup_layout.addWidget(self.img_preset_combo, 3, 1)

        setup_layout.addWidget(QLabel("Default PDF target:"), 4, 0)
        self.pdf_preset_combo = QComboBox()
        for label, _ in TARGET_PRESETS:
            self.pdf_preset_combo.addItem(label)
        pdf_preset = self._config.get("pdf", {}).get("preset", "500 KB")
        pdf_idx = self.pdf_preset_combo.findText(pdf_preset)
        if pdf_idx >= 0:
            self.pdf_preset_combo.setCurrentIndex(pdf_idx)
        setup_layout.addWidget(self.pdf_preset_combo, 4, 1)

        layout.addWidget(setup_card)

        # Footer buttons
        footer = QHBoxLayout()
        footer.addStretch()
        self.start_btn = QPushButton("Start Using SMOL")
        self.start_btn.setObjectName("PrimaryButton")
        self.start_btn.clicked.connect(self.accept)
        footer.addWidget(self.start_btn)
        layout.addLayout(footer)

    def _on_sim_drag_clicked(self) -> None:
        self.sim_status.setText("Petals active! Click a target size petal above:")
        self.sim_status.setStyleSheet("color: #38bdf8; font-weight: 600; font-size: 12px;")
        for btn in self._sim_buttons:
            btn.setEnabled(True)

    def _on_sim_petal_clicked(self, label: str, reduction: str) -> None:
        self.sim_status.setText(f"Done! Sample 2.4 MB → {label} ({reduction} saved safely)")
        self.sim_status.setStyleSheet("color: #34d399; font-weight: 700; font-size: 12px;")
        for btn in self._sim_buttons:
            btn.setEnabled(False)

    def _update_conflict_hint(self) -> None:
        key = str(self.key_combo.currentData())
        if key == "ctrl":
            self.conflict_hint_lbl.setText(
                "💡 Tip: 'Ctrl' is used by desktop lasso selections and clipboard shortcuts; "
                "SMOL uses a 300 ms dwell delay to avoid conflicts. If lasso conflicts occur, try Alt."
            )
        elif key == "alt":
            self.conflict_hint_lbl.setText(
                "💡 Tip: 'Alt' provides excellent isolation from desktop file manager selections on Linux and Windows."
            )
        elif key == "shift":
            self.conflict_hint_lbl.setText(
                "💡 Tip: 'Shift' is also used for range selections; hold firmly until the donut appears."
            )
        elif key == "super":
            self.conflict_hint_lbl.setText(
                "💡 Tip: 'Super' / Win key opens the start menu on a quick tap; hold down while dragging."
            )
        else:
            self.conflict_hint_lbl.setText("💡 Custom trigger key configured.")

    def updated_config(self) -> Dict[str, Any]:
        """Return updated config reflecting quick-setup selections."""
        cfg = deepcopy(self._config)
        cfg["trigger_key"] = normalize_trigger_key(str(self.key_combo.currentData()))
        cfg.pop("activation_key", None)
        cfg["first_run_completed"] = True

        img_preset = self.img_preset_combo.currentText()
        cfg["image"]["preset"] = img_preset
        cfg["image"]["target_bytes"] = compute_target_bytes(img_preset, 200, "KB")

        pdf_preset = self.pdf_preset_combo.currentText()
        cfg["pdf"]["preset"] = pdf_preset
        cfg["pdf"]["target_bytes"] = compute_target_bytes(pdf_preset, 500, "KB")
        return cfg
