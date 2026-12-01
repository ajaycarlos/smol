"""Guided 'Get Started' first-run onboarding view and interactive drag/drop tutorial.

Provides a clean, cohesive, high-contrast 3-stage first launch experience before
exposing the full workspace:
  Stage 0: Brand entry screen (Donut mark, SMOL wordmark, concise value prop,
           'Get Started' primary action).
  Stage 1: Interactive Donut Tutorial:
           - Automated sample demo showing a file dragged, SMOL's radial donut
             blooming with target sizes, dropping onto a target, and a compressed
             output result appearing beside the original.
           - Hands-on interactive radial donut with sample files across formats
             (Image, PDF, Video, Archive).
           - In the tutorial, NO Ctrl key is required: simply dragging the sample
             file icon opens/activates the radial donut and accepts drops.
  Stage 2: Final completion screen with 3-step desktop workflow recap and a
           centered 'Start using SMOL ->' button.
"""

from copy import deepcopy
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QColor,
    QConicalGradient,
    QDrag,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QFont,
    QFontMetricsF,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PyQt5.QtWidgets import (
    QApplication,
    QButtonGroup,
    QDialog,
    QFrame,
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

# Canonical sample presets across supported formats (zero emoji glyphs for cross-OS fidelity)
SAMPLE_PRESETS: Dict[str, Dict[str, Any]] = {
    "image": {
        "badge": "IMG",
        "accent": "#38bdf8",
        "label": "Image",
        "filename": "presentation_hero.jpg",
        "filesize_str": "4.2 MB",
        "targets": [
            ("200 KB", "184.2 KB", "-95.6%"),
            ("500 KB", "462.0 KB", "-89.0%"),
            ("1 MB", "940.5 KB", "-77.6%"),
            ("Smallest", "98.4 KB", "-97.6%"),
        ],
    },
    "pdf": {
        "badge": "PDF",
        "accent": "#818cf8",
        "label": "PDF",
        "filename": "quarterly_report.pdf",
        "filesize_str": "12.8 MB",
        "targets": [
            ("500 KB", "488.0 KB", "-96.2%"),
            ("1 MB", "965.0 KB", "-92.5%"),
            ("2 MB", "1.8 MB", "-85.9%"),
            ("Smallest", "420.0 KB", "-96.7%"),
        ],
    },
    "video": {
        "badge": "MP4",
        "accent": "#22d3ee",
        "label": "Video",
        "filename": "product_demo.mp4",
        "filesize_str": "48.5 MB",
        "targets": [
            ("10 MB", "9.4 MB", "-80.6%"),
            ("25 MB", "23.8 MB", "-50.9%"),
            ("40 MB", "38.2 MB", "-21.2%"),
            ("Smallest", "7.8 MB", "-83.9%"),
        ],
    },
    "archive": {
        "badge": "ZIP",
        "accent": "#34d399",
        "label": "Archive",
        "filename": "project_bundle.zip",
        "filesize_str": "32.0 MB",
        "targets": [
            ("10 MB", "9.8 MB", "-69.4%"),
            ("15 MB", "14.2 MB", "-55.6%"),
            ("20 MB", "19.1 MB", "-40.3%"),
            ("Smallest", "8.9 MB", "-72.2%"),
        ],
    },
}


class SampleFileBadge(QWidget):
    """Crisp vector file-type icon rendered with QPainter (no OS emoji fallback issues)."""

    def __init__(
        self,
        badge_text: str = "IMG",
        accent_hex: str = "#38bdf8",
        size: int = 44,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._badge_text = badge_text
        self._accent = QColor(accent_hex)
        self.setFixedSize(size, size)

    def set_badge(self, badge_text: str, accent_hex: str) -> None:
        self._badge_text = badge_text
        self._accent = QColor(accent_hex)
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        pad = 3.0
        fold = 10.0

        # Document silhouette with dog-eared top-right corner
        doc = QPainterPath()
        doc.moveTo(pad + 4.0, pad)
        doc.lineTo(w - pad - fold, pad)
        doc.lineTo(w - pad, pad + fold)
        doc.lineTo(w - pad, h - pad - 4.0)
        doc.quadTo(w - pad, h - pad, w - pad - 4.0, h - pad)
        doc.lineTo(pad + 4.0, h - pad)
        doc.quadTo(pad, h - pad, pad, h - pad - 4.0)
        doc.lineTo(pad, pad + 4.0)
        doc.quadTo(pad, pad, pad + 4.0, pad)
        doc.closeSubpath()

        fill = QColor(self._accent)
        fill.setAlpha(32)
        painter.setBrush(fill)
        painter.setPen(QPen(self._accent, 1.5))
        painter.drawPath(doc)

        # Corner fold line
        painter.setPen(QPen(self._accent, 1.2))
        painter.drawLine(
            QPointF(w - pad - fold, pad),
            QPointF(w - pad - fold, pad + fold),
        )
        painter.drawLine(
            QPointF(w - pad - fold, pad + fold),
            QPointF(w - pad, pad + fold),
        )

        # Centered format badge text
        font = QFont("Cantarell")
        font.setPixelSize(10)
        font.setWeight(QFont.ExtraBold)
        painter.setFont(font)
        painter.setPen(self._accent.lighter(130))
        painter.drawText(
            QRectF(pad, pad + 10.0, w - 2.0 * pad, h - 2.0 * pad - 10.0),
            Qt.AlignCenter,
            self._badge_text,
        )


class DraggableSampleFile(QFrame):
    """Interactive sample file card that can be dragged into the radial donut (no Ctrl needed)."""

    drag_started = pyqtSignal()
    drag_finished = pyqtSignal()

    def __init__(
        self,
        filename: str = "presentation_hero.jpg",
        filesize_str: str = "4.2 MB",
        badge_text: str = "IMG",
        accent_hex: str = "#38bdf8",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.filename = filename
        self.filesize_str = filesize_str
        self.badge_text = badge_text
        self.accent_hex = accent_hex
        self._drag_start_pos: Optional[QPointF] = None
        self._is_highlighted = False
        self.setObjectName("SampleFileCard")
        self.setCursor(Qt.OpenHandCursor)
        self.setFixedSize(236, 84)
        self._build_ui()

    def _build_ui(self) -> None:
        self._apply_card_style(highlighted=False)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(12)

        self.file_badge = SampleFileBadge(self.badge_text, self.accent_hex, size=44, parent=self)
        layout.addWidget(self.file_badge)

        info_layout = QVBoxLayout()
        info_layout.setContentsMargins(0, 0, 0, 0)
        info_layout.setSpacing(4)

        self.name_lbl = QLabel(self.filename)
        self.name_lbl.setStyleSheet(
            "QLabel { font-size: 13px; font-weight: 700; color: #f8fafc; background: transparent; border: none; padding: 0px; }"
        )
        info_layout.addWidget(self.name_lbl)

        self.size_lbl = QLabel(f"{self.filesize_str}  ·  Drag to donut")
        self.size_lbl.setStyleSheet(
            "QLabel { font-size: 11px; font-weight: 600; color: #38bdf8; background: transparent; border: none; padding: 0px; }"
        )
        info_layout.addWidget(self.size_lbl)

        layout.addLayout(info_layout, 1)

    def _apply_card_style(self, highlighted: bool = False) -> None:
        self._is_highlighted = highlighted
        if highlighted:
            self.setStyleSheet(
                "QFrame#SampleFileCard {"
                "  background-color: #1c2640;"
                "  border: 2px solid #38bdf8;"
                "  border-radius: 12px;"
                "}"
            )
        else:
            self.setStyleSheet(
                "QFrame#SampleFileCard {"
                "  background-color: #161b2c;"
                "  border: 2px dashed #4f46e5;"
                "  border-radius: 12px;"
                "}"
                "QFrame#SampleFileCard:hover {"
                "  background-color: #1b2238;"
                "  border: 2px solid #38bdf8;"
                "}"
            )

    def set_highlighted(self, highlighted: bool) -> None:
        self._apply_card_style(highlighted)

    def set_sample(
        self,
        filename: str,
        filesize_str: str,
        badge_text: str = "IMG",
        accent_hex: str = "#38bdf8",
    ) -> None:
        self.filename = filename
        self.filesize_str = filesize_str
        self.badge_text = badge_text
        self.accent_hex = accent_hex
        self.file_badge.set_badge(badge_text, accent_hex)
        self.name_lbl.setText(filename)
        self.size_lbl.setText(f"{filesize_str}  ·  Drag to donut")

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
        self._drag_start_pos = None
        self.drag_finished.emit()


class RadialDonutCanvas(QWidget):
    """Interactive QPainter radial donut widget mirroring SMOL's signature overlay.

    Draws the glowing indigo-to-cyan core ring surrounded by 4 curved radial
    wedge petals (Top, Right, Bottom, Left) with zero overlapping cards.
    Accepts drags without any modifier key required, and also supports clicks
    and automated demo cursor animation.
    """

    target_activated = pyqtSignal(str, str, str)  # target_label, target_size, reduction_pct
    drag_entered = pyqtSignal()

    # 4 cardinal quadrants (centered at Top=270, Right=0, Bottom=90, Left=180 in screen coords,
    # or using Qt's 1/16 deg CCW where 90=Top, 0=Right, 270=Bottom, 180=Left)
    _PETAL_CENTERS_CW = (270.0, 0.0, 90.0, 180.0)
    _PETAL_SPAN_DEG = 78.0

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setMinimumSize(340, 268)
        self.setCursor(Qt.PointingHandCursor)

        self._targets: List[Tuple[str, str, str]] = list(SAMPLE_PRESETS["image"]["targets"])
        self._is_active = False
        self._is_success = False
        self._hovered_index: Optional[int] = None

        # Auto-demo animated drag ghost state (0.0 .. 1.0 progress)
        self._demo_ghost_visible = False
        self._demo_ghost_pos = QPointF(0.0, 0.0)
        self._demo_ghost_label = "presentation_hero.jpg"

    @property
    def is_active(self) -> bool:
        return self._is_active

    @property
    def hovered_index(self) -> Optional[int]:
        return self._hovered_index

    @property
    def targets(self) -> List[Tuple[str, str, str]]:
        return list(self._targets)

    def set_targets(self, targets: List[Tuple[str, str, str]]) -> None:
        self._targets = list(targets[:4])
        self._hovered_index = None
        self._is_success = False
        self.update()

    def set_active(self, active: bool) -> None:
        self._is_active = active
        if active:
            self._is_success = False
        self.update()

    def set_success(self, success: bool) -> None:
        self._is_success = success
        self._hovered_index = None
        self.update()

    def set_hovered_index(self, idx: Optional[int]) -> None:
        if self._hovered_index != idx:
            self._hovered_index = idx
            self.update()

    def set_demo_ghost(self, visible: bool, pos: Optional[QPointF] = None, label: str = "") -> None:
        self._demo_ghost_visible = visible
        if pos is not None:
            self._demo_ghost_pos = pos
        if label:
            self._demo_ghost_label = label
        self.update()

    def _center_and_radii(self) -> Tuple[float, float, float, float, float]:
        w = float(self.width())
        h = float(self.height())
        cx = w / 2.0
        cy = h / 2.0
        max_r = max(90.0, min(w, h) * 0.46)
        core_r = max_r * 0.27
        petal_in = core_r + max_r * 0.11
        petal_out = max_r
        return cx, cy, core_r, petal_in, petal_out

    def _hit_test_petal(self, pos: QPointF) -> Optional[int]:
        cx, cy, core_r, petal_in, petal_out = self._center_and_radii()
        dx = pos.x() - cx
        dy = pos.y() - cy
        dist = math.hypot(dx, dy)
        if dist < core_r * 0.7 or dist > petal_out + 12.0:
            return None

        # Angle clockwise from +X (0=Right, 90=Bottom, 180=Left, 270=Top)
        angle_deg = math.degrees(math.atan2(dy, dx)) % 360.0
        best_idx = None
        best_diff = 999.0
        for idx, center_deg in enumerate(self._PETAL_CENTERS_CW):
            diff = abs((angle_deg - center_deg + 180.0) % 360.0 - 180.0)
            if diff <= self._PETAL_SPAN_DEG * 0.55 and diff < best_diff:
                best_diff = diff
                best_idx = idx
        return best_idx

    def _petal_anchor_point(self, idx: int) -> QPointF:
        cx, cy, _, petal_in, petal_out = self._center_and_radii()
        mid_r = (petal_in + petal_out) * 0.5
        rad = math.radians(self._PETAL_CENTERS_CW[idx])
        return QPointF(cx + math.cos(rad) * mid_r, cy + math.sin(rad) * mid_r)

    def _build_wedge_path(
        self,
        cx: float,
        cy: float,
        r_in: float,
        r_out: float,
        center_cw_deg: float,
        span_deg: float,
    ) -> QPainterPath:
        # Convert CW screen angle (0=Right, 90=Down, 270=Up) to Qt CCW angle (0=Right, 90=Up)
        qt_center = -center_cw_deg
        qt_start = qt_center - span_deg / 2.0
        qt_end = qt_center + span_deg / 2.0

        outer_rect = QRectF(cx - r_out, cy - r_out, r_out * 2.0, r_out * 2.0)
        inner_rect = QRectF(cx - r_in, cy - r_in, r_in * 2.0, r_in * 2.0)

        # End angle of outer arc is qt_end (CCW), which corresponds to -qt_end in screen CW coords
        end_rad_cw = math.radians(-qt_end)
        p_in_end = QPointF(cx + math.cos(end_rad_cw) * r_in, cy + math.sin(end_rad_cw) * r_in)

        path = QPainterPath()
        path.arcMoveTo(outer_rect, qt_start)
        path.arcTo(outer_rect, qt_start, span_deg)
        path.lineTo(p_in_end)
        path.arcTo(inner_rect, qt_end, -span_deg)
        path.closeSubpath()
        return path

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # type: ignore[override]
        self._is_active = True
        self._is_success = False
        self._hovered_index = self._hit_test_petal(QPointF(event.pos()))
        self.drag_entered.emit()
        self.update()
        event.acceptProposedAction()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # type: ignore[override]
        self._hovered_index = self._hit_test_petal(QPointF(event.pos()))
        self.update()
        event.acceptProposedAction()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:  # type: ignore[override]
        self._hovered_index = None
        self.update()

    def dropEvent(self, event: QDropEvent) -> None:  # type: ignore[override]
        idx = self._hit_test_petal(QPointF(event.pos()))
        if idx is None:
            idx = 0
        self._hovered_index = None
        self._is_active = False
        event.acceptProposedAction()
        if 0 <= idx < len(self._targets):
            t = self._targets[idx]
            self.target_activated.emit(t[0], t[1], t[2])

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if not self._demo_ghost_visible:
            idx = self._hit_test_petal(event.localPos())
            self.set_hovered_index(idx)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        if not self._demo_ghost_visible:
            self.set_hovered_index(None)
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if event.button() == Qt.LeftButton:
            idx = self._hit_test_petal(event.localPos())
            if idx is not None and 0 <= idx < len(self._targets):
                t = self._targets[idx]
                self.target_activated.emit(t[0], t[1], t[2])
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        cx, cy, core_r, petal_in, petal_out = self._center_and_radii()

        # Ambient glow behind donut
        halo_r = petal_out * (1.12 if self._is_active else 1.0)
        halo = QRadialGradient(QPointF(cx, cy), halo_r)
        if self._is_success:
            halo.setColorAt(0.0, QColor(16, 185, 129, 55))
            halo.setColorAt(0.65, QColor(56, 189, 248, 22))
        elif self._is_active:
            halo.setColorAt(0.0, QColor(56, 189, 248, 65))
            halo.setColorAt(0.65, QColor(99, 102, 241, 28))
        else:
            halo.setColorAt(0.0, QColor(99, 102, 241, 40))
            halo.setColorAt(0.65, QColor(56, 189, 248, 12))
        halo.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(QPointF(cx, cy), halo_r, halo_r)

        # Draw 4 radial wedge petals
        for idx, (label, _size_str, reduction) in enumerate(self._targets):
            is_hov = self._hovered_index == idx
            r_in = petal_in - (2.0 if is_hov else 0.0)
            r_out = petal_out + (5.0 if is_hov else 0.0)
            wedge = self._build_wedge_path(
                cx,
                cy,
                r_in,
                r_out,
                self._PETAL_CENTERS_CW[idx],
                self._PETAL_SPAN_DEG,
            )

            if is_hov:
                fill_col = QColor("#064e3b")
                border_col = QColor("#10b981")
                border_w = 2.2
                title_col = QColor("#ecfdf5")
                sub_col = QColor("#34d399")
            elif self._is_active:
                fill_col = QColor("#1a243d")
                border_col = QColor("#38bdf8")
                border_w = 1.6
                title_col = QColor("#f8fafc")
                sub_col = QColor("#7dd3fc")
            elif self._is_success:
                fill_col = QColor("#112124")
                border_col = QColor("#059669")
                border_w = 1.3
                title_col = QColor("#e2e8f0")
                sub_col = QColor("#6ee7b7")
            else:
                fill_col = QColor("#151b2b")
                border_col = QColor("#2d3954")
                border_w = 1.3
                title_col = QColor("#f1f5f9")
                sub_col = QColor("#94a3b8")

            painter.setBrush(fill_col)
            painter.setPen(QPen(border_col, border_w))
            painter.drawPath(wedge)

            # Petal text at midpoint of wedge
            anchor = self._petal_anchor_point(idx)
            box = QRectF(anchor.x() - 40.0, anchor.y() - 18.0, 80.0, 36.0)

            f_title = QFont("Cantarell")
            f_title.setPixelSize(12)
            f_title.setWeight(QFont.ExtraBold)
            painter.setFont(f_title)
            painter.setPen(title_col)
            painter.drawText(
                QRectF(box.left(), box.top(), box.width(), 18.0),
                Qt.AlignCenter,
                label,
            )

            f_sub = QFont("Cantarell")
            f_sub.setPixelSize(10)
            f_sub.setWeight(QFont.Bold)
            painter.setFont(f_sub)
            painter.setPen(sub_col)
            painter.drawText(
                QRectF(box.left(), box.top() + 17.0, box.width(), 16.0),
                Qt.AlignCenter,
                reduction,
            )

        # Draw signature center donut core & ring
        thickness = max(6.0, core_r * (13.0 / 42.0))
        inner_r = max(8.0, core_r - thickness * 0.45)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#111626"))
        painter.drawEllipse(QPointF(cx, cy), inner_r, inner_r)

        ring_rect = QRectF(cx - core_r, cy - core_r, core_r * 2.0, core_r * 2.0)
        if self._is_success:
            ring_grad = QConicalGradient(QPointF(cx, cy), 42.0)
            ring_grad.setColorAt(0.0, QColor("#10b981"))
            ring_grad.setColorAt(0.5, QColor("#38bdf8"))
            ring_grad.setColorAt(1.0, QColor("#10b981"))
            painter.setPen(QPen(ring_grad, thickness, Qt.SolidLine, Qt.RoundCap))
        else:
            ring_grad = QConicalGradient(QPointF(cx, cy), 42.0)
            ring_grad.setColorAt(0.0, QColor("#6366f1"))
            ring_grad.setColorAt(0.5, QColor("#38bdf8"))
            ring_grad.setColorAt(1.0, QColor("#6366f1"))
            painter.setPen(QPen(ring_grad, thickness, Qt.SolidLine, Qt.RoundCap))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(ring_rect)

        # Center micro-label inside donut hole
        f_core = QFont("Cantarell")
        f_core.setPixelSize(9)
        f_core.setWeight(QFont.ExtraBold)
        painter.setFont(f_core)
        painter.setPen(QColor("#e2e8f0"))
        core_text = "DONE" if self._is_success else ("DROP" if self._is_active else "SMOL")
        painter.drawText(
            QRectF(cx - inner_r, cy - inner_r, inner_r * 2.0, inner_r * 2.0),
            Qt.AlignCenter,
            core_text,
        )

        # Draw animated auto-demo floating file ghost & pointer when active
        if self._demo_ghost_visible:
            gx = self._demo_ghost_pos.x()
            gy = self._demo_ghost_pos.y()

            # Offset pill below-right of cursor tip so the highlighted target text stays legible
            f_pill = QFont("Cantarell")
            f_pill.setPixelSize(10)
            f_pill.setWeight(QFont.Bold)
            painter.setFont(f_pill)
            fm = QFontMetricsF(f_pill)
            tw = min(134.0, fm.horizontalAdvance(self._demo_ghost_label) + 18.0)
            ghost_rect = QRectF(gx + 10.0, gy + 12.0, tw, 24.0)

            painter.setBrush(QColor(18, 25, 42, 240))
            painter.setPen(QPen(QColor("#38bdf8"), 1.5))
            painter.drawRoundedRect(ghost_rect, 7.0, 7.0)

            painter.setPen(QColor("#f8fafc"))
            elided = fm.elidedText(self._demo_ghost_label, Qt.ElideRight, tw - 12.0)
            painter.drawText(ghost_rect, Qt.AlignCenter, elided)

            # Small crisp pointer arrow at (gx, gy)
            arrow = QPainterPath()
            arrow.moveTo(gx, gy)
            arrow.lineTo(gx, gy + 14.0)
            arrow.lineTo(gx + 4.0, gy + 10.5)
            arrow.lineTo(gx + 10.0, gy + 10.5)
            arrow.closeSubpath()
            painter.setBrush(QColor("#ffffff"))
            painter.setPen(QPen(QColor("#0f172a"), 1.2))
            painter.drawPath(arrow)


class InteractiveDonutArena(QFrame):
    """Interactive tutorial arena: Auto-Demo -> Hands-On Drag & Drop without Ctrl."""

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
        self.current_format = "image"

        self._auto_demo_timer = QTimer(self)
        self._auto_demo_timer.timeout.connect(self._on_auto_demo_tick)
        self._auto_demo_tick_idx = 0
        self.is_demo_running = False

        self._build_ui()

    def _build_ui(self) -> None:
        self.setStyleSheet(
            "QFrame#InteractiveDonutArena {"
            "  background-color: #101421;"
            "  border: 1px solid #222a40;"
            "  border-radius: 14px;"
            "}"
        )
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(18, 14, 18, 14)
        self.layout.setSpacing(10)

        # Top banner: Clear tutorial prompt + Auto-Demo button
        self.status_bar = QFrame()
        self.status_bar.setObjectName("TutorialStatusBanner")
        self.status_bar.setStyleSheet(
            "QFrame#TutorialStatusBanner {"
            "  background-color: #161c2e;"
            "  border: 1px solid #26314a;"
            "  border-radius: 9px;"
            "}"
        )
        sb_layout = QHBoxLayout(self.status_bar)
        sb_layout.setContentsMargins(12, 8, 12, 8)
        sb_layout.setSpacing(10)

        self.no_ctrl_pill = QLabel("NO CTRL NEEDED")
        self.no_ctrl_pill.setStyleSheet(
            "QLabel {"
            "  background-color: #172554;"
            "  color: #38bdf8;"
            "  border: 1px solid #0284c7;"
            "  border-radius: 5px;"
            "  font-size: 10px;"
            "  font-weight: 800;"
            "  padding: 2px 7px;"
            "}"
        )
        sb_layout.addWidget(self.no_ctrl_pill)

        self.hint_status = QLabel("Drag the sample file onto any radial donut target.")
        self.hint_status.setStyleSheet(
            "QLabel { font-size: 12px; font-weight: 600; color: #e2e8f0; background: transparent; border: none; padding: 0px; }"
        )
        sb_layout.addWidget(self.hint_status, 1)

        self.demo_toggle_btn = QPushButton("▶ Replay Demo")
        self.demo_toggle_btn.setCursor(Qt.PointingHandCursor)
        self.demo_toggle_btn.setStyleSheet(
            "QPushButton {"
            "  background-color: #1d263f;"
            "  color: #7dd3fc;"
            "  border: 1px solid #38bdf8;"
            "  border-radius: 6px;"
            "  font-size: 11px;"
            "  font-weight: 700;"
            "  padding: 4px 10px;"
            "}"
            "QPushButton:hover {"
            "  background-color: #253152;"
            "  color: #ffffff;"
            "}"
        )
        self.demo_toggle_btn.clicked.connect(self.toggle_auto_demo)
        sb_layout.addWidget(self.demo_toggle_btn)

        self.layout.addWidget(self.status_bar)

        # Format selector row
        format_bar = QHBoxLayout()
        format_bar.setSpacing(8)
        fmt_lbl = QLabel("Sample file:")
        fmt_lbl.setStyleSheet(
            "QLabel { font-size: 12px; font-weight: 700; color: #94a3b8; background: transparent; border: none; padding: 0px; }"
        )
        format_bar.addWidget(fmt_lbl)

        self.format_btn_group = QButtonGroup(self)
        self.format_btn_group.setExclusive(True)
        self._format_buttons: Dict[str, QPushButton] = {}

        for fmt_key in ("image", "pdf", "video", "archive"):
            info = SAMPLE_PRESETS[fmt_key]
            btn = QPushButton(f"{info['label']} ({info['badge']})")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            if fmt_key == "image":
                btn.setChecked(True)
            btn.setStyleSheet(
                "QPushButton {"
                "  background-color: #151b2b;"
                "  color: #94a3b8;"
                "  border: 1px solid #26314a;"
                "  border-radius: 6px;"
                "  font-size: 11px;"
                "  font-weight: 600;"
                "  padding: 4px 11px;"
                "}"
                "QPushButton:checked {"
                "  background-color: #1e2945;"
                "  color: #38bdf8;"
                "  border: 1px solid #38bdf8;"
                "  font-weight: 700;"
                "}"
                "QPushButton:hover:!checked {"
                "  background-color: #1a2236;"
                "  color: #f8fafc;"
                "}"
            )
            btn.clicked.connect(lambda _checked, k=fmt_key: self.select_format(k))
            self.format_btn_group.addButton(btn)
            self._format_buttons[fmt_key] = btn
            format_bar.addWidget(btn)

        format_bar.addStretch(1)
        self.layout.addLayout(format_bar)

        # Main stage: Left sample card + Right RadialDonutCanvas
        self.stage_layout = QHBoxLayout()
        self.stage_layout.setSpacing(20)

        left_col = QVBoxLayout()
        left_col.setSpacing(10)
        left_col.addStretch(1)

        left_title = QLabel("1. DRAG SAMPLE FILE")
        left_title.setStyleSheet(
            "QLabel { font-size: 11px; font-weight: 800; color: #94a3b8; letter-spacing: 0.8px; background: transparent; border: none; }"
        )
        left_col.addWidget(left_title)

        self.sample_file = DraggableSampleFile(
            filename="presentation_hero.jpg",
            filesize_str="4.2 MB",
            badge_text="IMG",
            accent_hex="#38bdf8",
            parent=self,
        )
        self.sample_file.drag_started.connect(self._on_drag_started)
        self.sample_file.drag_finished.connect(self._on_drag_finished)
        left_col.addWidget(self.sample_file)

        drag_hint = QLabel(
            "Hold mouse & drag straight onto any donut petal.\n"
            "You can also click a petal directly."
        )
        drag_hint.setStyleSheet(
            "QLabel { font-size: 11px; color: #94a3b8; background: transparent; border: none; }"
        )
        drag_hint.setWordWrap(True)
        drag_hint.setMaximumWidth(236)
        left_col.addWidget(drag_hint)
        left_col.addStretch(1)
        self.stage_layout.addLayout(left_col, 0)

        # Right column: true radial donut
        self.right_col = QVBoxLayout()
        self.right_col.setSpacing(6)
        right_title = QLabel("2. DROP ONTO RADIAL DONUT TARGET")
        right_title.setStyleSheet(
            "QLabel { font-size: 11px; font-weight: 800; color: #94a3b8; letter-spacing: 0.8px; background: transparent; border: none; }"
        )
        self.right_col.addWidget(right_title)

        self.donut_box = QFrame()
        self.donut_box.setObjectName("DonutStageBox")
        self.donut_box.setStyleSheet(
            "QFrame#DonutStageBox {"
            "  background-color: #0d111c;"
            "  border: 1px dashed #2d3c5e;"
            "  border-radius: 12px;"
            "}"
        )
        db_layout = QVBoxLayout(self.donut_box)
        db_layout.setContentsMargins(8, 6, 8, 6)

        self.donut_canvas = RadialDonutCanvas(self.donut_box)
        self.donut_canvas.target_activated.connect(self.trigger_compression)
        self.donut_canvas.drag_entered.connect(self._on_drag_started)
        db_layout.addWidget(self.donut_canvas)

        self.right_col.addWidget(self.donut_box, 1)
        self.stage_layout.addLayout(self.right_col, 1)
        self.layout.addLayout(self.stage_layout, 1)

        # Bottom fixed-height bar switching cleanly between waiting prompt & side-by-side result
        self.bottom_stack = QStackedWidget()
        self.bottom_stack.setFixedHeight(74)

        self.waiting_card = QFrame()
        self.waiting_card.setObjectName("WaitingResultCard")
        self.waiting_card.setStyleSheet(
            "QFrame#WaitingResultCard {"
            "  background-color: #141928;"
            "  border: 1px solid #222a40;"
            "  border-radius: 10px;"
            "}"
        )
        w_lay = QHBoxLayout(self.waiting_card)
        w_lay.setContentsMargins(16, 10, 16, 10)
        self.waiting_lbl = QLabel(
            "Compressed output appears right here beside the original file once dropped."
        )
        self.waiting_lbl.setAlignment(Qt.AlignCenter)
        self.waiting_lbl.setStyleSheet(
            "QLabel { font-size: 12px; color: #94a3b8; background: transparent; border: none; }"
        )
        w_lay.addWidget(self.waiting_lbl)
        self.bottom_stack.addWidget(self.waiting_card)

        self.result_card = QFrame()
        self.result_card.setObjectName("ResultCard")
        self.result_card.setStyleSheet(
            "QFrame#ResultCard {"
            "  background-color: #06251c;"
            "  border: 1px solid #059669;"
            "  border-radius: 10px;"
            "}"
        )
        self.result_layout = QHBoxLayout(self.result_card)
        self.result_layout.setContentsMargins(14, 10, 14, 10)
        self.result_layout.setSpacing(12)

        # Original file card
        self.orig_badge = QFrame()
        self.orig_badge.setObjectName("OrigBadge")
        self.orig_badge.setStyleSheet(
            "QFrame#OrigBadge {"
            "  background-color: #0c1b18;"
            "  border: 1px solid #134e40;"
            "  border-radius: 8px;"
            "}"
        )
        orig_layout = QVBoxLayout(self.orig_badge)
        orig_layout.setContentsMargins(10, 6, 10, 6)
        orig_layout.setSpacing(2)
        self.orig_name_lbl = QLabel("presentation_hero.jpg")
        self.orig_name_lbl.setStyleSheet(
            "QLabel { font-size: 12px; font-weight: 700; color: #cbd5e1; background: transparent; border: none; }"
        )
        orig_layout.addWidget(self.orig_name_lbl)
        self.orig_size_lbl = QLabel("4.2 MB · Original (untouched)")
        self.orig_size_lbl.setStyleSheet(
            "QLabel { font-size: 11px; color: #94a3b8; background: transparent; border: none; }"
        )
        orig_layout.addWidget(self.orig_size_lbl)
        self.result_layout.addWidget(self.orig_badge, 1)

        arrow_lbl = QLabel("→")
        arrow_lbl.setStyleSheet(
            "QLabel { font-size: 18px; font-weight: 900; color: #10b981; background: transparent; border: none; }"
        )
        self.result_layout.addWidget(arrow_lbl)

        # Compressed output card
        self.comp_badge = QFrame()
        self.comp_badge.setObjectName("CompBadge")
        self.comp_badge.setStyleSheet(
            "QFrame#CompBadge {"
            "  background-color: #064e3b;"
            "  border: 1px solid #10b981;"
            "  border-radius: 8px;"
            "}"
        )
        comp_layout = QVBoxLayout(self.comp_badge)
        comp_layout.setContentsMargins(10, 6, 10, 6)
        comp_layout.setSpacing(2)
        self.comp_name_lbl = QLabel("presentation_hero_200kb.jpg")
        self.comp_name_lbl.setStyleSheet(
            "QLabel { font-size: 12px; font-weight: 800; color: #ffffff; background: transparent; border: none; }"
        )
        comp_layout.addWidget(self.comp_name_lbl)
        self.comp_size_lbl = QLabel("184.2 KB (-95.6%) in 0.04s · Saved beside original")
        self.comp_size_lbl.setStyleSheet(
            "QLabel { font-size: 11px; font-weight: 700; color: #6ee7b7; background: transparent; border: none; }"
        )
        comp_layout.addWidget(self.comp_size_lbl)
        self.result_layout.addWidget(self.comp_badge, 1)

        self.reset_btn = QPushButton("Try another sample")
        self.reset_btn.setCursor(Qt.PointingHandCursor)
        self.reset_btn.setStyleSheet(
            "QPushButton {"
            "  background-color: #065f46;"
            "  color: #ecfdf5;"
            "  border: 1px solid #10b981;"
            "  border-radius: 7px;"
            "  font-size: 11px;"
            "  font-weight: 700;"
            "  padding: 7px 12px;"
            "}"
            "QPushButton:hover {"
            "  background-color: #047857;"
            "  color: #ffffff;"
            "}"
        )
        self.reset_btn.clicked.connect(self.reset_demo)
        self.result_layout.addWidget(self.reset_btn)

        self.bottom_stack.addWidget(self.result_card)
        self.layout.addWidget(self.bottom_stack)

    def select_format(self, format_key: str) -> None:
        """Switch active sample file preset across Image, PDF, Video, and Archive."""
        if format_key not in SAMPLE_PRESETS:
            return
        self.stop_auto_demo()
        self.current_format = format_key
        if format_key in self._format_buttons:
            self._format_buttons[format_key].setChecked(True)
        info = SAMPLE_PRESETS[format_key]
        self.sample_file.set_sample(
            info["filename"],
            info["filesize_str"],
            info["badge"],
            info["accent"],
        )
        self.donut_canvas.set_targets(info["targets"])
        self.reset_demo()

    def _on_drag_started(self) -> None:
        """Activate the radial donut immediately on drag without needing Ctrl."""
        self.stop_auto_demo()
        self.donut_canvas.set_active(True)
        self.donut_box.setStyleSheet(
            "QFrame#DonutStageBox {"
            "  background-color: #11192e;"
            "  border: 2px solid #38bdf8;"
            "  border-radius: 12px;"
            "}"
        )
        self.hint_status.setText("Donut active! Drop onto any target petal to compress.")
        self.hint_status.setStyleSheet(
            "QLabel { font-size: 12px; font-weight: 700; color: #38bdf8; background: transparent; border: none; }"
        )

    def _on_drag_finished(self) -> None:
        if not self.is_compressed:
            self.donut_canvas.set_active(False)
            self.donut_box.setStyleSheet(
                "QFrame#DonutStageBox {"
                "  background-color: #0d111c;"
                "  border: 1px dashed #2d3c5e;"
                "  border-radius: 12px;"
                "}"
            )

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # type: ignore[override]
        self._on_drag_started()
        event.acceptProposedAction()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # type: ignore[override]
        event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # type: ignore[override]
        event.acceptProposedAction()
        info = SAMPLE_PRESETS[self.current_format]["targets"][0]
        self.trigger_compression(info[0], info[1], info[2])

    def trigger_compression(
        self,
        target_label: str,
        target_size: str,
        reduction_pct: str,
        from_demo: bool = False,
    ) -> None:
        """Show realistic compression result beside the original file."""
        if not from_demo:
            self.stop_auto_demo()
        self.is_compressed = True
        sample_info = SAMPLE_PRESETS[self.current_format]
        orig_name = sample_info["filename"]
        orig_size = sample_info["filesize_str"]

        p_stem = Path(orig_name).stem
        p_ext = Path(orig_name).suffix
        clean_target = target_label.lower().replace(" ", "")
        out_name = f"{p_stem}_{clean_target}{p_ext}"

        self.last_result = {
            "original_name": orig_name,
            "original_size": orig_size,
            "output_name": out_name,
            "compressed_size": target_size,
            "reduction": reduction_pct,
            "target": target_label,
            "duration": "0.04s",
            "format": self.current_format,
        }

        self.orig_name_lbl.setText(orig_name)
        self.orig_size_lbl.setText(f"{orig_size} · Original (untouched)")

        self.comp_name_lbl.setText(out_name)
        self.comp_size_lbl.setText(f"{target_size} ({reduction_pct}) · Saved beside original")

        self.bottom_stack.setCurrentWidget(self.result_card)
        self.donut_canvas.set_active(False)
        self.donut_canvas.set_success(True)
        self.donut_box.setStyleSheet(
            "QFrame#DonutStageBox {"
            "  background-color: #0d191a;"
            "  border: 1px solid #10b981;"
            "  border-radius: 12px;"
            "}"
        )
        if from_demo:
            self.hint_status.setText("Demo complete! Now drag the sample card yourself (no Ctrl needed).")
            self.hint_status.setStyleSheet(
                "QLabel { font-size: 12px; font-weight: 700; color: #34d399; background: transparent; border: none; }"
            )
        else:
            self.hint_status.setText("Compressed! Try another sample format or click Continue.")
            self.hint_status.setStyleSheet(
                "QLabel { font-size: 12px; font-weight: 700; color: #34d399; background: transparent; border: none; }"
            )
        self.compression_completed.emit(self.last_result)

    def reset_demo(self) -> None:
        """Reset output state so the user can test another target or format."""
        self.is_compressed = False
        self.bottom_stack.setCurrentWidget(self.waiting_card)
        self.donut_canvas.set_success(False)
        self.donut_canvas.set_active(False)
        self.donut_canvas.set_hovered_index(None)
        self.donut_box.setStyleSheet(
            "QFrame#DonutStageBox {"
            "  background-color: #0d111c;"
            "  border: 1px dashed #2d3c5e;"
            "  border-radius: 12px;"
            "}"
        )
        self.hint_status.setText("Drag the sample file onto any radial donut target.")
        self.hint_status.setStyleSheet(
            "QLabel { font-size: 12px; font-weight: 600; color: #e2e8f0; background: transparent; border: none; }"
        )

    # -------------------------------------------------------------------------
    # Auto-Demo Animation (file drag -> donut blooms -> drop -> result)
    # -------------------------------------------------------------------------
    def toggle_auto_demo(self) -> None:
        if self.is_demo_running:
            self.stop_auto_demo()
        else:
            self.play_auto_demo()

    def play_auto_demo(self) -> None:
        """Start the smooth automated drag -> radial donut -> drop demonstration."""
        self.reset_demo()
        self.is_demo_running = True
        self.demo_toggle_btn.setText("⏸ Stop Demo")
        self._auto_demo_tick_idx = 0
        self._auto_demo_timer.start(140)

    def stop_auto_demo(self) -> None:
        if self.is_demo_running:
            self._auto_demo_timer.stop()
            self.is_demo_running = False
            self.demo_toggle_btn.setText("▶ Replay Demo")
            self.sample_file.set_highlighted(False)
            self.donut_canvas.set_demo_ghost(False)
            self.donut_canvas.set_hovered_index(None)
            if not self.is_compressed:
                self.donut_canvas.set_active(False)

    def _on_auto_demo_tick(self) -> None:
        self._auto_demo_tick_idx += 1
        tick = self._auto_demo_tick_idx
        sample_name = SAMPLE_PRESETS[self.current_format]["filename"]

        # Total ~20 ticks (~2.8s):
        # 1..3: highlight sample card & activate donut
        # 4..13: glide ghost file toward Top petal (index 0)
        # 14..17: hover & highlight Top petal
        # 18: drop & show result
        w = float(max(340, self.donut_canvas.width()))
        h = float(max(268, self.donut_canvas.height()))
        start_pt = QPointF(24.0, h * 0.52)
        end_pt = self.donut_canvas._petal_anchor_point(0)

        if tick <= 3:
            self.sample_file.set_highlighted(True)
            self.donut_canvas.set_active(True)
            self.donut_box.setStyleSheet(
                "QFrame#DonutStageBox {"
                "  background-color: #11192e;"
                "  border: 2px solid #38bdf8;"
                "  border-radius: 12px;"
                "}"
            )
            self.hint_status.setText("Demo 1/3: Dragging sample file opens the radial donut...")
            self.hint_status.setStyleSheet(
                "QLabel { font-size: 12px; font-weight: 700; color: #38bdf8; background: transparent; border: none; }"
            )
            self.donut_canvas.set_demo_ghost(True, start_pt, sample_name)
        elif tick <= 13:
            t = (tick - 3) / 10.0
            # Ease-out cubic
            ease = 1.0 - (1.0 - t) ** 3
            pos = QPointF(
                start_pt.x() + (end_pt.x() - start_pt.x()) * ease,
                start_pt.y() + (end_pt.y() - start_pt.y()) * ease,
            )
            self.donut_canvas.set_demo_ghost(True, pos, sample_name)
            if tick == 7:
                self.hint_status.setText("Demo 2/3: Hovering over a target size petal...")
                self.hint_status.setStyleSheet(
                    "QLabel { font-size: 12px; font-weight: 700; color: #818cf8; background: transparent; border: none; }"
                )
        elif tick <= 17:
            self.donut_canvas.set_demo_ghost(True, end_pt, sample_name)
            self.donut_canvas.set_hovered_index(0)
            self.hint_status.setText("Demo 2/3: Target petal highlighted — releasing to drop...")
            self.hint_status.setStyleSheet(
                "QLabel { font-size: 12px; font-weight: 700; color: #34d399; background: transparent; border: none; }"
            )
        else:
            self.donut_canvas.set_demo_ghost(False)
            self.donut_canvas.set_hovered_index(None)
            self.sample_file.set_highlighted(False)
            info = SAMPLE_PRESETS[self.current_format]["targets"][0]
            self.trigger_compression(info[0], info[1], info[2], from_demo=True)
            self.stop_auto_demo()


class OnboardingView(QDialog):
    """Clean, high-contrast 3-stage 'Get Started' onboarding view and interactive tutorial."""

    def __init__(self, config: Dict[str, Any], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._config = deepcopy(config)
        load_brand_fonts()
        self.setWindowTitle("Welcome to SMOL")
        self.setObjectName("OnboardingView")
        self.setMinimumSize(820, 620)
        self.resize(840, 640)
        app_inst = QApplication.instance()
        if app_inst is not None and not app_inst.windowIcon().isNull():
            self.setWindowIcon(app_inst.windowIcon())
        self._apply_dialog_styling()
        self._build_ui()

    def _apply_dialog_styling(self) -> None:
        self.setStyleSheet(
            "QDialog#OnboardingView {"
            "  background-color: #0b0f19;"
            "}"
            "QDialog#OnboardingView QWidget {"
            "  font-family: 'Cantarell', 'Segoe UI', -apple-system, sans-serif;"
            "  color: #f8fafc;"
            "}"
        )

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
        page.setObjectName("EntryPage")
        page.setStyleSheet("QWidget#EntryPage { background-color: #0b0f19; }")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(52, 48, 52, 44)
        layout.setSpacing(18)
        layout.addStretch(1)

        # Centered Brand Lockup (Donut Mark + Centered SMOL Wordmark)
        logo_box = QHBoxLayout()
        logo_box.addStretch(1)
        self.entry_donut = BrandDonutMark(size=78)
        logo_box.addWidget(self.entry_donut)
        logo_box.addStretch(1)
        layout.addLayout(logo_box)

        title_box = QHBoxLayout()
        title_box.addStretch(1)
        self.entry_wordmark = BrandWordmarkLabel(align_center=True)
        self.entry_wordmark.setFixedHeight(34)
        self.entry_wordmark.setFixedWidth(130)
        title_box.addWidget(self.entry_wordmark)
        title_box.addStretch(1)
        layout.addLayout(title_box)

        # Tagline
        tagline = QLabel("Hold. Drag. Drop. SMOL.")
        tagline.setAlignment(Qt.AlignCenter)
        tagline.setStyleSheet(
            "QLabel { font-size: 20px; font-weight: 800; color: #f8fafc; background: transparent; border: none; }"
        )
        layout.addWidget(tagline)

        # Concise value proposition
        value_desc = QLabel(
            "The instant, local-first file compressor.\n"
            "Shrink images, PDFs, Office docs, videos, and archives right from your cursor.\n"
            "Zero cloud uploads  ·  100% offline  ·  Originals untouched"
        )
        value_desc.setAlignment(Qt.AlignCenter)
        value_desc.setStyleSheet(
            "QLabel { font-size: 13px; color: #cbd5e1; line-height: 1.5; background: transparent; border: none; }"
        )
        value_desc.setWordWrap(True)
        layout.addWidget(value_desc)

        layout.addSpacing(8)

        # Crisp highlight pills (non-clipped, no emoji fallback glyphs)
        pill_row = QHBoxLayout()
        pill_row.setSpacing(12)
        pill_row.addStretch(1)
        for dot_color, title_txt in (
            ("#10b981", "100% Offline & Private"),
            ("#38bdf8", "Radial Size Donut"),
            ("#818cf8", "Saved Beside Original"),
        ):
            pill = QFrame()
            pill.setObjectName("FeaturePill")
            pill.setStyleSheet(
                "QFrame#FeaturePill {"
                "  background-color: #141a29;"
                "  border: 1px solid #26314a;"
                "  border-radius: 9px;"
                "}"
            )
            p_lay = QHBoxLayout(pill)
            p_lay.setContentsMargins(12, 7, 14, 7)
            p_lay.setSpacing(8)

            dot = QFrame()
            dot.setFixedSize(8, 8)
            dot.setStyleSheet(
                f"QFrame {{ background-color: {dot_color}; border-radius: 4px; border: none; }}"
            )
            p_lay.addWidget(dot)

            t_lbl = QLabel(title_txt)
            t_lbl.setStyleSheet(
                "QLabel { font-size: 12px; font-weight: 700; color: #f1f5f9; background: transparent; border: none; padding: 0px; }"
            )
            p_lay.addWidget(t_lbl)
            pill_row.addWidget(pill)
        pill_row.addStretch(1)
        layout.addLayout(pill_row)

        layout.addSpacing(14)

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
            "  font-weight: 800;"
            "  padding: 13px 46px;"
            "  border-radius: 10px;"
            "  border: none;"
            "}"
            "QPushButton:hover {"
            "  background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4f46e5, stop:1 #0ea5e9);"
            "}"
        )
        self.get_started_btn.clicked.connect(self._go_to_tutorial)
        btn_row.addWidget(self.get_started_btn)
        btn_row.addStretch(1)
        layout.addLayout(btn_row)

        layout.addStretch(1)
        return page

    def _go_to_tutorial(self) -> None:
        self.stack.setCurrentIndex(1)
        QTimer.singleShot(320, self.arena.play_auto_demo)

    def _build_tutorial_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("TutorialPage")
        page.setStyleSheet("QWidget#TutorialPage { background-color: #0b0f19; }")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 22, 28, 20)
        layout.setSpacing(12)

        # Header
        hdr_row = QHBoxLayout()
        hdr_row.setSpacing(12)
        hdr_mark = BrandDonutMark(size=36)
        hdr_row.addWidget(hdr_mark)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        tut_title = QLabel("Interactive Donut Tutorial")
        tut_title.setStyleSheet(
            "QLabel { font-size: 18px; font-weight: 800; color: #f8fafc; background: transparent; border: none; }"
        )
        title_col.addWidget(tut_title)

        trigger_key = str(self._config.get("trigger_key", "ctrl"))
        trigger_lbl = format_trigger_key_label(trigger_key)
        tut_sub = QLabel(
            f"Watch the quick demo or drag a sample file directly into the donut — no <b>{trigger_lbl}</b> needed here."
        )
        tut_sub.setStyleSheet(
            "QLabel { font-size: 12px; color: #94a3b8; background: transparent; border: none; }"
        )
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
        self.back_to_entry_btn.setCursor(Qt.PointingHandCursor)
        self.back_to_entry_btn.setStyleSheet(
            "QPushButton {"
            "  background-color: #141a29;"
            "  color: #cbd5e1;"
            "  border: 1px solid #26314a;"
            "  border-radius: 7px;"
            "  font-weight: 700;"
            "  font-size: 13px;"
            "  padding: 8px 18px;"
            "}"
            "QPushButton:hover { background-color: #1b2238; color: #ffffff; border-color: #38bdf8; }"
        )
        self.back_to_entry_btn.clicked.connect(self._go_back_to_entry)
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
            "  font-weight: 800;"
            "  padding: 9px 26px;"
            "  border-radius: 8px;"
            "  border: none;"
            "}"
            "QPushButton:hover {"
            "  background-color: #4f46e5;"
            "}"
        )
        self.tutorial_next_btn.clicked.connect(self._go_to_final)
        footer.addWidget(self.tutorial_next_btn)
        layout.addLayout(footer)

        return page

    def _go_back_to_entry(self) -> None:
        self.arena.stop_auto_demo()
        self.stack.setCurrentIndex(0)

    def _go_to_final(self) -> None:
        self.arena.stop_auto_demo()
        self.stack.setCurrentIndex(2)

    def _build_final_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("FinalPage")
        page.setStyleSheet("QWidget#FinalPage { background-color: #0b0f19; }")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(52, 48, 52, 44)
        layout.setSpacing(20)
        layout.addStretch(1)

        # Celebratory Brand Donut Mark
        badge_row = QHBoxLayout()
        badge_row.addStretch(1)
        badge_icon = BrandDonutMark(size=72)
        badge_row.addWidget(badge_icon)
        badge_row.addStretch(1)
        layout.addLayout(badge_row)

        all_set_title = QLabel("You're all set!")
        all_set_title.setAlignment(Qt.AlignCenter)
        all_set_title.setStyleSheet(
            "QLabel { font-size: 22px; font-weight: 800; color: #f8fafc; background: transparent; border: none; }"
        )
        layout.addWidget(all_set_title)

        trigger_lbl = format_trigger_key_label(str(self._config.get("trigger_key", "ctrl")))
        recap_card = QFrame()
        recap_card.setObjectName("RecapCard")
        recap_card.setMinimumWidth(480)
        recap_card.setStyleSheet(
            "QFrame#RecapCard {"
            "  background-color: #121726;"
            "  border: 1px solid #26314a;"
            "  border-radius: 12px;"
            "}"
        )
        rc_layout = QVBoxLayout(recap_card)
        rc_layout.setContentsMargins(24, 20, 24, 20)
        rc_layout.setSpacing(14)

        steps = [
            ("1", f"Hold <b>{trigger_lbl}</b> and drag any file on your computer"),
            ("2", "Hover over SMOL's radial donut to pick your target size"),
            ("3", "Drop onto the target — compressed file saves beside original"),
        ]
        for num, text in steps:
            row = QHBoxLayout()
            row.setSpacing(14)
            n_lbl = QLabel(num)
            n_lbl.setFixedSize(24, 24)
            n_lbl.setStyleSheet(
                "QLabel {"
                "  background-color: #6366f1;"
                "  color: #ffffff;"
                "  font-weight: 900;"
                "  font-size: 12px;"
                "  border-radius: 12px;"
                "  border: none;"
                "  padding: 0px;"
                "}"
            )
            n_lbl.setAlignment(Qt.AlignCenter)
            row.addWidget(n_lbl)

            t_lbl = QLabel(text)
            t_lbl.setStyleSheet(
                "QLabel { font-size: 13px; color: #f1f5f9; background: transparent; border: none; padding: 0px; }"
            )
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
            "  padding: 13px 46px;"
            "  border-radius: 10px;"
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
        """When compression succeeds in tutorial, highlight Continue button."""
        self.tutorial_next_btn.setStyleSheet(
            "QPushButton {"
            "  background-color: #10b981;"
            "  color: #ffffff;"
            "  font-size: 13px;"
            "  font-weight: 800;"
            "  padding: 9px 26px;"
            "  border-radius: 8px;"
            "  border: none;"
            "}"
            "QPushButton:hover {"
            "  background-color: #059669;"
            "}"
        )

    def simulate_tutorial_drop(self, target_label: str = "200 KB") -> None:
        """Helper to programmatically simulate tutorial drop for testing."""
        info = SAMPLE_PRESETS[self.arena.current_format]
        chosen_match = None
        for t in info["targets"]:
            if t[0].lower() == target_label.lower():
                chosen_match = t
                break
        if chosen_match is None:
            chosen_match = (target_label, "184.2 KB", "-95.6%")
        self.arena.trigger_compression(chosen_match[0], chosen_match[1], chosen_match[2])

    def updated_config(self) -> Dict[str, Any]:
        """Return updated config marking first_run_completed = True."""
        cfg = deepcopy(self._config)
        cfg["first_run_completed"] = True
        return cfg
