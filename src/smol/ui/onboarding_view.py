"""Guided 'Get Started' first-run onboarding view and interactive drag/drop tutorial.

Provides a clean, high-contrast 3-stage first launch experience:
  Stage 0: Brand entry screen (Donut mark, SMOL wordmark, concise value prop,
           'Get Started' primary action).
  Stage 1: Clean interactive tutorial sandbox matching SMOL's real workflow:
           - Dark rounded sandbox stage with sample files SMOL supports
             (Image, PDF, Video, Archive).
           - Dragging any sample file (no Ctrl key required) summons SMOL's
             actual radial donut around the drag so users can hover across
             target sizes (and Smallest / Custom) or release in the center
             to cancel.
           - Dropping onto a target runs SMOL's compression progress ring and
             green checkmark completion state, adding the compressed output
             chip to the 'COMPRESSED FILES' list below.
  Stage 2: Final completion screen with 3-step desktop workflow recap and a
           centered 'Start using SMOL ->' button.
"""

from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PyQt5.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    pyqtSignal,
)
from PyQt5.QtGui import (
    QCloseEvent,
    QColor,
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
    QPolygonF,
)
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLayoutItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from smol.config.defaults import KB_BYTES, MB_BYTES
from smol.config.store import format_trigger_key_label, normalize_trigger_key
from smol.core.models import CompressionMode, DropTargetOverride
from smol.ui.donut_overlay import DonutOverlay, DonutState, RadialSegment
from smol.ui.main_window import BrandDonutMark, BrandWordmarkLabel
from smol.ui.theme import ThemePalette, get_theme_palette
from smol.utils.file_ops import format_size_suffix
from smol.utils.formatting import format_bytes, format_reduction
from smol.utils.resources import load_brand_fonts


# Canonical sample files across supported SMOL categories
SAMPLE_PRESETS: Dict[str, Dict[str, Any]] = {
    "image": {
        "badge": "JPG",
        "accent": "#38bdf8",
        "kind": "image",
        "category": "image",
        "filename": "photo.jpg",
        "size_bytes": 4_200_000,
        "filesize_str": "4.2 MB",
    },
    "pdf": {
        "badge": "PDF",
        "accent": "#818cf8",
        "kind": "document",
        "category": "image",
        "filename": "report.pdf",
        "size_bytes": 3_600_000,
        "filesize_str": "3.6 MB",
    },
    "video": {
        "badge": "MP4",
        "accent": "#22d3ee",
        "kind": "video",
        "category": "media",
        "filename": "clip.mp4",
        "size_bytes": 48_500_000,
        "filesize_str": "48.5 MB",
    },
    "archive": {
        "badge": "ZIP",
        "accent": "#34d399",
        "kind": "archive",
        "category": "image",
        "filename": "bundle.zip",
        "size_bytes": 2_400_000,
        "filesize_str": "2.4 MB",
    },
}

SAMPLE_ORDER: Tuple[str, ...] = ("image", "pdf", "video", "archive")


class _FlowLayout(QLayout):
    """Lightweight wrapping flow layout for compressed output pills."""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        h_spacing: int = 8,
        v_spacing: int = 8,
    ) -> None:
        super().__init__(parent)
        self._items: List[QLayoutItem] = []
        self._h_space = h_spacing
        self._v_space = v_spacing

    def addItem(self, item: QLayoutItem) -> None:  # type: ignore[override]
        self._items.append(item)

    def count(self) -> int:  # type: ignore[override]
        return len(self._items)

    def itemAt(self, index: int) -> Optional[QLayoutItem]:  # type: ignore[override]
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int) -> Optional[QLayoutItem]:  # type: ignore[override]
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self) -> Qt.Orientations:  # type: ignore[override]
        return Qt.Orientations(Qt.Orientation(0))

    def hasHeightForWidth(self) -> bool:  # type: ignore[override]
        return True

    def heightForWidth(self, width: int) -> int:  # type: ignore[override]
        return self._do_layout(QRect(0, 0, max(1, width), 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:  # type: ignore[override]
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:  # type: ignore[override]
        return self.minimumSize()

    def minimumSize(self) -> QSize:  # type: ignore[override]
        size = QSize(0, 0)
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        l, t, r, b = self.getContentsMargins()
        return size + QSize(l + r, t + b)

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        l, t, r, b = self.getContentsMargins()
        effective = rect.adjusted(l, t, -r, -b)
        x = effective.x()
        y = effective.y()
        line_h = 0

        for item in self._items:
            hint = item.sizeHint()
            next_x = x + hint.width() + self._h_space
            if next_x - self._h_space > effective.right() and line_h > 0:
                x = effective.x()
                y = y + line_h + self._v_space
                next_x = x + hint.width() + self._h_space
                line_h = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x = next_x
            line_h = max(line_h, hint.height())

        return (y + line_h - rect.y()) + b


class SampleFileBadge(QWidget):
    """Crisp vector file-type icon tailored per supported SMOL format."""

    def __init__(
        self,
        badge_text: str = "JPG",
        accent_hex: str = "#38bdf8",
        kind: str = "image",
        size: int = 62,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._badge_text = badge_text
        self._accent = QColor(accent_hex)
        self._kind = kind
        self.setFixedSize(size, size)

    def set_badge(self, badge_text: str, accent_hex: str, kind: str = "image") -> None:
        self._badge_text = badge_text
        self._accent = QColor(accent_hex)
        self._kind = kind
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        pad_x = 6.0
        pad_y = 4.0

        if self._kind == "image":
            card = QRectF(pad_x, pad_y + 2.0, w - 2.0 * pad_x, h - 2.0 * pad_y - 4.0)
            painter.setPen(QPen(QColor("#2c3852"), 1.2))
            painter.setBrush(QColor("#1e2d44"))
            painter.drawRoundedRect(card, 10.0, 10.0)

            clip = QPainterPath()
            clip.addRoundedRect(card.adjusted(1.0, 1.0, -1.0, -1.0), 9.0, 9.0)
            painter.save()
            painter.setClipPath(clip)
            # Soft sky-and-hill vector artwork
            painter.fillRect(card, QColor("#1e3a5f"))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#fbbf24"))
            painter.drawEllipse(QPointF(card.center().x() + 6.0, card.top() + 14.0), 5.2, 5.2)

            hill_back = QPainterPath()
            hill_back.moveTo(card.left(), card.bottom())
            hill_back.lineTo(card.left(), card.bottom() - 16.0)
            hill_back.quadTo(card.left() + card.width() * 0.35, card.bottom() - 28.0, card.right(), card.bottom() - 12.0)
            hill_back.lineTo(card.right(), card.bottom())
            hill_back.closeSubpath()
            painter.setBrush(QColor("#10b981"))
            painter.drawPath(hill_back)

            hill_front = QPainterPath()
            hill_front.moveTo(card.left(), card.bottom())
            hill_front.lineTo(card.left(), card.bottom() - 10.0)
            hill_front.quadTo(card.left() + card.width() * 0.65, card.bottom() - 22.0, card.right(), card.bottom() - 8.0)
            hill_front.lineTo(card.right(), card.bottom())
            hill_front.closeSubpath()
            painter.setBrush(QColor("#059669"))
            painter.drawPath(hill_front)
            painter.restore()

        elif self._kind == "video":
            card = QRectF(pad_x, pad_y + 2.0, w - 2.0 * pad_x, h - 2.0 * pad_y - 4.0)
            painter.setPen(QPen(QColor("#2c3852"), 1.2))
            painter.setBrush(QColor("#141a2b"))
            painter.drawRoundedRect(card, 10.0, 10.0)

            cx = card.center().x()
            cy = card.center().y() - 3.0
            tri = QPolygonF(
                [
                    QPointF(cx - 5.0, cy - 7.0),
                    QPointF(cx + 8.0, cy),
                    QPointF(cx - 5.0, cy + 7.0),
                ]
            )
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#e2e8f0"))
            painter.drawPolygon(tri)

        elif self._kind == "archive":
            card = QRectF(pad_x + 2.0, pad_y + 2.0, w - 2.0 * pad_x - 4.0, h - 2.0 * pad_y - 4.0)
            painter.setPen(QPen(QColor("#2c3852"), 1.2))
            painter.setBrush(QColor("#151c29"))
            painter.drawRoundedRect(card, 10.0, 10.0)

            # Subtle zipper track down center
            zx = card.center().x()
            painter.setPen(Qt.NoPen)
            for idx in range(4):
                zy = card.top() + 8.0 + idx * 6.0
                offset = -3.0 if idx % 2 == 0 else 1.0
                painter.setBrush(QColor("#64748b"))
                painter.drawRoundedRect(QRectF(zx + offset, zy, 3.0, 3.5), 1.0, 1.0)
            painter.setBrush(QColor("#34d399"))
            painter.drawRoundedRect(QRectF(zx - 3.5, card.top() + 31.0, 7.0, 7.0), 2.0, 2.0)

        else:
            # Document / PDF silhouette
            card = QRectF(pad_x + 3.0, pad_y + 1.0, w - 2.0 * pad_x - 6.0, h - 2.0 * pad_y - 3.0)
            painter.setPen(QPen(QColor("#2c3852"), 1.2))
            painter.setBrush(QColor("#151926"))
            painter.drawRoundedRect(card, 8.0, 8.0)
            painter.setPen(QPen(QColor("#475569"), 2.0, Qt.SolidLine, Qt.RoundCap))
            for i in range(3):
                ly = card.top() + 12.0 + i * 7.5
                right_x = card.right() - (10.0 if i == 2 else 8.0)
                painter.drawLine(QPointF(card.left() + 8.0, ly), QPointF(right_x, ly))

        # Crisp corner format pill badge (matching video_1.mp4 bottom-left pill)
        pill_rect = QRectF(pad_x + 2.0, h - pad_y - 20.0, 34.0, 16.0)
        painter.setPen(Qt.NoPen)
        painter.setBrush(self._accent)
        painter.drawRoundedRect(pill_rect, 4.5, 4.5)

        f = QFont("Cantarell")
        f.setPixelSize(9)
        f.setWeight(QFont.ExtraBold)
        painter.setFont(f)
        painter.setPen(QColor("#090d16"))
        painter.drawText(pill_rect, Qt.AlignCenter, self._badge_text)


class DraggableSampleFile(QFrame):
    """Interactive sample file tile that spawns SMOL's radial donut on drag."""

    drag_started = pyqtSignal(str, QPointF)  # sample_key, pos_in_stage
    drag_moved = pyqtSignal(str, QPointF)  # sample_key, pos_in_stage
    drag_finished = pyqtSignal(str, QPointF)  # sample_key, pos_in_stage

    def __init__(
        self,
        sample_key: str = "image",
        filename: str = "photo.jpg",
        filesize_str: str = "4.2 MB",
        badge_text: str = "JPG",
        accent_hex: str = "#38bdf8",
        kind: str = "image",
        stage_widget: Optional[QWidget] = None,
        palette: Optional[ThemePalette] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.sample_key = sample_key
        self.filename = filename
        self.filesize_str = filesize_str
        self.badge_text = badge_text
        self.accent_hex = accent_hex
        self.kind = kind
        self._stage_widget = stage_widget
        self._palette: ThemePalette = palette or get_theme_palette()
        self._press_local_pos: Optional[QPointF] = None
        self._is_dragging = False
        self._is_highlighted = False
        self._hover_progress = 0.0

        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setDuration(150)
        self._hover_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._hover_anim.valueChanged.connect(self._on_hover_anim_value)

        self.setObjectName("SampleFileCard")
        self.setCursor(Qt.OpenHandCursor)
        self.setFixedSize(124, 114)
        self._build_ui()

    def set_stage_widget(self, stage_widget: QWidget) -> None:
        self._stage_widget = stage_widget

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(4)
        layout.setAlignment(Qt.AlignCenter)
        self._tile_layout = layout

        icon_row = QHBoxLayout()
        icon_row.setContentsMargins(0, 0, 0, 0)
        icon_row.addStretch(1)
        self.file_badge = SampleFileBadge(
            badge_text=self.badge_text,
            accent_hex=self.accent_hex,
            kind=self.kind,
            size=62,
            parent=self,
        )
        icon_row.addWidget(self.file_badge)
        icon_row.addStretch(1)
        layout.addLayout(icon_row)

        self.name_lbl = QLabel(self.filename)
        self.name_lbl.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.name_lbl)

        self.size_lbl = QLabel(self.filesize_str)
        self.size_lbl.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.size_lbl)
        self._apply_label_colors()
        self._apply_card_style(highlighted=False)

    def _apply_label_colors(self) -> None:
        p = self._palette
        self.name_lbl.setStyleSheet(
            f"QLabel {{ font-size: 12px; font-weight: 700; color: {p.text_primary}; background: transparent; border: none; padding: 0px; }}"
        )
        self.size_lbl.setStyleSheet(
            f"QLabel {{ font-size: 10px; font-weight: 600; color: {p.text_muted}; background: transparent; border: none; padding: 0px; }}"
        )

    def refresh_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._apply_label_colors()
        self._apply_card_style(highlighted=self._is_highlighted)

    def _on_hover_anim_value(self, value: Any) -> None:
        self._hover_progress = max(0.0, min(1.0, float(value)))
        lift = int(round(2.0 * self._hover_progress))
        self._tile_layout.setContentsMargins(8, 8 - lift, 8, 8 + lift)
        self._apply_card_style(highlighted=self._is_highlighted)

    def _apply_card_style(self, highlighted: bool = False) -> None:
        self._is_highlighted = highlighted
        pal = self._palette
        if highlighted:
            self.setStyleSheet(
                "QFrame#SampleFileCard {"
                f"  background-color: {pal.hover_bg};"
                f"  border: 1px solid {pal.accent_border};"
                "  border-radius: 12px;"
                "}"
            )
            return

        p = self._hover_progress
        if p <= 0.01:
            self.setStyleSheet(
                "QFrame#SampleFileCard {"
                "  background-color: transparent;"
                "  border: 1px solid transparent;"
                "  border-radius: 12px;"
                "}"
            )
        else:
            bg_c = QColor(pal.hover_bg)
            bd_c = QColor(pal.border_strong)
            bg_a = int(round(220 * p))
            bd_a = int(round(200 * p))
            self.setStyleSheet(
                "QFrame#SampleFileCard {"
                f"  background-color: rgba({bg_c.red()}, {bg_c.green()}, {bg_c.blue()}, {bg_a});"
                f"  border: 1px solid rgba({bd_c.red()}, {bd_c.green()}, {bd_c.blue()}, {bd_a});"
                "  border-radius: 12px;"
                "}"
            )

    def enterEvent(self, event: QEvent) -> None:  # type: ignore[override]
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover_progress)
        self._hover_anim.setEndValue(1.0)
        self._hover_anim.start()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:  # type: ignore[override]
        if not self._is_dragging:
            self._hover_anim.stop()
            self._hover_anim.setStartValue(self._hover_progress)
            self._hover_anim.setEndValue(0.0)
            self._hover_anim.start()
        super().leaveEvent(event)

    def stop_animations(self) -> None:
        self._hover_anim.stop()

    def set_highlighted(self, highlighted: bool) -> None:
        self._apply_card_style(highlighted)

    def set_sample(
        self,
        filename: str,
        filesize_str: str,
        badge_text: str = "JPG",
        accent_hex: str = "#38bdf8",
        kind: str = "image",
    ) -> None:
        self.filename = filename
        self.filesize_str = filesize_str
        self.badge_text = badge_text
        self.accent_hex = accent_hex
        self.kind = kind
        self.file_badge.set_badge(badge_text, accent_hex, kind=kind)
        self.name_lbl.setText(filename)
        self.size_lbl.setText(filesize_str)

    def _map_to_stage(self, local_pos: QPointF) -> QPointF:
        target = self._stage_widget or self.parentWidget()
        if target is None:
            return local_pos
        mapped = self.mapTo(target, local_pos.toPoint())
        return QPointF(float(mapped.x()), float(mapped.y()))

    def mousePressEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if event.button() == Qt.LeftButton:
            self._press_local_pos = QPointF(event.localPos())
            self._is_dragging = False
            self.setCursor(Qt.ClosedHandCursor)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if not (event.buttons() & Qt.LeftButton) or self._press_local_pos is None:
            super().mouseMoveEvent(event)
            return

        cur_local = QPointF(event.localPos())
        stage_pos = self._map_to_stage(cur_local)
        if not self._is_dragging:
            dist = (cur_local - self._press_local_pos).manhattanLength()
            if dist >= float(max(4, QApplication.startDragDistance())):
                self._is_dragging = True
                self.set_highlighted(True)
                self.drag_started.emit(self.sample_key, stage_pos)
                self.drag_moved.emit(self.sample_key, stage_pos)
        else:
            self.drag_moved.emit(self.sample_key, stage_pos)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        self.setCursor(Qt.OpenHandCursor)
        if self._is_dragging:
            stage_pos = self._map_to_stage(QPointF(event.localPos()))
            self._is_dragging = False
            self._press_local_pos = None
            self.set_highlighted(False)
            self.drag_finished.emit(self.sample_key, stage_pos)
        else:
            self._press_local_pos = None
        super().mouseReleaseEvent(event)


class _DragGhostOverlay(QWidget):
    """Transparent top layer rendering the dragged sample badge under the cursor."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self._visible = False
        self._pos = QPointF(0.0, 0.0)
        self._badge = "JPG"
        self._accent = QColor("#38bdf8")
        self._label = "photo.jpg"
        self._appear_scale = 1.0
        self._pop_anim = QVariantAnimation(self)
        self._pop_anim.setDuration(120)
        self._pop_anim.setEasingCurve(QEasingCurve.OutBack)
        self._pop_anim.valueChanged.connect(self._on_pop_value)
        self.hide()

    def _on_pop_value(self, value: Any) -> None:
        self._appear_scale = float(value)
        self.update()

    def show_ghost(
        self,
        pos: QPointF,
        badge: str,
        accent_hex: str,
        label: str,
    ) -> None:
        self._visible = True
        self._pos = QPointF(pos)
        self._badge = badge
        self._accent = QColor(accent_hex)
        self._label = label
        self._pop_anim.stop()
        self._appear_scale = 0.86
        self._pop_anim.setStartValue(0.86)
        self._pop_anim.setEndValue(1.0)
        if not self.isVisible():
            self.show()
        self.raise_()
        self._pop_anim.start()
        self.update()

    def move_ghost(self, pos: QPointF) -> None:
        self._pos = QPointF(pos)
        self.update()

    def hide_ghost(self) -> None:
        self._pop_anim.stop()
        self._visible = False
        self.hide()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        if not self._visible:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        gx = self._pos.x()
        gy = self._pos.y()

        f = QFont("Cantarell")
        f.setPixelSize(11)
        f.setWeight(QFont.Bold)
        painter.setFont(f)
        fm = QFontMetricsF(f)
        text_w = fm.horizontalAdvance(self._label)
        pill_w = min(156.0, 44.0 + text_w + 14.0)
        pill_h = 28.0

        rect = QRectF(gx + 10.0, gy + 10.0, pill_w, pill_h)
        if abs(self._appear_scale - 1.0) > 1e-3:
            painter.save()
            cx = rect.center().x()
            cy = rect.center().y()
            painter.translate(cx, cy)
            painter.scale(self._appear_scale, self._appear_scale)
            painter.translate(-cx, -cy)
        painter.setBrush(QColor(22, 26, 40, 232))
        painter.setPen(QPen(self._accent, 1.3))
        painter.drawRoundedRect(rect, 8.0, 8.0)

        badge_rect = QRectF(rect.left() + 6.0, rect.top() + 5.0, 32.0, 18.0)
        painter.setPen(Qt.NoPen)
        painter.setBrush(self._accent)
        painter.drawRoundedRect(badge_rect, 4.0, 4.0)

        bf = QFont("Cantarell")
        bf.setPixelSize(9)
        bf.setWeight(QFont.ExtraBold)
        painter.setFont(bf)
        painter.setPen(QColor("#090d16"))
        painter.drawText(badge_rect, Qt.AlignCenter, self._badge)

        painter.setFont(f)
        painter.setPen(QColor("#f8fafc"))
        txt_rect = QRectF(badge_rect.right() + 6.0, rect.top(), rect.right() - badge_rect.right() - 10.0, pill_h)
        elided = fm.elidedText(self._label, Qt.ElideRight, txt_rect.width())
        painter.drawText(txt_rect, Qt.AlignVCenter | Qt.AlignLeft, elided)
        if abs(self._appear_scale - 1.0) > 1e-3:
            painter.restore()


class CompressedOutputChip(QFrame):
    """Compact pill chip showing format badge and resulting filename in the tutorial."""

    def __init__(
        self,
        badge_text: str,
        accent_hex: str,
        output_name: str,
        stats_text: str = "",
        skipped: bool = False,
        palette: Optional[ThemePalette] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.badge_text = badge_text
        self.output_name = output_name
        self.stats_text = stats_text
        self._palette: ThemePalette = palette or get_theme_palette()
        self.setObjectName("CompressedOutputChip")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 5, 10, 5)
        lay.setSpacing(7)

        self.badge_label = QLabel(badge_text)
        self.badge_label.setStyleSheet(
            f"QLabel {{"
            f"  background-color: {accent_hex};"
            f"  color: #090d16;"
            f"  font-size: 9px;"
            f"  font-weight: 800;"
            f"  border-radius: 4px;"
            f"  padding: 2px 5px;"
            f"  border: none;"
            f"}}"
        )
        lay.addWidget(self.badge_label)

        self.name_label = QLabel(output_name)
        lay.addWidget(self.name_label)
        self.refresh_theme(self._palette)

        # Smooth fade-in entrance on addition
        self._fade_effect = QGraphicsOpacityEffect(self)
        self._fade_effect.setOpacity(0.0)
        self.setGraphicsEffect(self._fade_effect)
        self._fade_anim = QPropertyAnimation(self._fade_effect, b"opacity", self)
        self._fade_anim.setDuration(220)
        self._fade_anim.setStartValue(0.0)
        self._fade_anim.setEndValue(1.0)
        self._fade_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._fade_anim.finished.connect(self._on_fade_finished)
        self._fade_anim.start()

    def refresh_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.setStyleSheet(
            "QFrame#CompressedOutputChip {"
            f"  background-color: {palette.card_alt_bg};"
            f"  border: 1px solid {palette.border_strong};"
            "  border-radius: 8px;"
            "}"
        )
        self.name_label.setStyleSheet(
            f"QLabel {{ font-size: 12px; font-weight: 700; color: {palette.text_primary}; background: transparent; border: none; }}"
        )

    def _on_fade_finished(self) -> None:
        self._fade_effect.setEnabled(False)


class InteractiveDonutArena(QFrame):
    """Clean sandbox tutorial stage matching video_1.mp4 using SMOL's actual DonutOverlay."""

    compression_completed = pyqtSignal(dict)

    def __init__(
        self,
        trigger_key: str = "ctrl",
        palette: Optional[ThemePalette] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.trigger_key = normalize_trigger_key(trigger_key)
        self.trigger_label = format_trigger_key_label(self.trigger_key)
        self._palette: ThemePalette = palette or get_theme_palette()
        self.setObjectName("InteractiveDonutArena")
        self.setAcceptDrops(True)

        self.is_compressed = False
        self.last_result: Dict[str, Any] = {}
        self.output_items: List[Dict[str, Any]] = []
        self.current_format = "image"
        self._active_drag_key: Optional[str] = None

        self._pending_sample_key: Optional[str] = None
        self._pending_override: Optional[DropTargetOverride] = None
        self._progress_value = 0

        self._progress_timer = QTimer(self)
        self._progress_timer.setInterval(26)
        self._progress_timer.timeout.connect(self._on_progress_tick)

        self._hint_reset_timer = QTimer(self)
        self._hint_reset_timer.setSingleShot(True)
        self._hint_reset_timer.timeout.connect(self._reset_hint_idle)

        self._stage_flash_anim = QVariantAnimation(self)
        self._stage_flash_anim.setDuration(420)
        self._stage_flash_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._stage_flash_anim.setStartValue(1.0)
        self._stage_flash_anim.setEndValue(0.0)
        self._stage_flash_anim.valueChanged.connect(self._on_stage_flash_value)

        self._build_ui()

    def _apply_arena_border(self, flash_alpha: float = 0.0) -> None:
        p = self._palette
        base_bd = QColor(p.border_strong)
        succ = QColor(p.success)
        if flash_alpha <= 0.01:
            border_color = p.border
        else:
            r = int(round(base_bd.red() + (succ.red() - base_bd.red()) * flash_alpha))
            g = int(round(base_bd.green() + (succ.green() - base_bd.green()) * flash_alpha))
            b = int(round(base_bd.blue() + (succ.blue() - base_bd.blue()) * flash_alpha))
            border_color = f"rgb({r}, {g}, {b})"
        self.setStyleSheet(
            "QFrame#InteractiveDonutArena {"
            f"  background-color: {p.card_bg};"
            f"  border: 1px solid {border_color};"
            "  border-radius: 14px;"
            "}"
        )

    def _on_stage_flash_value(self, value: Any) -> None:
        self._apply_arena_border(max(0.0, min(1.0, float(value))))

    def _build_ui(self) -> None:
        self._apply_arena_border(0.0)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        p = self._palette
        # Clean minimal top sandbox title bar (folder icon + 'Try SMOL here')
        self.title_bar = QFrame()
        self.title_bar.setObjectName("SandboxTitleBar")
        self.title_bar.setFixedHeight(40)
        self.title_bar.setStyleSheet(
            "QFrame#SandboxTitleBar {"
            f"  background-color: {p.card_alt_bg};"
            f"  border-bottom: 1px solid {p.border};"
            "  border-top-left-radius: 14px;"
            "  border-top-right-radius: 14px;"
            "}"
        )
        tb_lay = QHBoxLayout(self.title_bar)
        tb_lay.setContentsMargins(16, 0, 16, 0)
        tb_lay.setSpacing(9)

        folder_dot = QFrame()
        folder_dot.setFixedSize(14, 11)
        folder_dot.setStyleSheet(
            "QFrame { background-color: #eab308; border-radius: 3px; border: none; }"
        )
        tb_lay.addWidget(folder_dot)

        self.stage_title_lbl = QLabel("Try SMOL here")
        self.stage_title_lbl.setStyleSheet(
            f"QLabel {{ font-size: 13px; font-weight: 700; color: {p.text_primary}; background: transparent; border: none; }}"
        )
        tb_lay.addWidget(self.stage_title_lbl)
        tb_lay.addStretch(1)

        root.addWidget(self.title_bar)

        # Sandbox interactive stage
        self.sandbox_stage = QWidget(self)
        self.sandbox_stage.setObjectName("SandboxStage")
        stage_layout = QVBoxLayout(self.sandbox_stage)
        stage_layout.setContentsMargins(28, 28, 28, 18)
        stage_layout.setSpacing(20)

        # Row of sample files across SMOL's supported formats
        samples_row = QHBoxLayout()
        samples_row.setSpacing(24)
        samples_row.addStretch(1)

        self.sample_tiles: Dict[str, DraggableSampleFile] = {}
        for key in SAMPLE_ORDER:
            preset = SAMPLE_PRESETS[key]
            tile = DraggableSampleFile(
                sample_key=key,
                filename=preset["filename"],
                filesize_str=preset["filesize_str"],
                badge_text=preset["badge"],
                accent_hex=preset["accent"],
                kind=preset["kind"],
                stage_widget=self.sandbox_stage,
                palette=p,
                parent=self.sandbox_stage,
            )
            tile.drag_started.connect(self._on_tile_drag_started)
            tile.drag_moved.connect(self._on_tile_drag_moved)
            tile.drag_finished.connect(self._on_tile_drag_finished)
            self.sample_tiles[key] = tile
            samples_row.addWidget(tile)

        samples_row.addStretch(1)
        stage_layout.addLayout(samples_row)

        # Keep backward-compatible attribute pointing to the active/primary sample tile
        self.sample_file = self.sample_tiles["image"]

        # Clean horizontal divider
        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet(f"QFrame {{ background-color: {p.border}; border: none; }}")
        stage_layout.addWidget(divider)

        # Output / results area below
        results_header = QLabel("COMPRESSED FILES")
        results_header.setStyleSheet(
            f"QLabel {{ font-size: 11px; font-weight: 700; color: {p.text_muted}; letter-spacing: 0.9px; background: transparent; border: none; }}"
        )
        stage_layout.addWidget(results_header)

        self.output_stack = QStackedWidget()
        self.output_stack.setMinimumHeight(96)
        self.output_stack.setStyleSheet("QStackedWidget { background: transparent; border: none; }")

        self.empty_output_lbl = QLabel("Your compressed files show up here")
        self.empty_output_lbl.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.empty_output_lbl.setStyleSheet(
            f"QLabel {{ font-size: 13px; color: {p.text_muted}; background: transparent; border: none; padding-top: 2px; }}"
        )
        self.output_stack.addWidget(self.empty_output_lbl)

        self.output_scroll = QScrollArea()
        self.output_scroll.setWidgetResizable(True)
        self.output_scroll.setFrameShape(QFrame.NoFrame)
        self.output_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.output_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        self.output_list_widget = QWidget()
        self.output_list_widget.setStyleSheet("QWidget { background: transparent; border: none; }")
        self.output_flow = _FlowLayout(self.output_list_widget, h_spacing=8, v_spacing=8)
        self.output_flow.setContentsMargins(0, 2, 0, 2)
        self.output_scroll.setWidget(self.output_list_widget)
        self.output_stack.addWidget(self.output_scroll)
        self.output_stack.setCurrentWidget(self.empty_output_lbl)

        stage_layout.addWidget(self.output_stack, 1)

        # Minimal bottom hint bar
        hint_row = QHBoxLayout()
        hint_row.setSpacing(8)

        self.hint_pill = QLabel("Tip")
        self.hint_pill.setStyleSheet(
            "QLabel {"
            f"  background-color: {p.accent};"
            f"  color: {p.text_on_accent};"
            "  font-size: 11px;"
            "  font-weight: 800;"
            "  border-radius: 5px;"
            "  padding: 2px 8px;"
            "  border: none;"
            "}"
        )
        hint_row.addWidget(self.hint_pill)

        self.hint_status = QLabel(f"Hold {self.trigger_label} + drag a file across the drop zone")
        self.hint_status.setStyleSheet(
            f"QLabel {{ font-size: 12px; font-weight: 500; color: {p.text_muted}; background: transparent; border: none; }}"
        )
        hint_row.addWidget(self.hint_status, 1)
        stage_layout.addLayout(hint_row)

        root.addWidget(self.sandbox_stage, 1)

        # Embedded actual SMOL radial donut (tutorial preset targets) + top drag ghost layer
        self.donut_overlay = DonutOverlay(
            trigger_key=self.trigger_key,
            size_scale=0.84,
            embedded=True,
            tutorial_mode=True,
            parent=self.sandbox_stage,
        )
        self.donut_overlay.set_enable_sounds(False)
        self.donut_overlay.files_dropped_with_override.connect(self._on_donut_override_submitted)
        self.donut_overlay.cancel_requested.connect(self._on_donut_cancelled)
        self.donut_overlay.hide_overlay()

        self.drag_ghost = _DragGhostOverlay(self.sandbox_stage)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        if hasattr(self, "drag_ghost"):
            self.drag_ghost.setGeometry(self.sandbox_stage.rect())

    def select_format(self, format_key: str) -> None:
        """Select the active sample preset (used by programmatic helpers/tests)."""
        if format_key not in SAMPLE_PRESETS:
            return
        self.current_format = format_key
        self.sample_file = self.sample_tiles[format_key]

    def _reset_hint_idle(self) -> None:
        p = self._palette
        self.hint_pill.setText("Tip")
        self.hint_pill.setStyleSheet(
            "QLabel {"
            f"  background-color: {p.accent};"
            f"  color: {p.text_on_accent};"
            "  font-size: 11px;"
            "  font-weight: 800;"
            "  border-radius: 5px;"
            "  padding: 2px 8px;"
            "  border: none;"
            "}"
        )
        self.hint_status.setText(f"Hold {self.trigger_label} + drag a file across the drop zone")
        self.hint_status.setStyleSheet(
            f"QLabel {{ font-size: 12px; font-weight: 500; color: {p.text_muted}; background: transparent; border: none; }}"
        )

    def _set_hint_cancelled(self) -> None:
        p = self._palette
        self.hint_pill.setText("Cancelled")
        self.hint_pill.setStyleSheet(
            "QLabel {"
            f"  background-color: {p.error_bg};"
            f"  color: {p.error};"
            "  font-size: 11px;"
            "  font-weight: 800;"
            "  border-radius: 5px;"
            "  padding: 2px 8px;"
            f"  border: 1px solid {p.error_border};"
            "}"
        )
        self.hint_status.setText("Release on a target size to compress")
        self.hint_status.setStyleSheet(
            f"QLabel {{ font-size: 12px; font-weight: 500; color: {p.text_secondary}; background: transparent; border: none; }}"
        )
        self._hint_reset_timer.start(1500)

    def _on_donut_cancelled(self) -> None:
        self._set_hint_cancelled()

    def _spawn_donut_for_sample(self, sample_key: str, pos_in_stage: QPointF) -> None:
        self._progress_timer.stop()
        self._hint_reset_timer.stop()
        self.select_format(sample_key)
        preset = SAMPLE_PRESETS[sample_key]

        stage_w = float(max(360, self.sandbox_stage.width()))
        stage_h = float(max(280, self.sandbox_stage.height()))
        cx = max(108.0, min(stage_w - 108.0, float(pos_in_stage.x())))
        cy = max(108.0, min(stage_h - 108.0, float(pos_in_stage.y())))

        self.drag_ghost.setGeometry(self.sandbox_stage.rect())
        self.donut_overlay.summon_embedded(
            center_x=cx,
            center_y=cy,
            bounds_w=stage_w,
            bounds_h=stage_h,
            file_size=int(preset["size_bytes"]),
            category=str(preset["category"]),
        )
        self.drag_ghost.raise_()

    def _on_tile_drag_started(self, sample_key: str, pos_in_stage: QPointF) -> None:
        self._active_drag_key = sample_key
        preset = SAMPLE_PRESETS[sample_key]
        self._spawn_donut_for_sample(sample_key, pos_in_stage)
        self.drag_ghost.show_ghost(
            pos_in_stage,
            badge=str(preset["badge"]),
            accent_hex=str(preset["accent"]),
            label=str(preset["filename"]),
        )
        self.hint_pill.setText("Drop")
        self.hint_status.setText("onto any target size  ·  release in center to cancel")
        p = self._palette
        self.hint_status.setStyleSheet(
            f"QLabel {{ font-size: 12px; font-weight: 600; color: {p.text_secondary}; background: transparent; border: none; }}"
        )

    def _on_tile_drag_moved(self, sample_key: str, pos_in_stage: QPointF) -> None:
        if self._active_drag_key != sample_key:
            return
        self.drag_ghost.move_ghost(pos_in_stage)
        donut_x = pos_in_stage.x() - float(self.donut_overlay.x())
        donut_y = pos_in_stage.y() - float(self.donut_overlay.y())
        self.donut_overlay.select_segment_at(donut_x, donut_y)
        self.donut_overlay._refresh_hover_labels()

    def _on_tile_drag_finished(self, sample_key: str, pos_in_stage: QPointF) -> None:
        self.drag_ghost.hide_ghost()
        if self._active_drag_key != sample_key:
            return
        self._active_drag_key = None

        donut_x = pos_in_stage.x() - float(self.donut_overlay.x())
        donut_y = pos_in_stage.y() - float(self.donut_overlay.y())
        is_center = self.donut_overlay.is_center_cancel_at(donut_x, donut_y)
        chosen_seg = None if is_center else self.donut_overlay.select_segment_at(donut_x, donut_y)

        if is_center or chosen_seg is None:
            self.donut_overlay.cancel_and_dismiss()
            self._set_hint_cancelled()
            return

        if chosen_seg.is_custom and (chosen_seg.force_prompt or not self.donut_overlay.custom_configured):
            self._pending_sample_key = sample_key
            preset = SAMPLE_PRESETS[sample_key]
            self.donut_overlay.collapse_radial_ring()
            self.donut_overlay.open_custom_target_dialog(pending_paths=[Path(str(preset["filename"]))])
            return

        self._start_compression_sequence(sample_key, chosen_seg.to_drop_override())

    def _on_donut_override_submitted(self, _paths: list, override: object) -> None:
        sample_key = self._pending_sample_key or self.current_format
        if isinstance(override, DropTargetOverride):
            self._start_compression_sequence(sample_key, override)

    def _start_compression_sequence(
        self,
        sample_key: str,
        override: DropTargetOverride,
        immediate: bool = False,
    ) -> None:
        self.select_format(sample_key)
        self._pending_sample_key = sample_key
        self._pending_override = override
        self._progress_value = 5

        if immediate:
            self._finish_compression_sequence()
            return

        label = override.label or "Smolifying"
        self.donut_overlay.set_compressing(5, label)
        self.hint_pill.setText("SMOL")
        self.hint_status.setText(f"Compressing {SAMPLE_PRESETS[sample_key]['filename']} → {label}…")
        p = self._palette
        self.hint_status.setStyleSheet(
            f"QLabel {{ font-size: 12px; font-weight: 600; color: {p.info}; background: transparent; border: none; }}"
        )
        self._progress_timer.start()

    def _on_progress_tick(self) -> None:
        self._progress_value = min(100, self._progress_value + 7)
        label = (
            self._pending_override.label
            if (self._pending_override is not None and self._pending_override.label)
            else "Smolifying"
        )
        self.donut_overlay.set_compressing(self._progress_value, label)
        if self._progress_value >= 100:
            self._progress_timer.stop()
            self._finish_compression_sequence()

    def _compute_output_stats(
        self,
        sample_key: str,
        override: DropTargetOverride,
    ) -> Dict[str, Any]:
        preset = SAMPLE_PRESETS[sample_key]
        orig_name = str(preset["filename"])
        orig_bytes = int(preset["size_bytes"])
        p = Path(orig_name)

        if override.mode == CompressionMode.SMALLEST:
            suffix = "_smallest"
            out_bytes = max(32 * KB_BYTES, int(round(orig_bytes * 0.045)))
            skipped = False
            target_label = override.label or "Smallest"
        else:
            target_bytes = int(override.target_bytes or (200 * KB_BYTES))
            suffix = override.size_suffix or format_size_suffix("target_size", target_bytes)
            target_label = override.label or format_bytes(target_bytes)
            if target_bytes >= orig_bytes:
                out_bytes = orig_bytes
                skipped = True
            else:
                # Realistic SMOL output slightly below the requested ceiling
                out_bytes = max(16 * KB_BYTES, int(round(target_bytes * 0.93)))
                skipped = False

        base_out = f"{p.stem}{suffix}{p.suffix}"
        existing_names = {item["output_name"] for item in self.output_items}
        out_name = base_out
        counter = 1
        while out_name in existing_names:
            out_name = f"{p.stem}{suffix}_{counter}{p.suffix}"
            counter += 1

        _, _, pct_badge = format_reduction(orig_bytes, out_bytes)
        out_size_str = format_bytes(out_bytes)
        stats_text = "Already smaller" if skipped else f"{out_size_str} · {pct_badge}"

        return {
            "sample_key": sample_key,
            "badge": str(preset["badge"]),
            "accent": str(preset["accent"]),
            "original_name": orig_name,
            "original_size": str(preset["filesize_str"]),
            "output_name": out_name,
            "compressed_size": out_size_str,
            "reduction": "0%" if skipped else pct_badge,
            "stats_text": stats_text,
            "skipped": skipped,
            "target": target_label,
            "format": sample_key,
        }

    def _finish_compression_sequence(self) -> None:
        sample_key = self._pending_sample_key or self.current_format
        override = self._pending_override or DropTargetOverride(
            mode=CompressionMode.TARGET_SIZE,
            target_bytes=200 * KB_BYTES,
            label="200 KB",
            size_suffix="_200KB",
        )
        result = self._compute_output_stats(sample_key, override)
        self.last_result = result
        self.output_items.append(result)
        self.is_compressed = True

        # Ensure donut is visible & positioned if invoked programmatically without prior drag
        if not self.donut_overlay.isVisible():
            stage_w = float(max(360, self.sandbox_stage.width()))
            stage_h = float(max(280, self.sandbox_stage.height()))
            self.donut_overlay.summon_embedded(
                center_x=stage_w * 0.5,
                center_y=stage_h * 0.35,
                bounds_w=stage_w,
                bounds_h=stage_h,
                file_size=int(SAMPLE_PRESETS[sample_key]["size_bytes"]),
                category=str(SAMPLE_PRESETS[sample_key]["category"]),
            )

        if result["skipped"]:
            self.donut_overlay.show_outcome(
                DonutState.SUCCESS,
                "Already smol",
                "Skipped",
                auto_hide_ms=850,
            )
        else:
            # SMOL's green checkmark completion state (title="" draws the signature ✓)
            self.donut_overlay.show_outcome(
                DonutState.SUCCESS,
                "",
                "",
                auto_hide_ms=850,
            )

        chip = CompressedOutputChip(
            badge_text=str(result["badge"]),
            accent_hex=str(result["accent"]),
            output_name=str(result["output_name"]),
            stats_text=str(result["stats_text"]),
            skipped=bool(result["skipped"]),
            palette=self._palette,
            parent=self.output_list_widget,
        )
        self.output_flow.addWidget(chip)
        self.output_stack.setCurrentWidget(self.output_scroll)

        p = self._palette
        self.hint_pill.setText("Done ✓")
        self.hint_pill.setStyleSheet(
            "QLabel {"
            f"  background-color: {p.success_bg};"
            f"  color: {p.success};"
            "  font-size: 11px;"
            "  font-weight: 800;"
            "  border-radius: 5px;"
            "  padding: 2px 8px;"
            f"  border: 1px solid {p.success_border};"
            "}"
        )
        self.hint_status.setText("Compressed! Drag another sample file or click Continue.")
        self.hint_status.setStyleSheet(
            f"QLabel {{ font-size: 12px; font-weight: 600; color: {p.success}; background: transparent; border: none; }}"
        )
        self._stage_flash_anim.stop()
        self._stage_flash_anim.start()
        self._hint_reset_timer.start(2200)
        self.compression_completed.emit(result)

    # Support native QDrag/QDrop onto the sandbox stage as well
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # type: ignore[override]
        pos = QPointF(event.pos())
        self._spawn_donut_for_sample(self.current_format, pos)
        event.acceptProposedAction()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # type: ignore[override]
        pos = QPointF(event.pos())
        dx = pos.x() - float(self.donut_overlay.x())
        dy = pos.y() - float(self.donut_overlay.y())
        self.donut_overlay.select_segment_at(dx, dy)
        self.donut_overlay._refresh_hover_labels()
        event.acceptProposedAction()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:  # type: ignore[override]
        self.donut_overlay.hide_overlay()
        event.accept()

    def dropEvent(self, event: QDropEvent) -> None:  # type: ignore[override]
        pos = QPointF(event.pos())
        dx = pos.x() - float(self.donut_overlay.x())
        dy = pos.y() - float(self.donut_overlay.y())
        is_center = self.donut_overlay.is_center_cancel_at(dx, dy)
        chosen_seg = None if is_center else self.donut_overlay.select_segment_at(dx, dy)
        event.acceptProposedAction()
        if is_center or chosen_seg is None:
            self.donut_overlay.cancel_and_dismiss()
            self._set_hint_cancelled()
            return
        self._start_compression_sequence(self.current_format, chosen_seg.to_drop_override())

    def trigger_compression(
        self,
        target_label: str,
        target_bytes: Optional[int] = None,
        immediate: bool = True,
    ) -> None:
        """Programmatic helper to simulate dropping the current sample onto a target."""
        clean = target_label.strip().lower()
        mode = CompressionMode.SMALLEST if clean == "smallest" else CompressionMode.TARGET_SIZE
        resolved_bytes = target_bytes
        if mode == CompressionMode.TARGET_SIZE and resolved_bytes is None:
            for seg in self.donut_overlay.segments:
                if seg.label.lower() == clean and seg.target_bytes is not None:
                    resolved_bytes = seg.target_bytes
                    break
            if resolved_bytes is None:
                if clean.endswith("mb"):
                    resolved_bytes = int(float(clean[:-2].strip()) * MB_BYTES)
                elif clean.endswith("kb"):
                    resolved_bytes = int(float(clean[:-2].strip()) * KB_BYTES)
                else:
                    resolved_bytes = 200 * KB_BYTES
        suffix = format_size_suffix(mode.value, resolved_bytes)
        override = DropTargetOverride(
            mode=mode,
            target_bytes=resolved_bytes,
            label=target_label,
            size_suffix=suffix,
        )
        self._start_compression_sequence(self.current_format, override, immediate=immediate)

    def stop_animations(self) -> None:
        """Stop active tutorial timers and animations cleanly."""
        self._progress_timer.stop()
        self._hint_reset_timer.stop()
        self._stage_flash_anim.stop()
        self._apply_arena_border(0.0)
        self.drag_ghost.hide_ghost()
        self.donut_overlay.hide_overlay()
        for tile in self.sample_tiles.values():
            tile.stop_animations()

    def reset_demo(self) -> None:
        """Reset output chips and donut state."""
        self.stop_animations()
        self.is_compressed = False
        self.last_result = {}
        self.output_items.clear()
        while self.output_flow.count():
            item = self.output_flow.takeAt(0)
            if item is not None and item.widget() is not None:
                item.widget().deleteLater()
        self.output_stack.setCurrentWidget(self.empty_output_lbl)
        self._reset_hint_idle()


class OnboardingView(QDialog):
    """Clean, high-contrast 3-stage 'Get Started' onboarding view and interactive tutorial."""

    def __init__(self, config: Dict[str, Any], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._config = deepcopy(config)
        self._palette: ThemePalette = get_theme_palette(
            str(self._config.get("theme", "auto")),
            accent_color=self._config.get("accent_color"),
        )
        self._reduce_animations: bool = bool(self._config.get("reduce_animations", False))
        self._onboarding_completed = False
        self._ambient_angle = 42.0
        self._transition_anim: Optional[QPropertyAnimation] = None
        self._transition_effect: Optional[QGraphicsOpacityEffect] = None
        self._slide_anim: Optional[QVariantAnimation] = None
        load_brand_fonts()
        self.setWindowTitle("Welcome to SMOL")
        self.setObjectName("OnboardingView")
        self.setMinimumSize(780, 560)
        self.resize(820, 600)
        app_inst = QApplication.instance()
        if app_inst is not None and not app_inst.windowIcon().isNull():
            self.setWindowIcon(app_inst.windowIcon())

        self._ambient_timer = QTimer(self)
        self._ambient_timer.setInterval(16)
        self._ambient_timer.timeout.connect(self._on_ambient_tick)

        self._apply_dialog_styling()
        self._build_ui()
        self._sync_ambient_timer()

    @property
    def is_completed(self) -> bool:
        return self._onboarding_completed

    def _on_ambient_tick(self) -> None:
        if not self.isVisible():
            return
        self._ambient_angle = (self._ambient_angle + 0.9) % 360.0
        idx = self.stack.currentIndex()
        if idx == 0 and hasattr(self, "entry_donut"):
            self.entry_donut.set_gradient_angle(self._ambient_angle)
        elif idx == 2 and hasattr(self, "final_donut"):
            self.final_donut.set_gradient_angle(self._ambient_angle)

    def _sync_ambient_timer(self) -> None:
        if not self._reduce_animations and self.isVisible() and self.stack.currentIndex() in (0, 2):
            if not self._ambient_timer.isActive():
                self._ambient_timer.start()
        else:
            self._ambient_timer.stop()

    def _transition_to_page(self, index: int) -> None:
        """Switch stack page immediately and run a smooth fade-in transition."""
        if index != 1 and hasattr(self, "arena"):
            self.arena.stop_animations()

        if self._transition_anim is not None:
            self._transition_anim.stop()
        if self._transition_effect is not None:
            self._transition_effect.setOpacity(1.0)
            self._transition_effect.setEnabled(False)
        if self._slide_anim is not None:
            self._slide_anim.stop()

        self.stack.setCurrentIndex(index)
        self._sync_ambient_timer()

        target_page = self.stack.widget(index)
        if target_page is None or self._reduce_animations:
            return

        # Keep Stage 1 free of persistent graphics effects so embedded DonutOverlay paints cleanly.
        effect = target_page.graphicsEffect()
        if not isinstance(effect, QGraphicsOpacityEffect):
            effect = QGraphicsOpacityEffect(target_page)
            target_page.setGraphicsEffect(effect)
        effect.setEnabled(True)
        effect.setOpacity(0.0)
        self._transition_effect = effect

        anim = QPropertyAnimation(effect, b"opacity", self)
        anim.setDuration(230)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.finished.connect(lambda eff=effect: eff.setEnabled(False))
        self._transition_anim = anim
        anim.start()

        # Subtle vertical entrance lift on Entry and Final pages
        if index in (0, 2):
            base_top = 48
            layout = target_page.layout()
            if layout is not None:
                slide = QVariantAnimation(self)
                slide.setDuration(240)
                slide.setStartValue(14)
                slide.setEndValue(0)
                slide.setEasingCurve(QEasingCurve.OutCubic)

                def _apply_offset(val: Any) -> None:
                    off = int(val)
                    layout.setContentsMargins(52, base_top + off, 52, 44 - off)

                slide.valueChanged.connect(_apply_offset)
                slide.finished.connect(lambda: layout.setContentsMargins(52, base_top, 52, 44))
                self._slide_anim = slide
                slide.start()

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        self._sync_ambient_timer()

    def _stop_all_animations(self) -> None:
        self._ambient_timer.stop()
        if self._transition_anim is not None:
            self._transition_anim.stop()
        if self._transition_effect is not None:
            self._transition_effect.setEnabled(False)
        if self._slide_anim is not None:
            self._slide_anim.stop()
        if hasattr(self, "arena"):
            self.arena.stop_animations()

    def _complete_onboarding(self) -> None:
        self._onboarding_completed = True
        self._stop_all_animations()
        self.accept()

    def reject(self) -> None:  # type: ignore[override]
        self._onboarding_completed = False
        self._stop_all_animations()
        super().reject()

    def done(self, result: int) -> None:  # type: ignore[override]
        if result != QDialog.Accepted:
            self._onboarding_completed = False
        self._stop_all_animations()
        super().done(result)

    def closeEvent(self, event: QCloseEvent) -> None:  # type: ignore[override]
        self._onboarding_completed = False
        self._stop_all_animations()
        self.setResult(QDialog.Rejected)
        super().closeEvent(event)

    def _apply_dialog_styling(self) -> None:
        p = self._palette
        self.setStyleSheet(
            "QDialog#OnboardingView {"
            f"  background-color: {p.window_bg};"
            "}"
            "QDialog#OnboardingView QWidget {"
            "  font-family: 'Cantarell', 'Segoe UI', -apple-system, sans-serif;"
            f"  color: {p.text_primary};"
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
        p = self._palette
        page = QWidget()
        page.setObjectName("EntryPage")
        page.setStyleSheet(f"QWidget#EntryPage {{ background-color: {p.window_bg}; }}")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(52, 48, 52, 44)
        layout.setSpacing(18)
        layout.addStretch(1)

        logo_box = QHBoxLayout()
        logo_box.addStretch(1)
        self.entry_donut = BrandDonutMark(size=78)
        self.entry_donut.refresh_theme(p)
        logo_box.addWidget(self.entry_donut)
        logo_box.addStretch(1)
        layout.addLayout(logo_box)

        title_box = QHBoxLayout()
        title_box.addStretch(1)
        self.entry_wordmark = BrandWordmarkLabel(align_center=True)
        self.entry_wordmark.refresh_theme(p)
        self.entry_wordmark.setFixedHeight(34)
        self.entry_wordmark.setFixedWidth(130)
        title_box.addWidget(self.entry_wordmark)
        title_box.addStretch(1)
        layout.addLayout(title_box)

        tagline = QLabel("Hold. Drag. Drop. SMOL.")
        tagline.setAlignment(Qt.AlignCenter)
        tagline.setStyleSheet(
            f"QLabel {{ font-size: 20px; font-weight: 800; color: {p.text_primary}; background: transparent; border: none; }}"
        )
        layout.addWidget(tagline)

        value_desc = QLabel(
            "The instant, local-first file compressor.\n"
            "Shrink images, PDFs, Office docs, videos, and archives right from your cursor.\n"
            "Zero cloud uploads  ·  100% offline  ·  Originals untouched"
        )
        value_desc.setAlignment(Qt.AlignCenter)
        value_desc.setStyleSheet(
            f"QLabel {{ font-size: 13px; color: {p.text_secondary}; line-height: 1.5; background: transparent; border: none; }}"
        )
        value_desc.setWordWrap(True)
        layout.addWidget(value_desc)

        layout.addSpacing(8)

        pill_row = QHBoxLayout()
        pill_row.setSpacing(12)
        pill_row.addStretch(1)
        for dot_color, title_txt in (
            (p.success, "100% Offline & Private"),
            (p.info, "Radial Size Donut"),
            (p.accent, "Saved Beside Original"),
        ):
            pill = QFrame()
            pill.setObjectName("FeaturePill")
            pill.setStyleSheet(
                "QFrame#FeaturePill {"
                f"  background-color: {p.card_bg};"
                f"  border: 1px solid {p.border};"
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
                f"QLabel {{ font-size: 12px; font-weight: 700; color: {p.text_primary}; background: transparent; border: none; padding: 0px; }}"
            )
            p_lay.addWidget(t_lbl)
            pill_row.addWidget(pill)
        pill_row.addStretch(1)
        layout.addLayout(pill_row)

        layout.addSpacing(14)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.get_started_btn = QPushButton("Get Started  →")
        self.get_started_btn.setObjectName("PrimaryButton")
        self.get_started_btn.setAutoDefault(False)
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
        self._transition_to_page(1)

    def _build_tutorial_page(self) -> QWidget:
        p = self._palette
        page = QWidget()
        page.setObjectName("TutorialPage")
        page.setStyleSheet(f"QWidget#TutorialPage {{ background-color: {p.window_bg}; }}")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(32, 26, 32, 22)
        layout.setSpacing(16)

        trigger_key = str(self._config.get("trigger_key", "ctrl"))
        self.arena = InteractiveDonutArena(trigger_key=trigger_key, palette=p, parent=self)
        self.arena.compression_completed.connect(self._on_tutorial_compressed)
        layout.addWidget(self.arena, 1)

        footer = QHBoxLayout()
        footer.setSpacing(12)

        self.back_to_entry_btn = QPushButton("← Back")
        self.back_to_entry_btn.setAutoDefault(False)
        self.back_to_entry_btn.setCursor(Qt.PointingHandCursor)
        self.back_to_entry_btn.setStyleSheet(
            "QPushButton {"
            f"  background-color: {p.card_bg};"
            f"  color: {p.text_secondary};"
            f"  border: 1px solid {p.border_strong};"
            "  border-radius: 7px;"
            "  font-weight: 700;"
            "  font-size: 13px;"
            "  padding: 8px 18px;"
            "}"
            f"QPushButton:hover {{ background-color: {p.hover_bg}; color: {p.text_primary}; border-color: {p.accent}; }}"
        )
        self.back_to_entry_btn.clicked.connect(self._go_back_to_entry)
        footer.addWidget(self.back_to_entry_btn)

        footer.addStretch(1)

        self.tutorial_next_btn = QPushButton("Continue  →")
        self.tutorial_next_btn.setObjectName("PrimaryButton")
        self.tutorial_next_btn.setAutoDefault(False)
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
        self.arena.donut_overlay.hide_overlay()
        self._transition_to_page(0)

    def _go_to_final(self) -> None:
        self.arena.donut_overlay.hide_overlay()
        self._transition_to_page(2)

    def _build_final_page(self) -> QWidget:
        p = self._palette
        page = QWidget()
        page.setObjectName("FinalPage")
        page.setStyleSheet(f"QWidget#FinalPage {{ background-color: {p.window_bg}; }}")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(52, 48, 52, 44)
        layout.setSpacing(20)
        layout.addStretch(1)

        badge_row = QHBoxLayout()
        badge_row.addStretch(1)
        self.final_donut = BrandDonutMark(size=72)
        self.final_donut.refresh_theme(p)
        badge_row.addWidget(self.final_donut)
        badge_row.addStretch(1)
        layout.addLayout(badge_row)

        all_set_title = QLabel("You're all set!")
        all_set_title.setAlignment(Qt.AlignCenter)
        all_set_title.setStyleSheet(
            f"QLabel {{ font-size: 22px; font-weight: 800; color: {p.text_primary}; background: transparent; border: none; }}"
        )
        layout.addWidget(all_set_title)

        trigger_lbl = format_trigger_key_label(str(self._config.get("trigger_key", "ctrl")))
        recap_card = QFrame()
        recap_card.setObjectName("RecapCard")
        recap_card.setMinimumWidth(480)
        recap_card.setStyleSheet(
            "QFrame#RecapCard {"
            f"  background-color: {p.card_bg};"
            f"  border: 1px solid {p.border};"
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
                f"  background-color: {p.accent};"
                f"  color: {p.text_on_accent};"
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
                f"QLabel {{ font-size: 13px; color: {p.text_primary}; background: transparent; border: none; padding: 0px; }}"
            )
            row.addWidget(t_lbl, 1)
            rc_layout.addLayout(row)

        recap_box = QHBoxLayout()
        recap_box.addStretch(1)
        recap_box.addWidget(recap_card)
        recap_box.addStretch(1)
        layout.addLayout(recap_box)

        layout.addSpacing(12)

        start_row = QHBoxLayout()
        start_row.addStretch(1)
        self.start_btn = QPushButton("Start using SMOL  →")
        self.start_btn.setObjectName("PrimaryButton")
        self.start_btn.setAutoDefault(False)
        self.start_btn.setCursor(Qt.PointingHandCursor)
        self.start_btn.setStyleSheet(
            "QPushButton {"
            "  background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #047857, stop:1 #0284c7);"
            "  color: #ffffff;"
            "  font-size: 15px;"
            "  font-weight: 800;"
            "  padding: 13px 46px;"
            "  border-radius: 10px;"
            "  border: none;"
            "}"
            "QPushButton:hover {"
            "  background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #065f46, stop:1 #0369a1);"
            "}"
        )
        self.start_btn.clicked.connect(self._complete_onboarding)
        start_row.addWidget(self.start_btn)
        start_row.addStretch(1)
        layout.addLayout(start_row)

        layout.addStretch(1)
        return page

    def _on_tutorial_compressed(self, _result: Dict[str, Any]) -> None:
        """When compression succeeds in tutorial, highlight Continue button."""
        self.tutorial_next_btn.setStyleSheet(
            "QPushButton {"
            "  background-color: #047857;"
            "  color: #ffffff;"
            "  font-size: 13px;"
            "  font-weight: 800;"
            "  padding: 9px 26px;"
            "  border-radius: 8px;"
            "  border: none;"
            "}"
            "QPushButton:hover {"
            "  background-color: #065f46;"
            "}"
        )

    def simulate_tutorial_drop(self, target_label: str = "200 KB") -> None:
        """Helper to programmatically simulate tutorial drop for testing."""
        self.arena.trigger_compression(target_label, immediate=True)

    def updated_config(self) -> Dict[str, Any]:
        """Return updated config marking first_run_completed = True."""
        cfg = deepcopy(self._config)
        cfg["first_run_completed"] = True
        return cfg
