"""Floating cursor-following donut overlay widget with animated radial size ring.

Renders a frameless, translucent, always-on-top custom QPainter ring target
that smoothly tracks the pointer and fans out radial target-size petals
(50 KB, 100 KB, 200 KB, 500 KB, 1 MB, Smallest, and optional Custom) when
files are dragged near or over the donut.
"""

from dataclasses import dataclass
from enum import Enum
import math
from pathlib import Path
import time
from typing import Callable, List, Optional, Tuple

from PyQt5.QtCore import (
    QEasingCurve,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRectF,
    Qt,
    QTimer,
    pyqtProperty,
    pyqtSignal,
)
from PyQt5.QtGui import (
    QColor,
    QConicalGradient,
    QCursor,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QFont,
    QFontMetricsF,
    QPainter,
    QPainterPath,
    QPen,
)
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from smol.config.defaults import KB_BYTES, MB_BYTES
from smol.core.models import CompressionMode, DropTargetOverride
from smol.utils.file_ops import format_size_suffix


class DonutState(Enum):
    """Visual lifecycle states for the signature SMOL donut."""

    IDLE = "idle"
    SUMMONED = "summoned"
    HOVER_READY = "hover_ready"
    COMPRESSING = "compressing"
    SUCCESS = "success"
    ERROR = "error"
    WARNING = "warning"


@dataclass(frozen=True)
class RadialSegment:
    """Represents a single target-size petal around the donut ring."""

    key: str
    label: str
    mode: CompressionMode
    target_bytes: Optional[int]
    size_suffix: str
    has_branch: bool = False
    is_custom: bool = False

    def to_drop_override(self) -> DropTargetOverride:
        return DropTargetOverride(
            mode=self.mode,
            target_bytes=self.target_bytes,
            label=self.label,
            size_suffix=self.size_suffix,
        )


@dataclass(frozen=True)
class InnerTextLayout:
    """Computed font and bounding geometry for text inside the donut inner ring."""

    safe_rect: QRectF
    title_font: QFont
    title_rect: QRectF
    title_flags: int
    sub_font: Optional[QFont]
    sub_rect: Optional[QRectF]
    sub_flags: int


DEFAULT_RADIAL_SEGMENTS: List[RadialSegment] = [
    RadialSegment("50KB", "50 KB", CompressionMode.TARGET_SIZE, 50 * KB_BYTES, "_50KB"),
    RadialSegment("100KB", "100 KB", CompressionMode.TARGET_SIZE, 100 * KB_BYTES, "_100KB"),
    RadialSegment("200KB", "200 KB", CompressionMode.TARGET_SIZE, 200 * KB_BYTES, "_200KB"),
    RadialSegment("500KB", "500 KB", CompressionMode.TARGET_SIZE, 500 * KB_BYTES, "_500KB"),
    RadialSegment("1MB", "1 MB", CompressionMode.TARGET_SIZE, MB_BYTES, "_1MB"),
    RadialSegment(
        "smallest_custom",
        "Smallest / Custom",
        CompressionMode.SMALLEST,
        None,
        "_smallest",
        has_branch=True,
    ),
]


def _format_target_label(target_bytes: int) -> str:
    """Format byte count cleanly as e.g. '75 KB' or '1.5 MB'."""
    suffix = format_size_suffix("target_size", target_bytes).lstrip("_")
    if suffix.endswith("KB"):
        return suffix[:-2] + " KB"
    if suffix.endswith("MB"):
        return suffix[:-2] + " MB"
    return suffix


class CustomTargetDialog(QDialog):
    """Lightweight themed prompt for entering a custom target size (KB or MB)."""

    def __init__(
        self,
        initial_value: float = 150.0,
        initial_unit: str = "KB",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Custom Target Size")
        self.setWindowFlags(Qt.Dialog | Qt.WindowStaysOnTopHint)
        self.setMinimumWidth(280)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        title = QLabel("Custom max target size")
        title.setStyleSheet("font-weight: 600; font-size: 13px;")
        root.addWidget(title)

        hint = QLabel("Saved for future Custom drops and Preferences.")
        hint.setObjectName("SubtitleLabel")
        hint.setWordWrap(True)
        root.addWidget(hint)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.value_spin = QDoubleSpinBox()
        self.value_spin.setRange(1.0, 102400.0)
        self.value_spin.setDecimals(1)
        self.value_spin.setSingleStep(10.0)
        self.value_spin.setValue(max(1.0, float(initial_value)))
        row.addWidget(self.value_spin, 1)

        self.unit_combo = QComboBox()
        self.unit_combo.addItems(["KB", "MB"])
        idx = self.unit_combo.findText(str(initial_unit or "KB").upper())
        if idx >= 0:
            self.unit_combo.setCurrentIndex(idx)
        row.addWidget(self.unit_combo)
        root.addLayout(row)

        buttons = QHBoxLayout()
        buttons.addStretch()
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.reject)
        self.apply_btn = QPushButton("Apply")
        self.apply_btn.setObjectName("PrimaryButton")
        self.apply_btn.setDefault(True)
        self.apply_btn.clicked.connect(self.accept)
        buttons.addWidget(self.cancel_btn)
        buttons.addWidget(self.apply_btn)
        root.addLayout(buttons)

        self.value_spin.selectAll()
        self.value_spin.setFocus()

    def selected_value(self) -> float:
        return float(self.value_spin.value())

    def selected_unit(self) -> str:
        return str(self.unit_combo.currentText()).upper()

    def selected_target_bytes(self) -> int:
        mult = MB_BYTES if self.selected_unit() == "MB" else KB_BYTES
        return max(KB_BYTES, int(round(self.selected_value() * mult)))


class DonutOverlay(QWidget):
    """Translucent circular drop target widget with animated radial target ring."""

    files_dropped = pyqtSignal(list)
    files_dropped_with_override = pyqtSignal(list, object)
    custom_target_updated = pyqtSignal(float, str, int)
    position_changed = pyqtSignal(int, int)
    cancel_requested = pyqtSignal()
    visibility_changed = pyqtSignal(bool)

    _CANVAS_SIZE = 400
    _FRAME_MS = 16  # ~60fps animation & tracking tick
    _CORE_RADIUS = 42.0
    _CORE_THICKNESS = 13.0
    _RADIAL_INNER_HIT = 54.0
    _RADIAL_OUTER_HIT = 148.0
    _BRANCH_INNER_HIT = 122.0
    _BRANCH_OUTER_HIT = 194.0
    _BRANCH_FAN_SPAN_DEG = 86.0
    _BRANCH_GAP_DEG = 5.0

    def __init__(
        self,
        cursor_provider: Optional[Callable[[], Tuple[int, int]]] = None,
        mouse_pressed_provider: Optional[Callable[[], bool]] = None,
        trigger_key: str = "ctrl",
        trigger_key_pressed_provider: Optional[Callable[[], bool]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._cursor_provider = cursor_provider
        self._mouse_pressed_provider = mouse_pressed_provider
        self._trigger_key = str(trigger_key or "ctrl").strip().lower()
        self._trigger_key_pressed_provider = trigger_key_pressed_provider

        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setFixedSize(self._CANVAS_SIZE, self._CANVAS_SIZE)

        self._state: DonutState = DonutState.IDLE
        self._manual_pinned = False
        self._drag_active = False
        self._progress: float = 0.0
        self._hover_count: int = 0
        self._status_title: str = "SMOL"
        self._status_subtitle: str = "Drop here"

        # Smooth 60fps animation state
        self._phase: float = 0.0
        self._scale_current: float = 0.72
        self._scale_target: float = 1.0
        self._pos_x: Optional[float] = None
        self._pos_y: Optional[float] = None
        self._placed_pos: Optional[Tuple[float, float]] = None
        self._repositioning: bool = False
        self._reposition_drag_offset: Optional[QPoint] = None
        self._reposition_mouse_confirmed_down: bool = False
        self._last_left_press_time: Optional[float] = None
        self._last_left_release_time: Optional[float] = None
        self._last_left_press_pos: Optional[QPoint] = None
        self._locked_during_hover = False

        # Saved custom target state
        self._custom_value: float = 150.0
        self._custom_unit: str = "KB"
        self._custom_target_bytes: int = 150 * KB_BYTES
        self._custom_configured: bool = False

        # Radial target-size ring state
        self._segments: List[RadialSegment] = list(DEFAULT_RADIAL_SEGMENTS)
        self._branch_segments: List[RadialSegment] = self._build_branch_segments()
        self._radial_progress: float = 0.0
        self._branch_progress: float = 0.0
        self._branch_open: bool = False
        self._hovered_segment_index: Optional[int] = None
        self._hovered_branch_index: Optional[int] = None
        self._center_cancel_hovered: bool = False
        self._center_cancel_weight: float = 0.0
        self._segment_hover_weights: List[float] = [0.0] * len(self._segments)
        self._branch_hover_weights: List[float] = [0.0] * len(self._branch_segments)

        self._pending_custom_paths: List[Path] = []
        self._custom_dialog: Optional[CustomTargetDialog] = None

        self._radial_anim = QPropertyAnimation(self, b"radialProgress", self)
        self._radial_anim.setDuration(220)
        self._radial_anim.setEasingCurve(QEasingCurve.OutCubic)

        self._branch_anim = QPropertyAnimation(self, b"branchProgress", self)
        self._branch_anim.setDuration(200)
        self._branch_anim.setEasingCurve(QEasingCurve.OutCubic)

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(self._FRAME_MS)
        self._anim_timer.timeout.connect(self._on_tick)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide_overlay)

    @pyqtProperty(float)
    def radialProgress(self) -> float:
        return self._radial_progress

    @radialProgress.setter
    def radialProgress(self, value: float) -> None:
        self._radial_progress = max(0.0, min(1.0, float(value)))
        self.update()

    @pyqtProperty(float)
    def branchProgress(self) -> float:
        return self._branch_progress

    @branchProgress.setter
    def branchProgress(self, value: float) -> None:
        self._branch_progress = max(0.0, min(1.0, float(value)))
        self.update()

    @property
    def state(self) -> DonutState:
        return self._state

    @property
    def is_manual_pinned(self) -> bool:
        return self._manual_pinned

    @property
    def is_drag_active(self) -> bool:
        return self._drag_active

    @property
    def is_repositioning(self) -> bool:
        return self._repositioning

    @property
    def placed_position(self) -> Optional[Tuple[int, int]]:
        if self._placed_pos is None:
            return None
        return (int(round(self._placed_pos[0])), int(round(self._placed_pos[1])))

    def set_trigger_key(self, trigger_key: str) -> None:
        self._trigger_key = str(trigger_key or "ctrl").strip().lower()

    def set_placed_position(self, x: Optional[int], y: Optional[int]) -> None:
        """Set or clear a user-placed screen origin for the donut."""
        if x is None or y is None:
            self._placed_pos = None
            return
        cx, cy = self._clamp_window_origin(float(x), float(y))
        self._placed_pos = (cx, cy)
        if self.isVisible():
            self._pos_x = cx
            self._pos_y = cy
            self.move(int(round(cx)), int(round(cy)))

    def reset_placed_position(self) -> None:
        """Clear any user-placed position so the donut follows the cursor again."""
        self._placed_pos = None
        if self.isVisible() and not self._repositioning:
            self._snap_to_cursor(initial=True)

    def set_drag_active(self, active: bool) -> None:
        """Explicitly mark whether an active file drag session is approaching/hovering."""
        flag = bool(active)
        if self._drag_active == flag:
            return
        self._drag_active = flag
        if not flag:
            self.collapse_radial_ring()
            if self._state == DonutState.HOVER_READY:
                self._state = DonutState.SUMMONED
                self._scale_target = 1.0
                self._status_title = "SMOL"
                self._status_subtitle = "Drop file"
                self.update()

    @property
    def segments(self) -> List[RadialSegment]:
        return list(self._segments)

    @property
    def branch_segments(self) -> List[RadialSegment]:
        return list(self._branch_segments)

    @property
    def branch_open(self) -> bool:
        return self._branch_open

    @property
    def custom_configured(self) -> bool:
        return self._custom_configured

    @property
    def custom_target_bytes(self) -> int:
        return self._custom_target_bytes

    @property
    def center_cancel_hovered(self) -> bool:
        return self._center_cancel_hovered

    @property
    def hovered_segment(self) -> Optional[RadialSegment]:
        if self._hovered_branch_index is not None:
            if 0 <= self._hovered_branch_index < len(self._branch_segments):
                return self._branch_segments[self._hovered_branch_index]
        if self._hovered_segment_index is not None:
            if 0 <= self._hovered_segment_index < len(self._segments):
                return self._segments[self._hovered_segment_index]
        return None

    def _build_branch_segments(self) -> List[RadialSegment]:
        smallest_seg = RadialSegment(
            "smallest",
            "Smallest",
            CompressionMode.SMALLEST,
            None,
            "_smallest",
        )
        suffix = format_size_suffix("target_size", self._custom_target_bytes)
        if self._custom_configured:
            size_label = _format_target_label(self._custom_target_bytes)
            custom_label = f"Custom ({size_label})"
        else:
            custom_label = "Custom"
        custom_seg = RadialSegment(
            "custom",
            custom_label,
            CompressionMode.TARGET_SIZE,
            self._custom_target_bytes,
            suffix,
            is_custom=True,
        )
        return [smallest_seg, custom_seg]

    def set_custom_target(
        self,
        target_bytes: Optional[int],
        value: Optional[float] = None,
        unit: Optional[str] = None,
        configured: Optional[bool] = None,
    ) -> None:
        """Update the saved custom target size shown inside the Smallest / Custom branch."""
        if target_bytes is not None and target_bytes > 0:
            clean_bytes = max(KB_BYTES, int(target_bytes))
            self._custom_target_bytes = clean_bytes
            if unit is not None:
                self._custom_unit = "MB" if str(unit).upper() == "MB" else "KB"
            else:
                self._custom_unit = "MB" if clean_bytes >= MB_BYTES else "KB"
            if value is not None:
                self._custom_value = max(1.0, float(value))
            else:
                denom = float(MB_BYTES if self._custom_unit == "MB" else KB_BYTES)
                self._custom_value = round(clean_bytes / denom, 2)
            self._custom_configured = True if configured is None else bool(configured)
        else:
            self._custom_value = 150.0
            self._custom_unit = "KB"
            self._custom_target_bytes = 150 * KB_BYTES
            self._custom_configured = False if configured is None else bool(configured)

        self._branch_segments = self._build_branch_segments()
        self._branch_hover_weights = [0.0] * len(self._branch_segments)
        self._refresh_hover_labels()
        self.update()

    def _animate_radial(self, expand: bool) -> None:
        self._radial_anim.stop()
        self._radial_anim.setDuration(220 if expand else 170)
        self._radial_anim.setEasingCurve(
            QEasingCurve.OutBack if expand else QEasingCurve.InOutCubic
        )
        self._radial_anim.setStartValue(self._radial_progress)
        self._radial_anim.setEndValue(1.0 if expand else 0.0)
        self._radial_anim.start()

    def _set_branch_open(self, open_branch: bool) -> None:
        if self._branch_open == open_branch:
            return
        self._branch_open = open_branch
        self._branch_anim.stop()
        self._branch_anim.setDuration(210 if open_branch else 155)
        self._branch_anim.setEasingCurve(
            QEasingCurve.OutBack if open_branch else QEasingCurve.InOutCubic
        )
        self._branch_anim.setStartValue(self._branch_progress)
        self._branch_anim.setEndValue(1.0 if open_branch else 0.0)
        self._branch_anim.start()

    def expand_radial_ring(self) -> None:
        """Fan out the radial target-size petals smoothly around the donut."""
        self._animate_radial(True)

    def collapse_radial_ring(self) -> None:
        """Collapse the radial target-size petals and sub-branch smoothly back into the donut."""
        self._hovered_segment_index = None
        self._hovered_branch_index = None
        self._center_cancel_hovered = False
        self._center_cancel_weight = 0.0
        self._set_branch_open(False)
        self._animate_radial(False)

    def summon(self, manual_pinned: bool = False) -> None:
        """Show the donut near the cursor and begin smooth 60fps tracking."""
        if self._state == DonutState.COMPRESSING:
            self.raise_()
            return
        was_visible = self.isVisible()
        self._hide_timer.stop()
        self._manual_pinned = manual_pinned
        self._drag_active = False
        self._locked_during_hover = False
        self._hover_count = 0
        self._progress = 0.0
        self._hovered_segment_index = None
        self._hovered_branch_index = None
        self._center_cancel_hovered = False
        self._center_cancel_weight = 0.0
        self._branch_open = False
        self._radial_anim.stop()
        self._branch_anim.stop()
        self._radial_progress = 0.0
        self._branch_progress = 0.0
        self._state = DonutState.SUMMONED
        self._clear_reposition_state()
        self._status_title = "SMOL"
        self._status_subtitle = "Drop file"
        self._scale_target = 1.0
        if not was_visible:
            self._scale_current = 0.65
            if self._placed_pos is not None:
                px, py = self._clamp_window_origin(self._placed_pos[0], self._placed_pos[1])
                self._pos_x = px
                self._pos_y = py
                self.move(int(round(px)), int(round(py)))
            else:
                self._snap_to_cursor(initial=True)
            self.show()
            self.raise_()
        if not self._anim_timer.isActive():
            self._anim_timer.start()
        self.update()
        if not was_visible:
            self.visibility_changed.emit(True)

    def set_compressing(self, progress: int = 0, label: Optional[str] = None) -> None:
        """Transition donut into compressing progress ring state."""
        was_visible = self.isVisible()
        self._hide_timer.stop()
        self._drag_active = False
        self._locked_during_hover = True
        self._hovered_segment_index = None
        self._hovered_branch_index = None
        self._center_cancel_hovered = False
        self._center_cancel_weight = 0.0
        self._set_branch_open(False)
        if self._radial_progress > 0.0:
            self._animate_radial(False)
        self._state = DonutState.COMPRESSING
        self._progress = max(0.0, min(100.0, float(progress)))
        self._status_title = f"{int(round(self._progress))}%"
        self._status_subtitle = label or "Smolifying"
        self._scale_target = 1.02
        if not was_visible:
            if self._placed_pos is not None:
                px, py = self._clamp_window_origin(self._placed_pos[0], self._placed_pos[1])
                self._pos_x = px
                self._pos_y = py
                self.move(int(round(px)), int(round(py)))
            else:
                self._snap_to_cursor(initial=True)
            self.show()
            self.raise_()
        if not self._anim_timer.isActive():
            self._anim_timer.start()
        self.update()
        if not was_visible:
            self.visibility_changed.emit(True)

    def show_outcome(
        self,
        state: DonutState,
        title: str,
        subtitle: str = "",
        auto_hide_ms: int = 1600,
    ) -> None:
        """Display final success, warning, or error state and auto-hide cleanly."""
        was_visible = self.isVisible()
        self._state = state
        self._drag_active = False
        self._locked_during_hover = True
        self._manual_pinned = False
        self._hovered_segment_index = None
        self._hovered_branch_index = None
        self._center_cancel_hovered = False
        self._center_cancel_weight = 0.0
        self._branch_open = False
        self._radial_anim.stop()
        self._branch_anim.stop()
        self._radial_progress = 0.0
        self._branch_progress = 0.0
        self._status_title = title
        self._status_subtitle = subtitle
        self._scale_target = 1.06 if state == DonutState.SUCCESS else 1.0
        if not was_visible:
            if self._placed_pos is not None:
                px, py = self._clamp_window_origin(self._placed_pos[0], self._placed_pos[1])
                self._pos_x = px
                self._pos_y = py
                self.move(int(round(px)), int(round(py)))
            else:
                self._snap_to_cursor(initial=True)
            self.show()
            self.raise_()
        if not self._anim_timer.isActive():
            self._anim_timer.start()
        self.update()
        if not was_visible:
            self.visibility_changed.emit(True)
        if auto_hide_ms > 0:
            self._hide_timer.start(auto_hide_ms)

    def hide_overlay(self) -> None:
        """Hide donut cleanly and stop all animation timers so idle CPU stays at zero."""
        was_visible = self.isVisible() or self._state != DonutState.IDLE
        self._hide_timer.stop()
        self._radial_anim.stop()
        self._branch_anim.stop()
        self._anim_timer.stop()
        if self._custom_dialog is not None:
            try:
                self._custom_dialog.reject()
            except Exception:
                pass
            self._custom_dialog = None
        self._pending_custom_paths = []
        self._state = DonutState.IDLE
        self._manual_pinned = False
        self._drag_active = False
        self._clear_reposition_state()
        self._locked_during_hover = False
        self._hover_count = 0
        self._progress = 0.0
        self._radial_progress = 0.0
        self._branch_progress = 0.0
        self._branch_open = False
        self._hovered_segment_index = None
        self._hovered_branch_index = None
        self._center_cancel_hovered = False
        self._center_cancel_weight = 0.0
        self._segment_hover_weights = [0.0] * len(self._segments)
        self._branch_hover_weights = [0.0] * len(self._branch_segments)
        self._status_title = "SMOL"
        self._status_subtitle = "Drop file"
        self._pos_x = None
        self._pos_y = None
        self.hide()
        if was_visible:
            self.visibility_changed.emit(False)

    def cancel_and_dismiss(self) -> None:
        """Cancel the current drag/drop interaction, reset state, and hide immediately."""
        self.hide_overlay()
        self.cancel_requested.emit()

    def is_center_cancel_at(self, x: float, y: float) -> bool:
        """Return True when local coordinates (x, y) lie inside the center cancel hole/core."""
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        dist = math.hypot(float(x) - cx, float(y) - cy)
        return dist < self._RADIAL_INNER_HIT

    def _branch_parent_index(self) -> Optional[int]:
        for idx, seg in enumerate(self._segments):
            if seg.has_branch:
                return idx
        return None

    def _branch_parent_mid_deg(self) -> Optional[float]:
        idx = self._branch_parent_index()
        if idx is None or not self._segments:
            return None
        step = 360.0 / float(len(self._segments))
        return idx * step + (step / 2.0)

    def segment_at_point(self, x: float, y: float) -> Optional[int]:
        """Return index of primary radial segment at local coordinates (x, y), or None."""
        if not self._segments:
            return None
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        dx = float(x) - cx
        dy = float(y) - cy
        dist = math.hypot(dx, dy)
        outer_limit = self._BRANCH_INNER_HIT if (self._branch_open or self._branch_progress > 0.12) else self._RADIAL_OUTER_HIT
        if dist < self._RADIAL_INNER_HIT or dist > outer_limit:
            return None

        # Angle clockwise from 12 o'clock (top) in [0, 360)
        angle_deg = (math.degrees(math.atan2(dy, dx)) + 90.0) % 360.0
        step = 360.0 / float(len(self._segments))
        idx = int(angle_deg // step) % len(self._segments)
        return idx

    def branch_segment_at_point(self, x: float, y: float) -> Optional[int]:
        """Return index (0=Smallest, 1=Custom) of fanned-out branch petal, or None."""
        if not (self._branch_open or self._branch_progress > 0.12):
            return None
        mid_deg = self._branch_parent_mid_deg()
        if mid_deg is None:
            return None

        cx = self.width() / 2.0
        cy = self.height() / 2.0
        dx = float(x) - cx
        dy = float(y) - cy
        dist = math.hypot(dx, dy)
        if dist < self._BRANCH_INNER_HIT or dist > self._BRANCH_OUTER_HIT:
            return None

        angle_deg = (math.degrees(math.atan2(dy, dx)) + 90.0) % 360.0
        delta = ((angle_deg - mid_deg + 180.0) % 360.0) - 180.0
        half_fan = (self._BRANCH_FAN_SPAN_DEG / 2.0) + 3.0
        if abs(delta) > half_fan:
            return None
        return 0 if delta < 0.0 else 1

    def select_segment_at(self, x: float, y: float) -> Optional[RadialSegment]:
        """Update hovered radial segment, branch choice, or center cancel state."""
        if self.is_center_cancel_at(x, y):
            changed = (
                self._hovered_segment_index is not None
                or self._hovered_branch_index is not None
                or not self._center_cancel_hovered
            )
            self._hovered_segment_index = None
            self._hovered_branch_index = None
            self._center_cancel_hovered = True
            self._set_branch_open(False)
            if changed:
                self._refresh_hover_labels()
                self.update()
            return None

        branch_idx = self.branch_segment_at_point(x, y)
        parent_idx = self._branch_parent_index()

        if branch_idx is not None and parent_idx is not None:
            changed = (
                self._hovered_branch_index != branch_idx
                or self._hovered_segment_index != parent_idx
                or self._center_cancel_hovered
            )
            self._hovered_branch_index = branch_idx
            self._hovered_segment_index = parent_idx
            self._center_cancel_hovered = False
            self._set_branch_open(True)
            if changed:
                self._refresh_hover_labels()
                self.update()
            return self.hovered_segment

        idx = self.segment_at_point(x, y)
        should_open_branch = idx is not None and self._segments[idx].has_branch
        changed = (
            idx != self._hovered_segment_index
            or self._hovered_branch_index is not None
            or self._center_cancel_hovered
        )
        self._hovered_branch_index = None
        self._hovered_segment_index = idx
        self._center_cancel_hovered = False
        self._set_branch_open(should_open_branch)
        if changed:
            self._refresh_hover_labels()
            self.update()
        return self.hovered_segment

    def _refresh_hover_labels(self) -> None:
        seg = self.hovered_segment
        if seg is not None:
            self._status_title = seg.label
            if seg.is_custom and not self._custom_configured:
                self._status_subtitle = "Set size…"
            elif self._hover_count > 0:
                self._status_subtitle = (
                    f"{self._hover_count} file"
                    if self._hover_count == 1
                    else f"{self._hover_count} files"
                )
            else:
                self._status_subtitle = "Choose" if seg.has_branch else "Target"
        elif self._state == DonutState.HOVER_READY:
            self._status_title = "Cancel"
            self._status_subtitle = "Dismiss" if self._center_cancel_hovered else "Release"
        else:
            self._status_title = "SMOL"
            self._status_subtitle = "Drop file"

    def apply_custom_target_input(
        self,
        value: float,
        unit: str,
        paths: Optional[List[Path]] = None,
    ) -> DropTargetOverride:
        """Apply and emit a user-entered custom target size, optionally submitting paths."""
        clean_unit = "MB" if str(unit or "KB").strip().upper() == "MB" else "KB"
        clean_val = max(1.0, float(value))
        mult = MB_BYTES if clean_unit == "MB" else KB_BYTES
        target_bytes = max(KB_BYTES, int(round(clean_val * mult)))

        self.set_custom_target(
            target_bytes,
            value=clean_val,
            unit=clean_unit,
            configured=True,
        )
        self.custom_target_updated.emit(clean_val, clean_unit, target_bytes)

        custom_seg = self._branch_segments[1]
        override = custom_seg.to_drop_override()
        if paths:
            self._manual_pinned = False
            self.set_compressing(5, custom_seg.label)
            self.files_dropped_with_override.emit(paths, override)
            self.files_dropped.emit(paths)
        return override

    def open_custom_target_dialog(self, pending_paths: Optional[List[Path]] = None) -> None:
        """Open the custom target size dialog to configure or edit the saved Custom value."""
        if self._custom_dialog is not None:
            return
        dlg = CustomTargetDialog(
            initial_value=self._custom_value,
            initial_unit=self._custom_unit,
            parent=None,
        )
        self._custom_dialog = dlg
        if self.isVisible():
            geo = self.geometry()
            dlg.move(
                geo.center().x() - dlg.sizeHint().width() // 2,
                geo.center().y() - dlg.sizeHint().height() // 2,
            )

        accepted = dlg.exec_() == QDialog.Accepted
        self._custom_dialog = None
        if accepted:
            self.apply_custom_target_input(
                dlg.selected_value(),
                dlg.selected_unit(),
                paths=pending_paths,
            )
        else:
            if pending_paths:
                self.hide_overlay()

    def _prompt_custom_target_for_drop(self) -> None:
        paths = list(self._pending_custom_paths)
        self._pending_custom_paths = []
        if not paths:
            return
        self.open_custom_target_dialog(pending_paths=paths)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self.cancel_and_dismiss()
            event.accept()
            return
        super().keyPressEvent(event)

    def _is_trigger_key_held(self, event=None) -> bool:
        """Return True if the configured trigger key is currently pressed."""
        if self._trigger_key_pressed_provider is not None:
            try:
                if self._trigger_key_pressed_provider():
                    return True
            except Exception:
                pass

        mods = event.modifiers() if event is not None else QApplication.keyboardModifiers()
        key = self._trigger_key
        if key in ("ctrl", "ctrl_l", "ctrl_r", "control"):
            return bool(mods & Qt.ControlModifier)
        if key in ("alt", "alt_l", "alt_r", "alt_gr"):
            return bool(mods & Qt.AltModifier)
        if key in ("shift", "shift_l", "shift_r"):
            return bool(mods & Qt.ShiftModifier)
        if key in ("super", "super_l", "super_r", "meta", "win", "cmd"):
            return bool(mods & Qt.MetaModifier)
        return False

    def mouseMoveEvent(self, event) -> None:
        if self._repositioning:
            gpos = event.globalPos()
            self._move_for_reposition(gpos.x(), gpos.y())
            event.accept()
            return

        # Never expand radial target options on casual cursor hover; only respond when
        # a file drag session is actively in progress.
        if self._state in (DonutState.SUMMONED, DonutState.HOVER_READY):
            if self._drag_active:
                pos = event.pos()
                cx = self.width() / 2.0
                cy = self.height() / 2.0
                dist = math.hypot(pos.x() - cx, pos.y() - cy)
                if dist >= self._RADIAL_INNER_HIT and self._radial_progress < 0.05:
                    self.expand_radial_ring()
                if self._radial_progress > 0.1 or dist >= self._RADIAL_INNER_HIT:
                    self.select_segment_at(pos.x(), pos.y())
            elif self._radial_progress > 0.0 or self._branch_open or self._hovered_segment_index is not None:
                self.collapse_radial_ring()
                self._status_title = "SMOL"
                self._status_subtitle = "Drop file"
                self.update()
        super().mouseMoveEvent(event)

    def _clear_reposition_state(self) -> None:
        self._repositioning = False
        self._reposition_drag_offset = None
        self._reposition_mouse_confirmed_down = False
        self._last_left_press_time = None
        self._last_left_release_time = None
        self._last_left_press_pos = None
        if QWidget.mouseGrabber() is self:
            self.releaseMouse()
        self.unsetCursor()

    def _move_for_reposition(self, global_x: int, global_y: int) -> None:
        """Move the donut to follow the pointer while keeping the drag grab offset."""
        offset = self._reposition_drag_offset or QPoint(self.width() // 2, self.height() // 2)
        raw_top_left_x = float(global_x - offset.x())
        raw_top_left_y = float(global_y - offset.y())
        tx, ty = self._clamp_window_origin(raw_top_left_x, raw_top_left_y)
        self._pos_x = tx
        self._pos_y = ty
        self._placed_pos = (tx, ty)
        ix, iy = int(round(tx)), int(round(ty))
        if self.x() != ix or self.y() != iy:
            self.move(ix, iy)

    def _finish_reposition(self) -> None:
        """Complete repositioning, restore idle labels, and emit the saved position."""
        placed = self._placed_pos
        self._clear_reposition_state()
        self._status_title = "SMOL"
        self._status_subtitle = "Drop file"
        self.update()
        if placed is not None:
            self.position_changed.emit(
                int(round(placed[0])),
                int(round(placed[1])),
            )

    def _is_double_click_press(self, event) -> bool:
        """Return True if a left press falls within the double-click window of the prior click."""
        if self._last_left_press_time is None or self._last_left_press_pos is None:
            return False
        now = time.monotonic()
        press_interval_s = max(550, QApplication.doubleClickInterval()) / 1000.0
        within_press = (now - self._last_left_press_time) <= press_interval_s
        within_release = False
        if self._last_left_release_time is not None:
            release_interval_s = max(420, QApplication.doubleClickInterval()) / 1000.0
            within_release = (now - self._last_left_release_time) <= release_interval_s
        if not (within_press or within_release):
            return False
        delta = event.globalPos() - self._last_left_press_pos
        return math.hypot(delta.x(), delta.y()) <= 24.0

    def _begin_reposition(self, event) -> None:
        self._repositioning = True
        self._reposition_drag_offset = event.globalPos() - self.frameGeometry().topLeft()
        self._reposition_mouse_confirmed_down = False
        self._last_left_press_time = None
        self._last_left_release_time = None
        self._last_left_press_pos = None
        self._manual_pinned = True
        self._status_title = "Move"
        self._status_subtitle = "Release to place"
        self.setCursor(Qt.ClosedHandCursor)
        if self.isVisible() and QWidget.mouseGrabber() is not self:
            self.grabMouse()
        self.update()
        event.accept()

    def mouseDoubleClickEvent(self, event) -> None:
        if self._repositioning and event.button() == Qt.LeftButton:
            event.accept()
            return
        if (
            event.button() == Qt.LeftButton
            and not self._drag_active
            and self._state in (DonutState.SUMMONED, DonutState.HOVER_READY)
        ):
            self._begin_reposition(event)
            return
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event) -> None:
        if self._repositioning and event.button() == Qt.LeftButton:
            if self._reposition_drag_offset is None:
                self._reposition_drag_offset = event.globalPos() - self.frameGeometry().topLeft()
            event.accept()
            return

        if (
            event.button() == Qt.LeftButton
            and not self._drag_active
            and self._state in (DonutState.SUMMONED, DonutState.HOVER_READY)
        ):
            if self._is_trigger_key_held(event) or self._is_double_click_press(event):
                self._begin_reposition(event)
                return
            self._last_left_press_time = time.monotonic()
            self._last_left_release_time = None
            self._last_left_press_pos = event.globalPos()
            event.accept()
            return

        if (
            self._drag_active
            and event.button() == Qt.LeftButton
            and self._state in (DonutState.SUMMONED, DonutState.HOVER_READY)
            and self._radial_progress > 0.25
        ):
            pos = event.pos()
            seg = self.select_segment_at(pos.x(), pos.y())
            if seg is not None and seg.is_custom:
                event.accept()
                QTimer.singleShot(0, self.open_custom_target_dialog)
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._repositioning and event.button() == Qt.LeftButton:
            self._finish_reposition()
            event.accept()
            return
        if (
            event.button() == Qt.LeftButton
            and not self._drag_active
            and self._last_left_press_time is not None
        ):
            self._last_left_release_time = time.monotonic()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event) -> None:
        if self._state in (DonutState.SUMMONED, DonutState.HOVER_READY):
            if self._radial_progress > 0.0 or self._branch_open or self._hovered_segment_index is not None:
                self.collapse_radial_ring()
            if not self._drag_active:
                if self._state == DonutState.HOVER_READY:
                    self._state = DonutState.SUMMONED
                    self._scale_target = 1.0
                self._status_title = "SMOL"
                self._status_subtitle = "Drop file"
            self.update()
        super().leaveEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        paths = self._extract_local_paths(event.mimeData())
        if paths:
            self._hide_timer.stop()
            self._clear_reposition_state()
            self._drag_active = True
            self._locked_during_hover = True
            self._hover_count = len(paths)
            self._state = DonutState.HOVER_READY
            self._scale_target = 1.08
            self.expand_radial_ring()
            pos = event.pos()
            self.select_segment_at(pos.x(), pos.y())
            self._refresh_hover_labels()
            event.acceptProposedAction()
            self.update()
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if self._extract_local_paths(event.mimeData()):
            self._drag_active = True
            if self._radial_progress < 0.05:
                self.expand_radial_ring()
            pos = event.pos()
            self.select_segment_at(pos.x(), pos.y())
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self._drag_active = False
        self._locked_during_hover = False
        self._center_cancel_hovered = False
        self._center_cancel_weight = 0.0
        self.collapse_radial_ring()
        if self._state == DonutState.HOVER_READY:
            self._state = DonutState.SUMMONED
            self._scale_target = 1.0
            self._status_title = "SMOL"
            self._status_subtitle = "Drop file"
            self.update()
        event.accept()

    def dropEvent(self, event: QDropEvent) -> None:
        self._drag_active = False
        paths = self._extract_local_paths(event.mimeData())
        if not paths:
            event.ignore()
            self.show_outcome(
                DonutState.ERROR,
                "Invalid",
                "Files only",
                auto_hide_ms=1300,
            )
            return

        pos = event.pos()
        is_center = self.is_center_cancel_at(pos.x(), pos.y())
        chosen_seg = None if is_center else self.select_segment_at(pos.x(), pos.y())
        event.acceptProposedAction()

        if is_center or chosen_seg is None:
            self.cancel_and_dismiss()
            return

        if chosen_seg is not None and chosen_seg.is_custom and not self._custom_configured:
            self._pending_custom_paths = paths
            self._manual_pinned = False
            self.collapse_radial_ring()
            self._status_title = "Custom"
            self._status_subtitle = "Enter size"
            self.update()
            QTimer.singleShot(0, self._prompt_custom_target_for_drop)
            return

        drop_override = chosen_seg.to_drop_override() if chosen_seg is not None else None
        self._manual_pinned = False
        label = (
            f"{chosen_seg.label}"
            if chosen_seg is not None
            else (f"{len(paths)} item" if len(paths) == 1 else f"{len(paths)} items")
        )
        self.set_compressing(5, label)
        self.files_dropped_with_override.emit(paths, drop_override)
        self.files_dropped.emit(paths)

    @staticmethod
    def _extract_local_paths(mime_data) -> List[Path]:
        if mime_data is None or not mime_data.hasUrls():
            return []
        paths: List[Path] = []
        for url in mime_data.urls():
            if url.isLocalFile():
                local = url.toLocalFile()
                if local:
                    paths.append(Path(local))
        return paths

    def _query_cursor(self) -> Tuple[int, int]:
        if self._cursor_provider is not None:
            try:
                return self._cursor_provider()
            except Exception:
                pass
        pos = QCursor.pos()
        return int(pos.x()), int(pos.y())

    def _is_dragging_with_mouse(self) -> bool:
        if self._mouse_pressed_provider is not None:
            try:
                return bool(self._mouse_pressed_provider())
            except Exception:
                pass
        return bool(QApplication.mouseButtons() & Qt.LeftButton)

    def _clamp_window_origin(self, tx: float, ty: float) -> Tuple[float, float]:
        half = self._CANVAS_SIZE / 2.0
        screen = (
            QApplication.screenAt(QPoint(int(round(tx + half)), int(round(ty + half))))
            or QApplication.primaryScreen()
        )
        if screen is not None:
            geom = screen.availableGeometry()
            tx = max(float(geom.left()), min(float(geom.right() - self._CANVAS_SIZE), tx))
            ty = max(float(geom.top()), min(float(geom.bottom() - self._CANVAS_SIZE), ty))
        return tx, ty

    def _target_window_origin(self) -> Tuple[float, float]:
        cx, cy = self._query_cursor()
        half = self._CANVAS_SIZE / 2.0
        return self._clamp_window_origin(cx - half, cy - half)

    def _snap_to_cursor(self, initial: bool = False) -> None:
        tx, ty = self._target_window_origin()
        if initial or self._pos_x is None or self._pos_y is None:
            self._pos_x = tx
            self._pos_y = ty
        else:
            # Keep the summoned window steady inside the core hit zone so OS Xdnd / OLE
            # drop target detection triggers immediately on pointer movement.
            if math.hypot(tx - self._pos_x, ty - self._pos_y) <= 28.0:
                return
            self._pos_x += (tx - self._pos_x) * 0.45
            self._pos_y += (ty - self._pos_y) * 0.45
        self.move(int(round(self._pos_x)), int(round(self._pos_y)))

    def _on_tick(self) -> None:
        self._phase = (self._phase + 0.08) % (math.tau)
        self._scale_current += (self._scale_target - self._scale_current) * 0.25

        # Smooth per-petal hover animation weights
        for idx in range(len(self._segment_hover_weights)):
            target_w = 1.0 if idx == self._hovered_segment_index else 0.0
            cur_w = self._segment_hover_weights[idx]
            self._segment_hover_weights[idx] = cur_w + (target_w - cur_w) * 0.30

        for idx in range(len(self._branch_hover_weights)):
            target_w = 1.0 if idx == self._hovered_branch_index else 0.0
            cur_w = self._branch_hover_weights[idx]
            self._branch_hover_weights[idx] = cur_w + (target_w - cur_w) * 0.32

        center_target_w = (
            1.0
            if (self._state == DonutState.HOVER_READY and self._center_cancel_hovered)
            else 0.0
        )
        self._center_cancel_weight += (center_target_w - self._center_cancel_weight) * 0.32

        if self._repositioning:
            if self._is_dragging_with_mouse():
                self._reposition_mouse_confirmed_down = True
                cx, cy = self._query_cursor()
                self._move_for_reposition(cx, cy)
            elif self._reposition_mouse_confirmed_down:
                self._finish_reposition()
        elif (
            self._state == DonutState.SUMMONED
            and not self._locked_during_hover
            and not self._manual_pinned
            and self._placed_pos is None
        ):
            self._snap_to_cursor(initial=False)

        self.update()

    @staticmethod
    def _fit_text_block(
        text: str,
        weight: int,
        max_pt: float,
        min_pt: float,
        box_w: float,
        max_h: float,
        allow_wrap: bool = True,
    ) -> Tuple[QFont, int, QRectF]:
        """Scale font size (and wrap if needed) so text fits strictly within box_w x max_h."""
        font = QFont("Inter")
        font.setWeight(weight)

        # Pass 1: try single-line down to 8.0 pt
        pt = max_pt
        single_floor = max(min_pt, 8.0) if allow_wrap else min_pt
        while pt >= single_floor - 1e-6:
            font.setPointSizeF(pt)
            fm = QFontMetricsF(font)
            bounds = fm.boundingRect(QRectF(0.0, 0.0, 1000.0, max_h), Qt.AlignCenter, text)
            if bounds.width() <= box_w - 2.0 and bounds.height() <= max_h:
                return QFont(font), int(Qt.AlignCenter), bounds
            pt -= 0.5

        # Pass 2: allow concise word wrapping if enabled
        if allow_wrap:
            flags = int(Qt.AlignCenter | Qt.TextWordWrap)
            pt = min(max_pt, 9.5)
            while pt >= min_pt - 1e-6:
                font.setPointSizeF(pt)
                fm = QFontMetricsF(font)
                bounds = fm.boundingRect(QRectF(0.0, 0.0, box_w, max_h * 2.0), flags, text)
                if bounds.width() <= box_w and bounds.height() <= max_h:
                    return QFont(font), flags, bounds
                pt -= 0.5

        # Fallback at min_pt
        font.setPointSizeF(min_pt)
        flags = int(Qt.AlignCenter | Qt.TextWordWrap) if allow_wrap else int(Qt.AlignCenter)
        fm = QFontMetricsF(font)
        bounds = fm.boundingRect(QRectF(0.0, 0.0, box_w, max_h), flags, text)
        return QFont(font), flags, bounds

    def compute_inner_text_layout(
        self,
        title: str,
        subtitle: str = "",
        inner_radius: Optional[float] = None,
        cx: Optional[float] = None,
        cy: Optional[float] = None,
    ) -> InnerTextLayout:
        """Compute inscribed donut text layout so labels like 'Already smol' never clip."""
        if inner_radius is None:
            inner_radius = max(14.0, self._CORE_RADIUS - self._CORE_THICKNESS * 0.45)
        if cx is None:
            cx = self.width() / 2.0
        if cy is None:
            cy = self.height() / 2.0

        r_safe = max(10.0, float(inner_radius) - 2.5)
        # Inscribed rectangle inside circle of radius r_safe: (0.75^2 + 0.65^2 = 0.985 < 1)
        box_w = r_safe * 1.50
        box_h = r_safe * 1.30
        safe_rect = QRectF(cx - box_w / 2.0, cy - box_h / 2.0, box_w, box_h)

        has_sub = bool(subtitle)
        gap = 2.0 if has_sub else 0.0
        title_max_h = box_h * 0.67 if has_sub else box_h

        title_font, title_flags, title_bounds = self._fit_text_block(
            title,
            QFont.Bold,
            max_pt=11.0,
            min_pt=6.0,
            box_w=box_w,
            max_h=title_max_h,
            allow_wrap=True,
        )
        title_h = min(title_max_h, max(12.0, title_bounds.height() + 1.0))

        sub_font: Optional[QFont] = None
        sub_rect: Optional[QRectF] = None
        sub_flags = int(Qt.AlignCenter)
        sub_h = 0.0
        if has_sub:
            sub_max_h = max(10.0, box_h - title_h - gap)
            sub_font, sub_flags, sub_bounds = self._fit_text_block(
                subtitle,
                QFont.Medium,
                max_pt=8.0,
                min_pt=5.5,
                box_w=box_w,
                max_h=sub_max_h,
                allow_wrap=True,
            )
            sub_h = min(sub_max_h, max(10.0, sub_bounds.height() + 1.0))

        total_h = title_h + (gap + sub_h if has_sub else 0.0)
        top_y = cy - total_h / 2.0
        title_rect = QRectF(cx - box_w / 2.0, top_y, box_w, title_h)
        if has_sub:
            sub_rect = QRectF(cx - box_w / 2.0, top_y + title_h + gap, box_w, sub_h)

        return InnerTextLayout(
            safe_rect=safe_rect,
            title_font=title_font,
            title_rect=title_rect,
            title_flags=title_flags,
            sub_font=sub_font,
            sub_rect=sub_rect,
            sub_flags=sub_flags,
        )

    def _paint_radial_petals(self, painter: QPainter, cx: float, cy: float) -> None:
        """Render animated radial target-size segments and the Smallest/Custom sub-branch."""
        if self._radial_progress <= 0.02 or not self._segments:
            return

        p = self._radial_progress
        count = len(self._segments)
        step_deg = 360.0 / float(count)
        gap_deg = 5.0
        arc_span = max(10.0, step_deg - gap_deg)

        inner_base = self._CORE_RADIUS + self._CORE_THICKNESS * 0.55 + 8.0
        outer_base = inner_base + 54.0 * p

        for idx, seg in enumerate(self._segments):
            hover_w = (
                self._segment_hover_weights[idx]
                if idx < len(self._segment_hover_weights)
                else 0.0
            )
            r_in = inner_base + 2.0 * hover_w
            r_out = outer_base + 11.0 * hover_w

            start_cw_deg = idx * step_deg + (gap_deg / 2.0)
            mid_cw_deg = start_cw_deg + (arc_span / 2.0)
            qt_start_ccw = 90.0 - start_cw_deg

            outer_rect = QRectF(cx - r_out, cy - r_out, r_out * 2.0, r_out * 2.0)
            inner_rect = QRectF(cx - r_in, cy - r_in, r_in * 2.0, r_in * 2.0)

            path = QPainterPath()
            start_rad = math.radians(start_cw_deg - 90.0)
            path.moveTo(cx + r_in * math.cos(start_rad), cy + r_in * math.sin(start_rad))
            path.arcTo(outer_rect, qt_start_ccw, -arc_span)
            path.arcTo(inner_rect, qt_start_ccw - arc_span, arc_span)
            path.closeSubpath()

            alpha_bg = int(round((185 + 55 * hover_w) * p))
            if hover_w > 0.15:
                fill_color = QColor(
                    int(34 + 65 * hover_w),
                    int(40 + 62 * hover_w),
                    int(66 + 175 * hover_w),
                    alpha_bg,
                )
                border_color = QColor(129, 140, 248, int(235 * p))
            else:
                fill_color = QColor(22, 24, 34, alpha_bg)
                border_color = QColor(99, 102, 241, int(135 * p))

            if seg.has_branch and hover_w <= 0.15:
                fill_color = QColor(20, 34, 38, alpha_bg)
                border_color = QColor(56, 189, 248, int(155 * p))

            painter.setPen(QPen(border_color, 1.5 + hover_w * 0.9))
            painter.setBrush(fill_color)
            painter.drawPath(path)

            if p > 0.35:
                label_r = (r_in + r_out) / 2.0
                mid_rad = math.radians(mid_cw_deg - 90.0)
                lx = cx + label_r * math.cos(mid_rad)
                ly = cy + label_r * math.sin(mid_rad)
                text_alpha = int(min(255, max(0, (p - 0.35) / 0.65 * 255)))
                painter.setPen(QColor(248, 250, 252, text_alpha))
                if seg.has_branch:
                    painter.setFont(QFont("Inter", 7, QFont.Bold))
                    txt_rect = QRectF(lx - 32.0, ly - 15.0, 64.0, 30.0)
                    painter.drawText(
                        txt_rect,
                        Qt.AlignCenter | Qt.TextWordWrap,
                        "Smallest\n/ Custom",
                    )
                else:
                    painter.setFont(QFont("Inter", 8, QFont.Bold))
                    txt_rect = QRectF(lx - 30.0, ly - 10.0, 60.0, 20.0)
                    painter.drawText(txt_rect, Qt.AlignCenter, seg.label)

        # Render animated sub-ring branch petals fanning out from Smallest / Custom
        b = self._branch_progress * p
        mid_deg = self._branch_parent_mid_deg()
        if b > 0.02 and mid_deg is not None and len(self._branch_segments) == 2:
            sub_span = (self._BRANCH_FAN_SPAN_DEG - self._BRANCH_GAP_DEG) / 2.0
            sub_starts = [
                mid_deg - (self._BRANCH_FAN_SPAN_DEG / 2.0),
                mid_deg + (self._BRANCH_GAP_DEG / 2.0),
            ]
            sub_r_in_base = outer_base + 8.0 * b
            sub_r_out_base = sub_r_in_base + 58.0 * b

            for b_idx, b_seg in enumerate(self._branch_segments):
                hover_w = (
                    self._branch_hover_weights[b_idx]
                    if b_idx < len(self._branch_hover_weights)
                    else 0.0
                )
                r_in = sub_r_in_base + 2.0 * hover_w
                r_out = sub_r_out_base + 10.0 * hover_w
                start_cw = sub_starts[b_idx]
                mid_cw = start_cw + (sub_span / 2.0)
                qt_start_ccw = 90.0 - start_cw

                outer_rect = QRectF(cx - r_out, cy - r_out, r_out * 2.0, r_out * 2.0)
                inner_rect = QRectF(cx - r_in, cy - r_in, r_in * 2.0, r_in * 2.0)

                path = QPainterPath()
                start_rad = math.radians(start_cw - 90.0)
                path.moveTo(cx + r_in * math.cos(start_rad), cy + r_in * math.sin(start_rad))
                path.arcTo(outer_rect, qt_start_ccw, -sub_span)
                path.arcTo(inner_rect, qt_start_ccw - sub_span, sub_span)
                path.closeSubpath()

                alpha_bg = int(round((195 + 50 * hover_w) * b))
                if hover_w > 0.15:
                    fill_color = QColor(
                        int(24 + 54 * hover_w),
                        int(52 + 88 * hover_w),
                        int(86 + 152 * hover_w),
                        alpha_bg,
                    )
                    border_color = QColor(56, 189, 248, int(240 * b))
                elif b_seg.is_custom:
                    fill_color = QColor(32, 26, 52, alpha_bg)
                    border_color = QColor(167, 139, 250, int(175 * b))
                else:
                    fill_color = QColor(20, 38, 44, alpha_bg)
                    border_color = QColor(56, 189, 248, int(175 * b))

                painter.setPen(QPen(border_color, 1.6 + hover_w * 0.9))
                painter.setBrush(fill_color)
                painter.drawPath(path)

                if b > 0.35:
                    label_r = (r_in + r_out) / 2.0
                    mid_rad = math.radians(mid_cw - 90.0)
                    lx = cx + label_r * math.cos(mid_rad)
                    ly = cy + label_r * math.sin(mid_rad)
                    text_alpha = int(min(255, max(0, (b - 0.35) / 0.65 * 255)))
                    painter.setPen(QColor(248, 250, 252, text_alpha))
                    painter.setFont(QFont("Inter", 8, QFont.Bold))
                    if b_seg.is_custom and self._custom_configured:
                        display_txt = f"Custom\n{_format_target_label(self._custom_target_bytes)}"
                    elif b_seg.is_custom:
                        display_txt = "Custom\n(Set…)"
                    else:
                        display_txt = b_seg.label
                    txt_rect = QRectF(lx - 36.0, ly - 15.0, 72.0, 30.0)
                    painter.drawText(txt_rect, Qt.AlignCenter | Qt.TextWordWrap, display_txt)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        w = float(self.width())
        h = float(self.height())
        cx = w / 2.0
        cy = h / 2.0

        # Ensure translucent hit-testing (especially Windows WS_EX_LAYERED) captures
        # approaching drags across the radial ring and gaps without visible artifacts.
        if self._state in (DonutState.SUMMONED, DonutState.HOVER_READY):
            hit_r = self._BRANCH_OUTER_HIT if self._branch_open else self._RADIAL_OUTER_HIT
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 0, 0, 1))
            painter.drawEllipse(QPointF(cx, cy), hit_r, hit_r)

        # Draw outer radial target-size petals first so center ring overlaps cleanly
        self._paint_radial_petals(painter, cx, cy)

        pulse = 0.0
        if self._state in (DonutState.SUMMONED, DonutState.COMPRESSING):
            pulse = math.sin(self._phase * 1.4) * 1.8

        base_radius = self._CORE_RADIUS * self._scale_current + pulse
        ring_thickness = self._CORE_THICKNESS * self._scale_current

        cancel_w = 0.0
        if self._state == DonutState.HOVER_READY:
            cancel_w = max(
                self._center_cancel_weight,
                1.0 if self._center_cancel_hovered else 0.0,
            )
            if cancel_w > 0.05:
                ring_primary = QColor(
                    int(round(129 + (244 - 129) * cancel_w)),
                    int(round(140 + (63 - 140) * cancel_w)),
                    int(round(248 + (94 - 248) * cancel_w)),
                )
                ring_secondary = QColor(
                    int(round(56 + (251 - 56) * cancel_w)),
                    int(round(189 + (113 - 189) * cancel_w)),
                    int(round(248 + (133 - 248) * cancel_w)),
                )
                glow_color = QColor(
                    int(round(99 + (244 - 99) * cancel_w)),
                    int(round(102 + (63 - 102) * cancel_w)),
                    int(round(241 + (94 - 241) * cancel_w)),
                    int(round(110 + (10 * cancel_w))),
                )
                center_bg = QColor(
                    int(round(20 + (40 - 20) * cancel_w)),
                    int(round(24 + (17 - 24) * cancel_w)),
                    int(round(42 + (25 - 42) * cancel_w)),
                    240,
                )
                text_color = QColor("#fff1f2")
            else:
                ring_primary = QColor("#818cf8")
                ring_secondary = QColor("#38bdf8")
                glow_color = QColor(99, 102, 241, 110)
                center_bg = QColor(20, 24, 42, 236)
                text_color = QColor("#ffffff")
        elif self._state == DonutState.COMPRESSING:
            ring_primary = QColor("#6366f1")
            ring_secondary = QColor("#22d3ee")
            glow_color = QColor(56, 189, 248, 90)
            center_bg = QColor(17, 19, 28, 238)
            text_color = QColor("#f8fafc")
        elif self._state == DonutState.SUCCESS:
            ring_primary = QColor("#10b981")
            ring_secondary = QColor("#34d399")
            glow_color = QColor(16, 185, 129, 100)
            center_bg = QColor(15, 29, 25, 238)
            text_color = QColor("#ecfdf5")
        elif self._state == DonutState.WARNING:
            ring_primary = QColor("#f59e0b")
            ring_secondary = QColor("#fbbf24")
            glow_color = QColor(245, 158, 11, 95)
            center_bg = QColor(33, 25, 14, 238)
            text_color = QColor("#fffbeb")
        elif self._state == DonutState.ERROR:
            ring_primary = QColor("#ef4444")
            ring_secondary = QColor("#fb7185")
            glow_color = QColor(239, 68, 68, 95)
            center_bg = QColor(34, 16, 20, 238)
            text_color = QColor("#fef2f2")
        else:
            ring_primary = QColor("#6366f1")
            ring_secondary = QColor("#38bdf8")
            glow_color = QColor(99, 102, 241, 70)
            center_bg = QColor(19, 20, 28, 226)
            text_color = QColor("#f8fafc")

        halo_radius = base_radius + ring_thickness * 0.65
        painter.setPen(Qt.NoPen)
        painter.setBrush(glow_color)
        painter.drawEllipse(QPointF(cx, cy), halo_radius, halo_radius)

        inner_radius = max(14.0, base_radius - ring_thickness * 0.45)
        painter.setBrush(center_bg)
        painter.drawEllipse(QPointF(cx, cy), inner_radius, inner_radius)

        if self._state == DonutState.HOVER_READY:
            inner_cue_r = max(10.0, inner_radius - 3.5)
            if cancel_w > 0.05:
                cue_pen = QPen(
                    QColor(251, 113, 133, int(round(160 * cancel_w))),
                    1.5,
                    Qt.DashLine,
                    Qt.RoundCap,
                )
            else:
                cue_pen = QPen(QColor(248, 250, 252, 34), 1.0, Qt.DotLine, Qt.RoundCap)
            painter.setPen(cue_pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(QPointF(cx, cy), inner_cue_r, inner_cue_r)

        ring_rect = QRectF(
            cx - base_radius,
            cy - base_radius,
            base_radius * 2.0,
            base_radius * 2.0,
        )

        track_pen = QPen(QColor(255, 255, 255, 32), ring_thickness, Qt.SolidLine, Qt.RoundCap)
        painter.setPen(track_pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(ring_rect)

        if self._state == DonutState.COMPRESSING:
            angle_deg = -(self._phase * 180.0 / math.pi)
            grad = QConicalGradient(QPointF(cx, cy), angle_deg)
            grad.setColorAt(0.0, ring_primary)
            grad.setColorAt(0.65, ring_secondary)
            grad.setColorAt(1.0, ring_primary)
            arc_pen = QPen(grad, ring_thickness, Qt.SolidLine, Qt.RoundCap)
            painter.setPen(arc_pen)
            span = max(25, int(round((self._progress / 100.0) * 360.0)))
            painter.drawArc(ring_rect, 90 * 16, -span * 16)
        else:
            angle_deg = -(self._phase * 180.0 / math.pi)
            grad = QConicalGradient(QPointF(cx, cy), angle_deg)
            grad.setColorAt(0.0, ring_primary)
            grad.setColorAt(0.5, ring_secondary)
            grad.setColorAt(1.0, ring_primary)
            ring_pen = QPen(grad, ring_thickness, Qt.SolidLine, Qt.RoundCap)
            painter.setPen(ring_pen)
            painter.drawEllipse(ring_rect)

            if self._state == DonutState.HOVER_READY and self._radial_progress < 0.25:
                dash_pen = QPen(QColor(255, 255, 255, 165), 2.0, Qt.DashLine, Qt.RoundCap)
                painter.setPen(dash_pen)
                dash_rect = ring_rect.adjusted(-10, -10, 10, 10)
                painter.drawEllipse(dash_rect)

        painter.setPen(text_color)
        if self._state == DonutState.SUCCESS and not self._status_title:
            path = QPainterPath()
            path.moveTo(cx - 12, cy + 1)
            path.lineTo(cx - 3, cy + 10)
            path.lineTo(cx + 13, cy - 8)
            painter.setPen(QPen(text_color, 3.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawPath(path)
        else:
            layout = self.compute_inner_text_layout(
                self._status_title,
                self._status_subtitle,
                inner_radius=inner_radius,
                cx=cx,
                cy=cy,
            )
            painter.setFont(layout.title_font)
            painter.drawText(layout.title_rect, layout.title_flags, self._status_title)

            if self._status_subtitle and layout.sub_font is not None and layout.sub_rect is not None:
                painter.setFont(layout.sub_font)
                painter.setPen(QColor(text_color.red(), text_color.green(), text_color.blue(), 195))
                painter.drawText(layout.sub_rect, layout.sub_flags, self._status_subtitle)
