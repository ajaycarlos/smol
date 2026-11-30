"""Guided 'Get Started' first-run onboarding view and interactive drag/drop tutorial.

Provides a clean, uncluttered 3-stage first launch experience before exposing
the full workspace:
  Stage 0: Brand entry screen (Logo, app name, core value identity, 'Get Started' action).
  Stage 1: Guided interactive drag & drop tutorial with sample file, modifier detection,
           radial donut target, and realistic compression workflow report.
  Stage 2: Final completion step with centered 'Start using SMOL ->' action.
"""

from copy import deepcopy
import math
from typing import Any, Dict, List, Optional, Tuple

from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QColor,
    QConicalGradient,
    QCursor,
    QDrag,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QFont,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from smol.config.store import format_trigger_key_label, normalize_trigger_key
from smol.ui.main_window import BrandDonutMark, BrandWordmarkLabel
from smol.utils.resources import load_brand_fonts


class DraggableSampleFile(QFrame):
    """Interactive sample file card that can be dragged into the donut target."""

    drag_started = pyqtSignal()

    def __init__(
        self,
        filename: str = "presentation_hero.jpg",
        filesize_str: str = "4.2 MB",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.filename = filename
        self.filesize_str = filesize_str
        self._drag_start_pos: Optional[QPointF] = None
        self._is_dragging = False
        self.setObjectName("SampleFileCard")
        self.setCursor(Qt.OpenHandCursor)
        self.setFixedSize(220, 76)
        self._build_ui()

    def _build_ui(self) -> None:
        self.setStyleSheet(
            "#SampleFileCard {"
            "  background-color: #1a1e30;"
            "  border: 2px dashed #4f46e5;"
            "  border-radius: 10px;"
            "}"
            "#SampleFileCard:hover {"
            "  background-color: #21263d;"
            "  border-color: #38bdf8;"
            "}"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(12)

        icon_lbl = QLabel("🖼️")
        icon_lbl.setStyleSheet("font-size: 26px; background: transparent;")
        layout.addWidget(icon_lbl)

        info_layout = QVBoxLayout()
        info_layout.setContentsMargins(0, 0, 0, 0)
        info_layout.setSpacing(2)

        self.name_lbl = QLabel(self.filename)
        self.name_lbl.setStyleSheet("font-size: 13px; font-weight: 700; color: #f1f5f9; background: transparent;")
        info_layout.addWidget(self.name_lbl)

        size_lbl = QLabel(f"{self.filesize_str} · Drag me")
        size_lbl.setStyleSheet("font-size: 11px; font-weight: 600; color: #38bdf8; background: transparent;")
        info_layout.addWidget(size_lbl)

        layout.addLayout(info_layout, 1)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if event.button() == Qt.LeftButton:
            self._drag_start_pos = event.localPos()
            self.setCursor(Qt.ClosedHandCursor)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        self.setCursor(Qt.OpenHandCursor)
        self._drag_start_pos = None
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if not (event.buttons() & Qt.LeftButton) or self._drag_start_pos is None:
            return
        dist = (event.localPos() - self._drag_start_pos).manhattanLength()
        if dist >= float(QApplication.startDragDistance()):
            self._execute_drag()

    def _execute_drag(self) -> None:
        self.drag_started.emit()
        from PyQt5.QtCore import QMimeData

        drag = QDrag(self)
        mime = QMimeData()
        mime.setText(f"sample:{self.filename}")
        mime.setData("application/x-smol-sample-file", self.filename.encode("utf-8"))
        drag.setMimeData(mime)

        pixmap = QPixmap(self.size())
        pixmap.fill(Qt.transparent)
        self.render(pixmap)
        drag.setPixmap(pixmap)
        drag.setHotSpot(self.rect().center())

        self.setCursor(Qt.ClosedHandCursor)
        drag.exec_(Qt.CopyAction)
        self.setCursor(Qt.OpenHandCursor)


class RadialPetalWidget(QPushButton):
    """Interactive radial petal target zone representing a target size."""

    dropped = pyqtSignal(str, str, str)  # target_label, target_size, reduction_pct

    def __init__(
        self,
        target_label: str,
        target_size: str,
        reduction_pct: str,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.target_label = target_label
        self.target_size = target_size
        self.reduction_pct = reduction_pct
        self._is_hovered = False
        self.setAcceptDrops(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(100, 56)
        self.setText(f"{target_label}\n{reduction_pct}")
        self._apply_style(highlighted=False)
        self.clicked.connect(self._on_clicked)

    def _apply_style(self, highlighted: bool = False) -> None:
        if highlighted:
            self.setStyleSheet(
                "QPushButton {"
                "  background-color: #064e3b;"
                "  color: #34d399;"
                "  border: 2px solid #10b981;"
                "  border-radius: 8px;"
                "  font-weight: 700;"
                "  font-size: 11px;"
                "  padding: 4px;"
                "}"
            )
        else:
            self.setStyleSheet(
                "QPushButton {"
                "  background-color: #1a1e30;"
                "  color: #e2e8f0;"
                "  border: 1px solid #3b4268;"
                "  border-radius: 8px;"
                "  font-weight: 700;"
                "  font-size: 11px;"
                "  padding: 4px;"
                "}"
                "QPushButton:hover {"
                "  background-color: #1e2640;"
                "  border-color: #38bdf8;"
                "  color: #38bdf8;"
                "}"
            )

    def _on_clicked(self) -> None:
        self.dropped.emit(self.target_label, self.target_size, self.reduction_pct)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # type: ignore[override]
        self._is_hovered = True
        self._apply_style(highlighted=True)
        event.acceptProposedAction()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # type: ignore[override]
        event.acceptProposedAction()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:  # type: ignore[override]
        self._is_hovered = False
        self._apply_style(highlighted=False)

    def dropEvent(self, event: QDropEvent) -> None:  # type: ignore[override]
        self._is_hovered = False
        self._apply_style(highlighted=False)
        event.acceptProposedAction()
        self.dropped.emit(self.target_label, self.target_size, self.reduction_pct)


class InteractiveDonutArena(QFrame):
    """Interactive arena demonstrating the 'Hold Ctrl + Drag -> Drop into Donut' interaction."""

    compression_completed = pyqtSignal(dict)

    def __init__(
        self,
        trigger_key: str = "ctrl",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.trigger_key = normalize_trigger_key(trigger_key)
        self.trigger_label = format_trigger_key_label(self.trigger_key)
        self.setObjectName("InteractiveDonutArena")
        self.setAcceptDrops(True)
        self.is_compressed = False
        self.last_result: Dict[str, Any] = {}
        self._build_ui()

    def _build_ui(self) -> None:
        self.setStyleSheet(
            "#InteractiveDonutArena {"
            "  background-color: #121524;"
            "  border: 1px solid #232942;"
            "  border-radius: 12px;"
            "}"
        )
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(20, 16, 20, 16)
        self.layout.setSpacing(14)

        # Instruction / key detector banner
        self.status_bar = QFrame()
        self.status_bar.setStyleSheet("background-color: #181d33; border-radius: 6px; padding: 6px;")
        sb_layout = QHBoxLayout(self.status_bar)
        sb_layout.setContentsMargins(8, 4, 8, 4)

        self.key_indicator = QLabel(f"⌨️ Hold {self.trigger_label} while dragging:")
        self.key_indicator.setStyleSheet("font-size: 12px; font-weight: 700; color: #818cf8;")
        sb_layout.addWidget(self.key_indicator)

        self.hint_status = QLabel("Radial donut appears automatically!")
        self.hint_status.setStyleSheet("font-size: 12px; color: #94a3b8;")
        sb_layout.addWidget(self.hint_status, 1)
        self.layout.addWidget(self.status_bar)

        # Center stage: Split between Draggable Sample File and Donut Drop Target
        self.stage_layout = QHBoxLayout()
        self.stage_layout.setSpacing(24)

        # Left column: sample file source
        left_col = QVBoxLayout()
        left_col.setSpacing(8)
        left_title = QLabel("1. DRAG SAMPLE FILE")
        left_title.setStyleSheet("font-size: 11px; font-weight: 700; color: #64748b; letter-spacing: 1px;")
        left_col.addWidget(left_title)

        self.sample_file = DraggableSampleFile("presentation_hero.jpg", "4.2 MB", self)
        self.sample_file.drag_started.connect(self._on_drag_started)
        left_col.addWidget(self.sample_file)

        drag_hint = QLabel("💡 Press and hold your mouse on the card to drag it.")
        drag_hint.setStyleSheet("font-size: 11px; color: #64748b;")
        drag_hint.setWordWrap(True)
        left_col.addWidget(drag_hint)
        left_col.addStretch(1)
        self.stage_layout.addLayout(left_col, 0)

        # Right column: radial donut target
        self.right_col = QVBoxLayout()
        self.right_col.setSpacing(8)
        right_title = QLabel("2. DROP ONTO A TARGET SIZE")
        right_title.setStyleSheet("font-size: 11px; font-weight: 700; color: #64748b; letter-spacing: 1px;")
        self.right_col.addWidget(right_title)

        # Donut target container
        self.donut_box = QFrame()
        self.donut_box.setStyleSheet(
            "background-color: #161b2e; border: 1px dashed #38bdf8; border-radius: 10px; min-height: 140px;"
        )
        self.donut_box_layout = QVBoxLayout(self.donut_box)
        self.donut_box_layout.setContentsMargins(12, 10, 12, 10)
        self.donut_box_layout.setSpacing(8)

        # Center donut emblem + petals row
        center_row = QHBoxLayout()
        center_row.setSpacing(12)
        center_row.addStretch(1)
        self.donut_mark = BrandDonutMark(size=44)
        center_row.addWidget(self.donut_mark, 0, Qt.AlignVCenter)

        petals_grid = QGridLayout()
        petals_grid.setSpacing(8)

        self.petal_200k = RadialPetalWidget("200 KB", "184.2 KB", "-95.6%")
        self.petal_500k = RadialPetalWidget("500 KB", "462.0 KB", "-89.0%")
        self.petal_1m = RadialPetalWidget("1 MB", "940.5 KB", "-77.6%")
        self.petal_smallest = RadialPetalWidget("Smallest", "98.4 KB", "-97.6%")

        for p_widget in (self.petal_200k, self.petal_500k, self.petal_1m, self.petal_smallest):
            p_widget.dropped.connect(self.trigger_compression)

        petals_grid.addWidget(self.petal_200k, 0, 0)
        petals_grid.addWidget(self.petal_500k, 0, 1)
        petals_grid.addWidget(self.petal_1m, 1, 0)
        petals_grid.addWidget(self.petal_smallest, 1, 1)

        center_row.addLayout(petals_grid)
        center_row.addStretch(1)
        self.donut_box_layout.addLayout(center_row)

        self.right_col.addWidget(self.donut_box, 1)
        self.stage_layout.addLayout(self.right_col, 1)
        self.layout.addLayout(self.stage_layout)

        # Bottom result container (hidden until drop occurs)
        self.result_card = QFrame()
        self.result_card.setObjectName("ResultCard")
        self.result_card.setStyleSheet(
            "#ResultCard {"
            "  background-color: #06281e;"
            "  border: 1px solid #059669;"
            "  border-radius: 8px;"
            "  padding: 10px;"
            "}"
        )
        self.result_layout = QHBoxLayout(self.result_card)
        self.result_layout.setContentsMargins(14, 8, 14, 8)
        self.result_layout.setSpacing(12)

        check_badge = QLabel("✓")
        check_badge.setStyleSheet(
            "color: #10b981; font-size: 20px; font-weight: 900; background: transparent;"
        )
        self.result_layout.addWidget(check_badge)

        self.result_text_lbl = QLabel()
        self.result_text_lbl.setStyleSheet(
            "font-size: 12px; color: #ecfdf5; font-weight: 600; background: transparent;"
        )
        self.result_layout.addWidget(self.result_text_lbl, 1)

        self.reset_btn = QPushButton("Try another size")
        self.reset_btn.setStyleSheet(
            "QPushButton { background-color: #064e3b; color: #6ee7b7; border: 1px solid #10b981; "
            "border-radius: 6px; font-size: 11px; font-weight: 600; padding: 4px 10px; }"
            "QPushButton:hover { background-color: #047857; color: #ffffff; }"
        )
        self.reset_btn.clicked.connect(self.reset_demo)
        self.result_layout.addWidget(self.reset_btn)

        self.result_card.setVisible(False)
        self.layout.addWidget(self.result_card)

    def _on_drag_started(self) -> None:
        mods = QApplication.keyboardModifiers()
        is_mod_held = False
        if self.trigger_key == "alt":
            is_mod_held = bool(mods & Qt.AltModifier)
        elif self.trigger_key == "shift":
            is_mod_held = bool(mods & Qt.ShiftModifier)
        elif self.trigger_key == "super":
            is_mod_held = bool(mods & Qt.MetaModifier)
        else:
            is_mod_held = bool(mods & Qt.ControlModifier)

        if is_mod_held:
            self.hint_status.setText(f"✨ {self.trigger_label} key detected! Target petals armed.")
            self.hint_status.setStyleSheet("font-size: 12px; font-weight: 700; color: #34d399;")
        else:
            self.hint_status.setText("🎯 Donut target ready — drop onto any size target!")
            self.hint_status.setStyleSheet("font-size: 12px; font-weight: 700; color: #38bdf8;")

        self.donut_box.setStyleSheet(
            "background-color: #19223c; border: 2px solid #38bdf8; border-radius: 10px; min-height: 140px;"
        )

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # type: ignore[override]
        self._on_drag_started()
        event.acceptProposedAction()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # type: ignore[override]
        event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # type: ignore[override]
        # Default drop onto 200 KB if dropped on container background
        event.acceptProposedAction()
        self.trigger_compression("200 KB", "184.2 KB", "-95.6%")

    def trigger_compression(self, target_label: str, target_size: str, reduction_pct: str) -> None:
        """Simulate realistic compression workflow and reveal results."""
        self.is_compressed = True
        out_name = f"presentation_hero_{target_label.lower().replace(' ', '')}.jpg"
        self.last_result = {
            "original_name": "presentation_hero.jpg",
            "original_size": "4.2 MB",
            "output_name": out_name,
            "compressed_size": target_size,
            "reduction": reduction_pct,
            "target": target_label,
            "duration": "0.04s",
        }

        self.result_text_lbl.setText(
            f"<b>{out_name}</b> · 4.2 MB → <b>{target_size}</b> ({reduction_pct}) in 0.04s<br>"
            "<span style='color: #6ee7b7; font-size: 11px;'>"
            "✓ Saved beside original · Original file untouched · 100% Offline</span>"
        )
        self.result_card.setVisible(True)
        self.donut_box.setStyleSheet(
            "background-color: #121e25; border: 1px solid #10b981; border-radius: 10px; min-height: 140px;"
        )
        self.hint_status.setText("🎉 Compression successful! Ready for real files.")
        self.hint_status.setStyleSheet("font-size: 12px; font-weight: 700; color: #34d399;")
        self.compression_completed.emit(self.last_result)

    def reset_demo(self) -> None:
        self.is_compressed = False
        self.result_card.setVisible(False)
        self.donut_box.setStyleSheet(
            "background-color: #161b2e; border: 1px dashed #38bdf8; border-radius: 10px; min-height: 140px;"
        )
        self.hint_status.setText("Radial donut appears automatically!")
        self.hint_status.setStyleSheet("font-size: 12px; color: #94a3b8;")


class OnboardingView(QDialog):
    """Clean, guided 3-stage 'Get Started' onboarding view and interactive tutorial."""

    def __init__(self, config: Dict[str, Any], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._config = deepcopy(config)
        load_brand_fonts()
        self.setWindowTitle("Welcome to SMOL")
        self.setMinimumSize(680, 520)
        self.resize(720, 540)
        self._build_ui()

    @property
    def current_page_index(self) -> int:
        return self.stack.currentIndex()

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.stack = QStackedWidget()
        self.entry_page = self._build_entry_page()
        self.tutorial_page = self._build_tutorial_page()
        self.final_page = self._build_final_page()

        self.stack.addWidget(self.entry_page)
        self.stack.addWidget(self.tutorial_page)
        self.stack.addWidget(self.final_page)

        root_layout.addWidget(self.stack, 1)

    def _build_entry_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(40, 48, 40, 40)
        layout.setSpacing(20)
        layout.addStretch(1)

        # Centered Brand Lockup
        logo_box = QHBoxLayout()
        logo_box.addStretch(1)
        self.entry_donut = BrandDonutMark(size=68)
        logo_box.addWidget(self.entry_donut)
        logo_box.addStretch(1)
        layout.addLayout(logo_box)

        # SMOL Wordmark
        title_box = QHBoxLayout()
        title_box.addStretch(1)
        self.entry_wordmark = BrandWordmarkLabel()
        self.entry_wordmark.setFixedHeight(34)
        self.entry_wordmark.setMinimumWidth(110)
        title_box.addWidget(self.entry_wordmark)
        title_box.addStretch(1)
        layout.addLayout(title_box)

        # Tagline & Value proposition
        tagline = QLabel("Hold. Drag. Drop. SMOL.")
        tagline.setAlignment(Qt.AlignCenter)
        tagline.setStyleSheet("font-size: 16px; font-weight: 800; color: #f8fafc;")
        layout.addWidget(tagline)

        value_desc = QLabel(
            "The instant, local-first file compressor.\n"
            "Shrink images, PDFs, Office docs, videos, and archives right from your cursor.\n"
            "Zero cloud uploads, 100% offline, and your originals are always preserved."
        )
        value_desc.setAlignment(Qt.AlignCenter)
        value_desc.setStyleSheet("font-size: 13px; color: #94a3b8; line-height: 1.5;")
        value_desc.setWordWrap(True)
        layout.addWidget(value_desc)

        layout.addSpacing(16)

        # Primary Get Started action button
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.get_started_btn = QPushButton("Get Started  →")
        self.get_started_btn.setObjectName("PrimaryButton")
        self.get_started_btn.setCursor(Qt.PointingHandCursor)
        self.get_started_btn.setStyleSheet(
            "QPushButton {"
            "  background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #6366f1, stop:1 #38bdf8);"
            "  color: #ffffff;"
            "  font-size: 15px;"
            "  font-weight: 700;"
            "  padding: 12px 36px;"
            "  border-radius: 8px;"
            "  border: none;"
            "}"
            "QPushButton:hover {"
            "  background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4f46e5, stop:1 #0ea5e9);"
            "}"
        )
        self.get_started_btn.clicked.connect(lambda: self.stack.setCurrentIndex(1))
        btn_row.addWidget(self.get_started_btn)
        btn_row.addStretch(1)
        layout.addLayout(btn_row)

        layout.addStretch(1)
        return page

    def _build_tutorial_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(32, 28, 32, 24)
        layout.setSpacing(16)

        # Header
        hdr_row = QHBoxLayout()
        hdr_mark = BrandDonutMark(size=32)
        hdr_row.addWidget(hdr_mark)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        tut_title = QLabel("Quick Interactive Tutorial")
        tut_title.setStyleSheet("font-size: 16px; font-weight: 800; color: #f8fafc;")
        title_col.addWidget(tut_title)

        trigger_key = str(self._config.get("trigger_key", "ctrl"))
        trigger_lbl = format_trigger_key_label(trigger_key)
        tut_sub = QLabel(
            f"Hold <b>{trigger_lbl}</b>, drag the file onto a target petal, and release."
        )
        tut_sub.setStyleSheet("font-size: 12px; color: #94a3b8;")
        title_col.addWidget(tut_sub)
        hdr_row.addLayout(title_col, 1)
        layout.addLayout(hdr_row)

        # Interactive Arena
        self.arena = InteractiveDonutArena(trigger_key=trigger_key, parent=self)
        self.arena.compression_completed.connect(self._on_tutorial_compressed)
        layout.addWidget(self.arena, 1)

        # Footer actions
        footer = QHBoxLayout()
        footer.setSpacing(12)

        self.back_to_entry_btn = QPushButton("← Back")
        self.back_to_entry_btn.setStyleSheet(
            "QPushButton { background: transparent; color: #94a3b8; border: none; font-weight: 600; font-size: 13px; }"
            "QPushButton:hover { color: #f1f5f9; }"
        )
        self.back_to_entry_btn.clicked.connect(lambda: self.stack.setCurrentIndex(0))
        footer.addWidget(self.back_to_entry_btn)

        footer.addStretch(1)

        self.tutorial_next_btn = QPushButton("Continue  →")
        self.tutorial_next_btn.setObjectName("PrimaryButton")
        self.tutorial_next_btn.setCursor(Qt.PointingHandCursor)
        self.tutorial_next_btn.setStyleSheet(
            "QPushButton {"
            "  background-color: #6366f1;"
            "  color: #ffffff;"
            "  font-size: 13px;"
            "  font-weight: 700;"
            "  padding: 8px 22px;"
            "  border-radius: 6px;"
            "  border: none;"
            "}"
            "QPushButton:hover {"
            "  background-color: #4f46e5;"
            "}"
        )
        self.tutorial_next_btn.clicked.connect(lambda: self.stack.setCurrentIndex(2))
        footer.addWidget(self.tutorial_next_btn)
        layout.addLayout(footer)

        return page

    def _build_final_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(40, 48, 40, 40)
        layout.setSpacing(20)
        layout.addStretch(1)

        # Big success / brand mark
        badge_row = QHBoxLayout()
        badge_row.addStretch(1)
        badge_icon = BrandDonutMark(size=64)
        badge_row.addWidget(badge_icon)
        badge_row.addStretch(1)
        layout.addLayout(badge_row)

        all_set_title = QLabel("You're all set!")
        all_set_title.setAlignment(Qt.AlignCenter)
        all_set_title.setStyleSheet("font-size: 20px; font-weight: 800; color: #f8fafc;")
        layout.addWidget(all_set_title)

        trigger_lbl = format_trigger_key_label(str(self._config.get("trigger_key", "ctrl")))
        recap_card = QFrame()
        recap_card.setStyleSheet("background-color: #161a2e; border: 1px solid #283050; border-radius: 10px; padding: 14px;")
        rc_layout = QVBoxLayout(recap_card)
        rc_layout.setSpacing(8)

        steps = [
            ("1", f"Hold <b>{trigger_lbl}</b> and drag any file"),
            ("2", "Hover over the donut to pick your size target"),
            ("3", "Drop to compress instantly beside the original"),
        ]
        for num, text in steps:
            row = QHBoxLayout()
            row.setSpacing(10)
            n_lbl = QLabel(num)
            n_lbl.setStyleSheet(
                "background-color: #4f46e5; color: #ffffff; font-weight: 800; font-size: 12px; "
                "border-radius: 10px; min-width: 20px; max-width: 20px; min-height: 20px; max-height: 20px;"
            )
            n_lbl.setAlignment(Qt.AlignCenter)
            row.addWidget(n_lbl)
            t_lbl = QLabel(text)
            t_lbl.setStyleSheet("font-size: 13px; color: #cbd5e1;")
            row.addWidget(t_lbl, 1)
            rc_layout.addLayout(row)

        recap_box = QHBoxLayout()
        recap_box.addStretch(1)
        recap_box.addWidget(recap_card)
        recap_box.addStretch(1)
        layout.addLayout(recap_box)

        layout.addSpacing(12)

        # Centered 'Start using SMOL ->' button
        start_row = QHBoxLayout()
        start_row.addStretch(1)
        self.start_btn = QPushButton("Start using SMOL  →")
        self.start_btn.setObjectName("PrimaryButton")
        self.start_btn.setCursor(Qt.PointingHandCursor)
        self.start_btn.setStyleSheet(
            "QPushButton {"
            "  background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #10b981, stop:1 #06b6d4);"
            "  color: #ffffff;"
            "  font-size: 15px;"
            "  font-weight: 800;"
            "  padding: 12px 38px;"
            "  border-radius: 8px;"
            "  border: none;"
            "}"
            "QPushButton:hover {"
            "  background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #059669, stop:1 #0891b2);"
            "}"
        )
        self.start_btn.clicked.connect(self.accept)
        start_row.addWidget(self.start_btn)
        start_row.addStretch(1)
        layout.addLayout(start_row)

        layout.addStretch(1)
        return page

    def _on_tutorial_compressed(self, result: Dict[str, Any]) -> None:
        """When compression succeeds in tutorial, brighten Continue button."""
        self.tutorial_next_btn.setStyleSheet(
            "QPushButton {"
            "  background-color: #10b981;"
            "  color: #ffffff;"
            "  font-size: 13px;"
            "  font-weight: 700;"
            "  padding: 8px 24px;"
            "  border-radius: 6px;"
            "  border: none;"
            "}"
            "QPushButton:hover {"
            "  background-color: #059669;"
            "}"
        )

    def simulate_tutorial_drop(self, target_label: str = "200 KB") -> None:
        """Helper to programmatically simulate tutorial drop for testing."""
        self.arena.trigger_compression(target_label, "184.2 KB", "-95.6%")

    def updated_config(self) -> Dict[str, Any]:
        """Return updated config marking first_run_completed = True."""
        cfg = deepcopy(self._config)
        cfg["first_run_completed"] = True
        return cfg
