"""Main desktop window for SMOL.

Minimal, high-contrast configuration & results window providing an integrated
fallback drop zone, file picker, live preset summary, platform hook status,
batch queue, and compression results.
"""

from pathlib import Path
from typing import Any, Dict, List, Optional

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QCloseEvent, QDragEnterEvent, QDragLeaveEvent, QDropEvent, QKeySequence
from PyQt5.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QShortcut,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from smol.config.store import format_trigger_key_label
from smol.platform.base import PlatformCapabilities
from smol.ui.batch_queue_view import BatchQueueView
from smol.ui.results_view import ResultsView
from smol.utils.formatting import format_bytes


class _DropZoneFrame(QFrame):
    """Minimal interactive drag-and-drop card inside the main window."""

    files_dropped = pyqtSignal(list)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("DropZone")
        self.setAcceptDrops(True)
        self.setProperty("dragActive", False)

    def _set_drag_active(self, active: bool) -> None:
        self.setProperty("dragActive", active)
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData() and event.mimeData().hasUrls():
            self._set_drag_active(True)
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self._set_drag_active(False)
        event.accept()

    def dropEvent(self, event: QDropEvent) -> None:
        self._set_drag_active(False)
        if not event.mimeData() or not event.mimeData().hasUrls():
            event.ignore()
            return
        paths = [
            Path(url.toLocalFile())
            for url in event.mimeData().urls()
            if url.isLocalFile() and url.toLocalFile()
        ]
        if paths:
            event.acceptProposedAction()
            self.files_dropped.emit(paths)
        else:
            event.ignore()


class MainWindow(QMainWindow):
    """Minimal desktop window for configuration, fallback drop, queue, and results."""

    files_submitted = pyqtSignal(list)
    preferences_requested = pyqtSignal()
    onboarding_requested = pyqtSignal()
    summon_donut_requested = pyqtSignal()
    minimized_to_tray = pyqtSignal()
    quit_requested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("SMOL — Hold. Drag. Drop.")
        self.setMinimumSize(640, 540)
        self.resize(700, 600)
        self._hide_on_close = False
        self._build_ui()

        # In-app shortcut fallback (useful on Wayland or when global hook is unavailable)
        summon_sc = QShortcut(QKeySequence("Ctrl+Shift+S"), self)
        summon_sc.activated.connect(self.summon_donut_requested.emit)
        quit_sc = QShortcut(QKeySequence("Ctrl+Q"), self)
        quit_sc.activated.connect(self.quit_requested.emit)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(14)

        # Header
        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_lbl = QLabel("SMOL")
        title_lbl.setObjectName("TitleLabel")
        self.tagline_lbl = QLabel("Hold Ctrl + Drag file → Drop into donut")
        self.tagline_lbl.setObjectName("SubtitleLabel")
        title_col.addWidget(title_lbl)
        title_col.addWidget(self.tagline_lbl)
        header.addLayout(title_col, 1)

        self.donut_btn = QPushButton("Summon Donut")
        self.donut_btn.setCheckable(True)
        self.donut_btn.setToolTip(
            "Pin or hide the floating drop donut (Ctrl+Shift+S). "
            "Use it to test the donut overlay or as a manual fallback when OS drag detection "
            "is restricted (e.g., on Wayland or elevated windows)."
        )
        self.donut_btn.clicked.connect(self.summon_donut_requested.emit)
        header.addWidget(self.donut_btn)

        self.guide_btn = QPushButton("Guide")
        self.guide_btn.setObjectName("GhostButton")
        self.guide_btn.clicked.connect(self.onboarding_requested.emit)
        header.addWidget(self.guide_btn)

        self.prefs_btn = QPushButton("Preferences")
        self.prefs_btn.setObjectName("PrimaryButton")
        self.prefs_btn.clicked.connect(self.preferences_requested.emit)
        header.addWidget(self.prefs_btn)
        root.addLayout(header)

        # Platform status / fallback notice banner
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
        root.addWidget(self.status_banner)

        # Drop zone + quick preset bar
        self.drop_zone = _DropZoneFrame()
        self.drop_zone.files_dropped.connect(self.files_submitted.emit)
        dz_layout = QVBoxLayout(self.drop_zone)
        dz_layout.setContentsMargins(20, 20, 20, 18)
        dz_layout.setSpacing(8)

        dz_title = QLabel("Drop JPG, PNG, WEBP, or PDF files here")
        dz_title.setAlignment(Qt.AlignCenter)
        dz_title.setStyleSheet("font-size: 15px; font-weight: 600;")
        dz_layout.addWidget(dz_title)

        self.preset_summary_lbl = QLabel("")
        self.preset_summary_lbl.setObjectName("SubtitleLabel")
        self.preset_summary_lbl.setAlignment(Qt.AlignCenter)
        dz_layout.addWidget(self.preset_summary_lbl)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        choose_btn = QPushButton("Choose Files…")
        choose_btn.clicked.connect(self._open_file_picker)
        btn_row.addWidget(choose_btn)
        btn_row.addStretch()
        dz_layout.addLayout(btn_row)

        self.donut_hint_lbl = QLabel(
            "Manual fallback / test: click Summon Donut (Ctrl+Shift+S) to pin the floating target on screen."
        )
        self.donut_hint_lbl.setObjectName("SubtitleLabel")
        self.donut_hint_lbl.setAlignment(Qt.AlignCenter)
        self.donut_hint_lbl.setWordWrap(True)
        dz_layout.addWidget(self.donut_hint_lbl)
        root.addWidget(self.drop_zone)

        # Tabs for Results & Batch Queue
        self.tabs = QTabWidget()
        self.results_view = ResultsView()
        self.queue_view = BatchQueueView()
        self.tabs.addTab(self.results_view, "Results")
        self.tabs.addTab(self.queue_view, "Batch Queue")
        root.addWidget(self.tabs, 1)

    def _open_file_picker(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Select Images or PDFs to Compress",
            "",
            "Supported Files (*.jpg *.jpeg *.png *.webp *.pdf);;Images (*.jpg *.jpeg *.png *.webp);;PDF Documents (*.pdf);;All Files (*)",
        )
        if files:
            self.files_submitted.emit([Path(f) for f in files])

    def update_config_summary(self, config: Dict[str, Any]) -> None:
        key_label = format_trigger_key_label(str(config.get("trigger_key", "ctrl")))
        dwell = int(config.get("dwell_ms", 300))
        self.tagline_lbl.setText(f"Hold {key_label} + Drag file ({dwell} ms) → Drop into donut")

        img = config.get("image", {})
        pdf = config.get("pdf", {})
        img_desc = (
            "Smallest reasonable"
            if img.get("mode") == "smallest"
            else f"≤ {format_bytes(int(img.get('target_bytes', 200000)))}"
        )
        pdf_desc = (
            "Smallest reasonable"
            if pdf.get("mode") == "smallest"
            else f"≤ {format_bytes(int(pdf.get('target_bytes', 500000)))}"
        )
        self.preset_summary_lbl.setText(
            f"Images: {img_desc} ({img.get('quality_preference', 'balanced').replace('_', ' ')})   •   "
            f"PDFs: {pdf_desc} ({pdf.get('quality_preference', 'balanced').replace('_', ' ')})"
        )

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
        """Synchronize Summon Donut button label and toggled state with overlay visibility."""
        self.donut_btn.blockSignals(True)
        self.donut_btn.setChecked(bool(visible))
        self.donut_btn.setText("Hide Donut" if visible else "Summon Donut")
        self.donut_btn.blockSignals(False)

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
        self.tabs.setCurrentWidget(self.queue_view)

    def switch_to_results_tab(self) -> None:
        self.tabs.setCurrentWidget(self.results_view)
