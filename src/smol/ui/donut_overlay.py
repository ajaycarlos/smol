"""Floating cursor-following donut overlay widget with animated radial size ring.

Renders a frameless, translucent, always-on-top custom QPainter ring target
that smoothly tracks the pointer, masks out transparent space so surrounding
desktop items remain clickable, adapts its radial wing layout intelligently near
screen edges/walls, and animates smoothly on appear, expand, hover, and dismiss.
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
    QRect,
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
    QPolygonF,
    QPen,
    QRegion,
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
    force_prompt: bool = False

    def to_drop_override(self) -> DropTargetOverride:
        return DropTargetOverride(
            mode=self.mode,
            target_bytes=self.target_bytes,
            label=self.label,
            size_suffix=self.size_suffix,
        )


@dataclass(frozen=True)
class _PetalGeometry:
    """Computed angular & radial bounds for a single primary or branch petal."""

    index: int
    segment: RadialSegment
    start_cw_deg: float
    span_deg: float
    r_in: float
    r_out: float

    @property
    def mid_cw_deg(self) -> float:
        return (self.start_cw_deg + (self.span_deg / 2.0)) % 360.0

    def contains(self, angle_cw_deg: float, dist: float, pad_deg: float = 0.0) -> bool:
        if dist < self.r_in or dist > self.r_out:
            return False
        delta = ((angle_cw_deg - self.mid_cw_deg + 180.0) % 360.0) - 180.0
        return abs(delta) <= (self.span_deg / 2.0) + pad_deg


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
        has_pending_files: bool = False,
        file_count: int = 0,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Custom Target Size")
        self.setWindowFlags(Qt.Dialog | Qt.WindowStaysOnTopHint)
        self.setMinimumWidth(300)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        if has_pending_files and file_count > 0:
            item_txt = "1 file" if file_count == 1 else f"{file_count} files"
            title = QLabel(f"Enter custom target size ({item_txt})")
        else:
            title = QLabel("Custom max target size")
        title.setStyleSheet("font-weight: 600; font-size: 13px;")
        root.addWidget(title)

        hint = QLabel("You can release the trigger key. Saved for future Custom drops too.")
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
        self.apply_btn = QPushButton("Compress" if has_pending_files else "Apply")
        self.apply_btn.setObjectName("PrimaryButton")
        self.apply_btn.setDefault(True)
        self.apply_btn.setAutoDefault(True)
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
    custom_prompt_started = pyqtSignal()
    position_changed = pyqtSignal(int, int)
    cancel_requested = pyqtSignal()
    visibility_changed = pyqtSignal(bool)

    _CANVAS_SIZE = 440
    _FRAME_MS = 16  # ~60fps animation & tracking tick
    _CORE_RADIUS = 42.0
    _CORE_THICKNESS = 13.0
    _CORE_MASK_RADIUS = 56.0
    _CORE_EDGE_MARGIN = 60.0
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
        self._awaiting_custom_input = False
        self._progress: float = 0.0
        self._hover_count: int = 0
        self._status_title: str = "SMOL"
        self._status_subtitle: str = "Drop file"

        # Smooth 60fps animation & position state
        self._phase: float = 0.0
        self._last_tick_time: float = time.monotonic()
        self._scale_current: float = 0.72
        self._scale_target: float = 1.0
        self._appear_progress: float = 1.0
        self._dismissing: bool = False
        self._pos_x: Optional[float] = None
        self._pos_y: Optional[float] = None
        self._core_offset_x: float = 0.0
        self._core_offset_y: float = 0.0
        self._placed_pos: Optional[Tuple[float, float]] = None
        self._placed_core_offset: Tuple[float, float] = (0.0, 0.0)
        self._repositioning: bool = False
        self._reposition_center_offset: Optional[QPoint] = None
        self._reposition_mouse_confirmed_down: bool = False
        self._last_left_press_time: Optional[float] = None
        self._last_left_release_time: Optional[float] = None
        self._last_left_press_pos: Optional[QPoint] = None
        self._last_left_release_pos: Optional[QPoint] = None
        self._locked_during_hover = False
        self._last_mask_signature: Optional[Tuple[object, ...]] = None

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
        self._radial_anim.setDuration(210)
        self._radial_anim.setEasingCurve(QEasingCurve.OutCubic)

        self._branch_anim = QPropertyAnimation(self, b"branchProgress", self)
        self._branch_anim.setDuration(190)
        self._branch_anim.setEasingCurve(QEasingCurve.OutCubic)

        self._appear_anim = QPropertyAnimation(self, b"appearProgress", self)
        self._appear_anim.setDuration(165)

        self._dismiss_anim = QPropertyAnimation(self, b"dismissProgress", self)
        self._dismiss_anim.setDuration(140)
        self._dismiss_anim.finished.connect(self._on_dismiss_anim_finished)

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(self._FRAME_MS)
        self._anim_timer.timeout.connect(self._on_tick)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.dismiss_animated)

    @pyqtProperty(float)
    def radialProgress(self) -> float:
        return self._radial_progress

    @radialProgress.setter
    def radialProgress(self, value: float) -> None:
        self._radial_progress = max(0.0, float(value))
        self._update_hit_mask()
        self.update()

    @pyqtProperty(float)
    def branchProgress(self) -> float:
        return self._branch_progress

    @branchProgress.setter
    def branchProgress(self, value: float) -> None:
        self._branch_progress = max(0.0, float(value))
        self._update_hit_mask()
        self.update()

    @pyqtProperty(float)
    def appearProgress(self) -> float:
        return self._appear_progress

    @appearProgress.setter
    def appearProgress(self, value: float) -> None:
        self._appear_progress = max(0.0, float(value))
        self._scale_current = 0.72 + (0.28 * self._appear_progress)
        self.setWindowOpacity(max(0.0, min(1.0, self._appear_progress * 1.25)))
        self.update()

    @pyqtProperty(float)
    def dismissProgress(self) -> float:
        return self._appear_progress

    @dismissProgress.setter
    def dismissProgress(self, value: float) -> None:
        v = max(0.0, min(1.0, float(value)))
        self._appear_progress = v
        self._scale_current = 0.78 + (0.22 * v)
        self.setWindowOpacity(v)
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
    def is_awaiting_custom_input(self) -> bool:
        return self._awaiting_custom_input

    @property
    def placed_position(self) -> Optional[Tuple[int, int]]:
        if self._placed_pos is None:
            return None
        return (int(round(self._placed_pos[0])), int(round(self._placed_pos[1])))

    @property
    def placed_core_offset(self) -> Optional[Tuple[int, int]]:
        if self._placed_pos is None:
            return None
        return (
            int(round(self._placed_core_offset[0])),
            int(round(self._placed_core_offset[1])),
        )

    def _core_center(self) -> Tuple[float, float]:
        return (
            (self.width() / 2.0) + self._core_offset_x,
            (self.height() / 2.0) + self._core_offset_y,
        )

    def set_trigger_key(self, trigger_key: str) -> None:
        self._trigger_key = str(trigger_key or "ctrl").strip().lower()

    def set_placed_position(
        self,
        x: Optional[int],
        y: Optional[int],
        core_offset: Optional[Tuple[int, int]] = None,
    ) -> None:
        """Set or clear a user-placed screen origin (and optional edge core offset)."""
        if x is None or y is None:
            self._placed_pos = None
            self._placed_core_offset = (0.0, 0.0)
            self._core_offset_x = 0.0
            self._core_offset_y = 0.0
            return
        half = self._CANVAS_SIZE / 2.0
        ox = float(core_offset[0]) if core_offset is not None else 0.0
        oy = float(core_offset[1]) if core_offset is not None else 0.0
        gx = float(x) + half + ox
        gy = float(y) + half + oy
        wx, wy, nox, oyy = self._layout_for_screen_center(gx, gy)
        self._placed_pos = (wx, wy)
        self._placed_core_offset = (nox, oyy)
        self._core_offset_x = nox
        self._core_offset_y = oyy
        if self.isVisible():
            self._pos_x = wx
            self._pos_y = wy
            self.move(int(round(wx)), int(round(wy)))
            self._update_hit_mask()
            self.update()

    def reset_placed_position(self) -> None:
        """Clear any user-placed position so the donut follows the cursor again."""
        self._placed_pos = None
        self._placed_core_offset = (0.0, 0.0)
        self._core_offset_x = 0.0
        self._core_offset_y = 0.0
        if self.isVisible() and not self._repositioning:
            self._snap_to_cursor(initial=True)
            self._update_hit_mask()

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
        self._update_hit_mask()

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
            force_prompt=not self._custom_configured,
        )
        segments = [smallest_seg, custom_seg]
        if self._custom_configured:
            segments.append(
                RadialSegment(
                    "custom_edit",
                    "New Size…",
                    CompressionMode.TARGET_SIZE,
                    self._custom_target_bytes,
                    suffix,
                    is_custom=True,
                    force_prompt=True,
                )
            )
        return segments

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
        self._radial_anim.setDuration(200 if expand else 145)
        curve = QEasingCurve(QEasingCurve.OutBack if expand else QEasingCurve.InOutCubic)
        if expand:
            curve.setOvershoot(1.12)
        self._radial_anim.setEasingCurve(curve)
        self._radial_anim.setStartValue(self._radial_progress)
        self._radial_anim.setEndValue(1.0 if expand else 0.0)
        self._radial_anim.start()

    def _set_branch_open(self, open_branch: bool) -> None:
        if self._branch_open == open_branch:
            return
        self._branch_open = open_branch
        self._branch_anim.stop()
        self._branch_anim.setDuration(190 if open_branch else 135)
        curve = QEasingCurve(QEasingCurve.OutBack if open_branch else QEasingCurve.InOutCubic)
        if open_branch:
            curve.setOvershoot(1.12)
        self._branch_anim.setEasingCurve(curve)
        self._branch_anim.setStartValue(self._branch_progress)
        self._branch_anim.setEndValue(1.0 if open_branch else 0.0)
        self._branch_anim.start()
        self._update_hit_mask()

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
        self._update_hit_mask()

    def _start_appear_animation(self) -> None:
        self._dismissing = False
        self._dismiss_anim.stop()
        self._appear_anim.stop()
        curve = QEasingCurve(QEasingCurve.OutBack)
        curve.setOvershoot(1.15)
        self._appear_anim.setEasingCurve(curve)
        self._appear_anim.setStartValue(0.0)
        self._appear_anim.setEndValue(1.0)
        self.setWindowOpacity(0.0)
        self._appear_anim.start()

    def dismiss_animated(self) -> None:
        """Smoothly fade, shrink, and collapse the donut before hiding."""
        if not self.isVisible() or self._state == DonutState.IDLE:
            self.hide_overlay()
            return
        if self._state == DonutState.COMPRESSING or self._awaiting_custom_input:
            return
        if self._dismissing:
            return
        self._hide_timer.stop()
        self._dismissing = True
        self._appear_anim.stop()
        self.collapse_radial_ring()
        self._dismiss_anim.stop()
        self._dismiss_anim.setEasingCurve(QEasingCurve.InCubic)
        self._dismiss_anim.setStartValue(max(0.05, min(1.0, self.windowOpacity())))
        self._dismiss_anim.setEndValue(0.0)
        self._dismiss_anim.start()

    def _on_dismiss_anim_finished(self) -> None:
        if self._dismissing:
            self._dismissing = False
            self.hide_overlay()

    def summon(self, manual_pinned: bool = False) -> None:
        """Show the donut near the cursor and begin smooth 60fps tracking."""
        if self._state == DonutState.COMPRESSING:
            self.raise_()
            return
        was_visible = self.isVisible() and not self._dismissing
        self._dismissing = False
        self._dismiss_anim.stop()
        self._hide_timer.stop()
        self._manual_pinned = manual_pinned
        self._drag_active = False
        self._awaiting_custom_input = False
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
            self._scale_current = 0.72
            if self._placed_pos is not None:
                half = self._CANVAS_SIZE / 2.0
                gx = self._placed_pos[0] + half + self._placed_core_offset[0]
                gy = self._placed_pos[1] + half + self._placed_core_offset[1]
                wx, wy, nox, oyy = self._layout_for_screen_center(gx, gy)
                self._pos_x = wx
                self._pos_y = wy
                self._core_offset_x = nox
                self._core_offset_y = oyy
                self.move(int(round(wx)), int(round(wy)))
            else:
                self._core_offset_x = 0.0
                self._core_offset_y = 0.0
                self._snap_to_cursor(initial=True)
            self._update_hit_mask(force=True)
            self.show()
            self.raise_()
            self._start_appear_animation()
        else:
            self.setWindowOpacity(1.0)
            self._update_hit_mask(force=True)
        self._last_tick_time = time.monotonic()
        if not self._anim_timer.isActive():
            self._anim_timer.start()
        self.update()
        if not was_visible:
            self.visibility_changed.emit(True)

    def set_compressing(self, progress: int = 0, label: Optional[str] = None) -> None:
        """Transition donut into compressing progress ring state."""
        was_visible = self.isVisible()
        self._dismissing = False
        self._dismiss_anim.stop()
        self._appear_anim.stop()
        self.setWindowOpacity(1.0)
        self._hide_timer.stop()
        self._drag_active = False
        self._awaiting_custom_input = False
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
                half = self._CANVAS_SIZE / 2.0
                gx = self._placed_pos[0] + half + self._placed_core_offset[0]
                gy = self._placed_pos[1] + half + self._placed_core_offset[1]
                wx, wy, nox, oyy = self._layout_for_screen_center(gx, gy)
                self._pos_x = wx
                self._pos_y = wy
                self._core_offset_x = nox
                self._core_offset_y = oyy
                self.move(int(round(wx)), int(round(wy)))
            else:
                self._core_offset_x = 0.0
                self._core_offset_y = 0.0
                self._snap_to_cursor(initial=True)
            self._update_hit_mask(force=True)
            self.show()
            self.raise_()
        else:
            self._update_hit_mask()
        self._last_tick_time = time.monotonic()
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
        """Display final success, warning, or error state and auto-hide smoothly."""
        was_visible = self.isVisible()
        self._dismissing = False
        self._dismiss_anim.stop()
        self._appear_anim.stop()
        self.setWindowOpacity(1.0)
        self._state = state
        self._drag_active = False
        self._awaiting_custom_input = False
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
                half = self._CANVAS_SIZE / 2.0
                gx = self._placed_pos[0] + half + self._placed_core_offset[0]
                gy = self._placed_pos[1] + half + self._placed_core_offset[1]
                wx, wy, nox, oyy = self._layout_for_screen_center(gx, gy)
                self._pos_x = wx
                self._pos_y = wy
                self._core_offset_x = nox
                self._core_offset_y = oyy
                self.move(int(round(wx)), int(round(wy)))
            else:
                self._core_offset_x = 0.0
                self._core_offset_y = 0.0
                self._snap_to_cursor(initial=True)
            self._update_hit_mask(force=True)
            self.show()
            self.raise_()
        else:
            self._update_hit_mask(force=True)
        self._last_tick_time = time.monotonic()
        if not self._anim_timer.isActive():
            self._anim_timer.start()
        self.update()
        if not was_visible:
            self.visibility_changed.emit(True)
        if auto_hide_ms > 0:
            self._hide_timer.start(auto_hide_ms)

    def hide_overlay(self) -> None:
        """Hide donut immediately and stop all animation timers so idle CPU stays at zero."""
        was_visible = self.isVisible() or self._state != DonutState.IDLE
        self._dismissing = False
        self._hide_timer.stop()
        self._appear_anim.stop()
        self._dismiss_anim.stop()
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
        self._awaiting_custom_input = False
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
        self._core_offset_x = 0.0
        self._core_offset_y = 0.0
        self._last_mask_signature = None
        self.clearMask()
        self.setWindowOpacity(1.0)
        self.hide()
        if was_visible:
            self.visibility_changed.emit(False)

    def cancel_and_dismiss(self) -> None:
        """Cancel the current drag/drop interaction, reset state, and hide immediately."""
        self.hide_overlay()
        self.cancel_requested.emit()

    def is_center_cancel_at(self, x: float, y: float) -> bool:
        """Return True when local coordinates (x, y) lie inside the center cancel hole/core."""
        cx, cy = self._core_center()
        dist = math.hypot(float(x) - cx, float(y) - cy)
        return dist < self._RADIAL_INNER_HIT

    def _is_in_core_hit(self, pos: QPoint) -> bool:
        cx, cy = self._core_center()
        return math.hypot(float(pos.x()) - cx, float(pos.y()) - cy) <= (self._CORE_MASK_RADIUS + 4.0)

    def _screen_available_geometry(self) -> Optional[QRect]:
        cx, cy = self._core_center()
        wx = self._pos_x if self._pos_x is not None else float(self.x())
        wy = self._pos_y if self._pos_y is not None else float(self.y())
        gx = int(round(wx + cx))
        gy = int(round(wy + cy))
        screen = QApplication.screenAt(QPoint(gx, gy)) or QApplication.primaryScreen()
        return screen.availableGeometry() if screen is not None else None

    def _available_directional_rooms(self) -> Tuple[float, float, float, float]:
        """Return (left, right, top, bottom) safe pixel reach from core center."""
        cx, cy = self._core_center()
        wx = self._pos_x if self._pos_x is not None else float(self.x())
        wy = self._pos_y if self._pos_y is not None else float(self.y())

        room_l = cx - 4.0
        room_r = (self.width() - cx) - 4.0
        room_t = cy - 4.0
        room_b = (self.height() - cy) - 4.0

        geom = self._screen_available_geometry()
        if geom is not None:
            g_left = float(geom.left())
            g_top = float(geom.top())
            g_right = float(geom.left() + geom.width())
            g_bottom = float(geom.top() + geom.height())
            gx = wx + cx
            gy = wy + cy
            room_l = min(room_l, (gx - g_left) - 4.0)
            room_r = min(room_r, (g_right - gx) - 4.0)
            room_t = min(room_t, (gy - g_top) - 4.0)
            room_b = min(room_b, (g_bottom - gy) - 4.0)

        return max(0.0, room_l), max(0.0, room_r), max(0.0, room_t), max(0.0, room_b)

    @staticmethod
    def _max_ray_distance(
        angle_cw_deg: float,
        room_l: float,
        room_r: float,
        room_t: float,
        room_b: float,
    ) -> float:
        rad = math.radians(angle_cw_deg)
        dx = math.sin(rad)
        dy = -math.cos(rad)
        limit = 10000.0
        if dx < -1e-6:
            limit = min(limit, room_l / (-dx))
        elif dx > 1e-6:
            limit = min(limit, room_r / dx)
        if dy < -1e-6:
            limit = min(limit, room_t / (-dy))
        elif dy > 1e-6:
            limit = min(limit, room_b / dy)
        return limit

    def _largest_open_arc(
        self,
        required_r: float,
        room_l: float,
        room_r: float,
        room_t: float,
        room_b: float,
    ) -> Tuple[float, float, float]:
        """Find longest contiguous angular interval [start_deg, end_deg] with reach >= required_r."""
        flags = [
            self._max_ray_distance(float(deg), room_l, room_r, room_t, room_b) >= required_r
            for deg in range(360)
        ]
        if all(flags):
            return 0.0, 360.0, 360.0
        if not any(flags):
            return 0.0, 360.0, 360.0

        doubled = flags + flags
        best_start = 0
        best_len = 0
        cur_start = -1
        for i, ok in enumerate(doubled):
            if ok:
                if cur_start < 0:
                    cur_start = i
                cur_len = min(360, i - cur_start + 1)
                if cur_len > best_len and cur_start < 360:
                    best_len = cur_len
                    best_start = cur_start
            else:
                cur_start = -1

        start_deg = float(best_start)
        span = float(max(30, min(360, best_len)))
        return start_deg, start_deg + span, span

    def _compute_petal_geometries(self) -> Tuple[List[_PetalGeometry], List[_PetalGeometry], bool]:
        """Compute primary & branch petal geometries, adapting like a sponge near walls."""
        if not self._segments:
            return [], [], False

        room_l, room_r, room_t, room_b = self._available_directional_rooms()
        min_room = min(room_l, room_r, room_t, room_b)
        is_free = min_room >= 126.0

        inner_base = self._CORE_RADIUS + self._CORE_THICKNESS * 0.55 + 8.0  # ~57.15
        p = min(1.08, self._radial_progress) if self._radial_progress > 0.0 else 1.0

        primaries: List[_PetalGeometry] = []
        open_start = 0.0
        open_span = 360.0

        if is_free:
            count = len(self._segments)
            step_deg = 360.0 / float(count)
            gap_deg = 5.0
            arc_span = max(10.0, step_deg - gap_deg)
            r_out = inner_base + 54.0 * p
            for idx, seg in enumerate(self._segments):
                start_cw = idx * step_deg + (gap_deg / 2.0)
                primaries.append(
                    _PetalGeometry(
                        index=idx,
                        segment=seg,
                        start_cw_deg=start_cw,
                        span_deg=arc_span,
                        r_in=inner_base,
                        r_out=r_out,
                    )
                )
        else:
            # Find open angular space outside wall(s)
            open_start, _, open_span = self._largest_open_arc(118.0, room_l, room_r, room_t, room_b)
            if open_span < 95.0:
                open_start, _, open_span = self._largest_open_arc(102.0, room_l, room_r, room_t, room_b)

            if open_span >= 175.0:
                # Single-wall sponge compression: fold all 6 petals cleanly into the open arc
                count = len(self._segments)
                step_deg = open_span / float(count)
                gap_deg = min(4.5, max(2.2, step_deg * 0.12))
                arc_span = max(12.0, step_deg - gap_deg)

                # Compute safe outer reach inside the open arc
                min_arc_r = min(
                    self._max_ray_distance(open_start + (i + 0.5) * step_deg, room_l, room_r, room_t, room_b)
                    for i in range(count)
                )
                target_out = min(124.0, max(106.0, min_arc_r - 8.0))
                r_out = inner_base + (target_out - inner_base) * p
                for idx, seg in enumerate(self._segments):
                    start_cw = (open_start + idx * step_deg + (gap_deg / 2.0)) % 360.0
                    primaries.append(
                        _PetalGeometry(
                            index=idx,
                            segment=seg,
                            start_cw_deg=start_cw,
                            span_deg=arc_span,
                            r_in=inner_base,
                            r_out=r_out,
                        )
                    )
            else:
                # Corner / two-wall sponge compression: 2 concentric tiers (3 inner + 3 outer)
                tier_count = 3
                step_deg = open_span / float(tier_count)
                gap_deg = min(4.5, max(2.0, step_deg * 0.10))
                arc_span = max(16.0, step_deg - gap_deg)
                min_arc_r = min(
                    self._max_ray_distance(open_start + (i + 0.5) * step_deg, room_l, room_r, room_t, room_b)
                    for i in range(tier_count)
                )
                tier1_in = inner_base - 1.0
                tier1_out_full = min(104.0, max(92.0, (min_arc_r - 10.0) * 0.60))
                tier2_in_full = tier1_out_full + 5.0
                tier2_out_full = min(160.0, max(tier2_in_full + 36.0, min_arc_r - 12.0))

                tier1_out = tier1_in + (tier1_out_full - tier1_in) * p
                tier2_in = tier1_out + 5.0 * p
                tier2_out = tier2_in + (tier2_out_full - tier2_in) * p

                for idx, seg in enumerate(self._segments):
                    col = idx % tier_count
                    row = idx // tier_count
                    start_cw = (open_start + col * step_deg + (gap_deg / 2.0)) % 360.0
                    r_in_use = tier1_in if row == 0 else tier2_in
                    r_out_use = tier1_out if row == 0 else tier2_out
                    primaries.append(
                        _PetalGeometry(
                            index=idx,
                            segment=seg,
                            start_cw_deg=start_cw,
                            span_deg=arc_span,
                            r_in=r_in_use,
                            r_out=r_out_use,
                        )
                    )

        # Compute sub-branch petals for Smallest / Custom
        branches: List[_PetalGeometry] = []
        parent_geom = next((g for g in primaries if g.segment.has_branch), None)
        if parent_geom is not None and self._branch_segments:
            b = (min(1.08, self._branch_progress) * p) if self._branch_progress > 0.0 else 1.0
            sub_r_in = parent_geom.r_out + 7.0 * b
            sub_r_out_target = sub_r_in + 56.0 * b

            # Center branch around parent petal, nudging away from nearby walls if needed
            desired_mid = parent_geom.mid_cw_deg
            half_fan = self._BRANCH_FAN_SPAN_DEG / 2.0
            if not is_free:
                # Clamp branch mid angle inside the open arc
                arc_end = open_start + open_span
                # Unwrap desired_mid relative to open_start
                rel_mid = (desired_mid - open_start) % 360.0
                min_rel = min(open_span * 0.45, half_fan + 2.0)
                max_rel = max(open_span * 0.55, open_span - half_fan - 2.0)
                clamped_rel = max(min_rel, min(max_rel, rel_mid))
                desired_mid = (open_start + clamped_rel) % 360.0
                avail_branch_r = self._max_ray_distance(desired_mid, room_l, room_r, room_t, room_b) - 8.0
                if avail_branch_r > sub_r_in + 26.0:
                    sub_r_out_target = min(sub_r_out_target, avail_branch_r)
                _ = arc_end
            else:
                # Even if primary petals fit freely, check if branch reaches a nearby wall
                min_branch_room = min(
                    self._max_ray_distance((desired_mid + off) % 360.0, room_l, room_r, room_t, room_b)
                    for off in (-half_fan * 0.75, 0.0, half_fan * 0.75)
                )
                if min_branch_room < sub_r_in + 62.0:
                    b_start, _, b_span = self._largest_open_arc(
                        sub_r_in + 54.0, room_l, room_r, room_t, room_b
                    )
                    if b_span >= self._BRANCH_FAN_SPAN_DEG:
                        rel_mid = (desired_mid - b_start) % 360.0
                        if rel_mid < half_fan or rel_mid > (b_span - half_fan):
                            if rel_mid > b_span:
                                dist_start = 360.0 - rel_mid
                                dist_end = rel_mid - b_span
                                desired_mid = (
                                    (b_start + half_fan + 2.0)
                                    if dist_start < dist_end
                                    else (b_start + b_span - half_fan - 2.0)
                                ) % 360.0
                            else:
                                desired_mid = (
                                    b_start + max(half_fan + 2.0, min(b_span - half_fan - 2.0, rel_mid))
                                ) % 360.0

            sub_span = (self._BRANCH_FAN_SPAN_DEG - self._BRANCH_GAP_DEG) / 2.0
            # Primary two branch petals: [0]=Smallest (-), [1]=Custom (+)
            b0_start = (desired_mid - half_fan) % 360.0
            b1_start = (desired_mid + (self._BRANCH_GAP_DEG / 2.0)) % 360.0
            branches.append(
                _PetalGeometry(
                    index=0,
                    segment=self._branch_segments[0],
                    start_cw_deg=b0_start,
                    span_deg=sub_span,
                    r_in=sub_r_in,
                    r_out=sub_r_out_target,
                )
            )
            if len(self._branch_segments) >= 2:
                branches.append(
                    _PetalGeometry(
                        index=1,
                        segment=self._branch_segments[1],
                        start_cw_deg=b1_start,
                        span_deg=sub_span,
                        r_in=sub_r_in,
                        r_out=sub_r_out_target,
                    )
                )
            # Optional 3rd outer pill ("New Size…") just outside Custom when already configured
            if len(self._branch_segments) >= 3:
                edit_in = sub_r_out_target + 4.0 * b
                edit_out = edit_in + 36.0 * b
                avail_edit_r = self._max_ray_distance(
                    (b1_start + sub_span / 2.0) % 360.0, room_l, room_r, room_t, room_b
                ) - 6.0
                if avail_edit_r >= edit_in + 22.0:
                    edit_out = min(edit_out, avail_edit_r)
                    branches.append(
                        _PetalGeometry(
                            index=2,
                            segment=self._branch_segments[2],
                            start_cw_deg=b1_start,
                            span_deg=sub_span,
                            r_in=edit_in,
                            r_out=edit_out,
                        )
                    )

        return primaries, branches, is_free

    @staticmethod
    def _sector_polygon(
        cx: float,
        cy: float,
        r_in: float,
        r_out: float,
        start_cw_deg: float,
        span_deg: float,
        pad_deg: float = 3.0,
    ) -> QPolygonF:
        steps = max(6, int(math.ceil((span_deg + 2.0 * pad_deg) / 10.0)))
        a0 = start_cw_deg - pad_deg
        a1 = start_cw_deg + span_deg + pad_deg
        pts: List[QPointF] = []
        for i in range(steps + 1):
            ang = math.radians(a0 + (a1 - a0) * (i / float(steps)) - 90.0)
            pts.append(QPointF(cx + r_out * math.cos(ang), cy + r_out * math.sin(ang)))
        for i in range(steps, -1, -1):
            ang = math.radians(a0 + (a1 - a0) * (i / float(steps)) - 90.0)
            pts.append(QPointF(cx + r_in * math.cos(ang), cy + r_in * math.sin(ang)))
        return QPolygonF(pts)

    def _update_hit_mask(self, force: bool = False) -> None:
        """Keep transparent areas outside the active donut/wings strictly click-through."""
        if self._state == DonutState.IDLE:
            if self._last_mask_signature is not None or force:
                self._last_mask_signature = None
                self.clearMask()
            return

        cx, cy = self._core_center()
        expanded = (
            self._state in (DonutState.SUMMONED, DonutState.HOVER_READY)
            and (self._drag_active or self._radial_progress > 0.03 or self._branch_open)
        )
        sig = (
            int(round(cx)),
            int(round(cy)),
            expanded,
            round(self._radial_progress, 1),
            self._branch_open,
            round(self._branch_progress, 1),
            self._custom_configured,
        )
        if not force and sig == self._last_mask_signature:
            return
        self._last_mask_signature = sig

        core_r = int(math.ceil(self._CORE_MASK_RADIUS))
        region = QRegion(
            int(round(cx - core_r)),
            int(round(cy - core_r)),
            core_r * 2,
            core_r * 2,
            QRegion.Ellipse,
        )
        if expanded:
            primaries, branches, _ = self._compute_petal_geometries()
            for geom in primaries:
                poly = self._sector_polygon(
                    cx,
                    cy,
                    max(44.0, geom.r_in - 8.0),
                    geom.r_out + 12.0,
                    geom.start_cw_deg,
                    geom.span_deg,
                    pad_deg=4.0,
                )
                region = region.united(QRegion(poly.toPolygon()))
            if self._branch_open or self._branch_progress > 0.05:
                for b_geom in branches:
                    poly = self._sector_polygon(
                        cx,
                        cy,
                        max(44.0, b_geom.r_in - 10.0),
                        b_geom.r_out + 12.0,
                        b_geom.start_cw_deg,
                        b_geom.span_deg,
                        pad_deg=4.0,
                    )
                    region = region.united(QRegion(poly.toPolygon()))

        self.setMask(region)

    def _branch_parent_index(self) -> Optional[int]:
        for idx, seg in enumerate(self._segments):
            if seg.has_branch:
                return idx
        return None

    def segment_at_point(self, x: float, y: float) -> Optional[int]:
        """Return index of primary radial segment at local coordinates (x, y), or None."""
        if not self._segments:
            return None
        cx, cy = self._core_center()
        dx = float(x) - cx
        dy = float(y) - cy
        dist = math.hypot(dx, dy)
        if dist < self._RADIAL_INNER_HIT:
            return None

        angle_deg = (math.degrees(math.atan2(dy, dx)) + 90.0) % 360.0
        primaries, _, _ = self._compute_petal_geometries()
        for geom in primaries:
            # Allow slightly forgiving hit envelope around painted primary petals
            r_min = max(self._RADIAL_INNER_HIT, geom.r_in - 4.0)
            r_max = geom.r_out + 14.0
            if r_min <= dist <= r_max:
                delta = ((angle_deg - geom.mid_cw_deg + 180.0) % 360.0) - 180.0
                if abs(delta) <= (geom.span_deg / 2.0) + 3.0:
                    return geom.index
        return None

    def branch_segment_at_point(self, x: float, y: float) -> Optional[int]:
        """Return index of fanned-out branch petal at local (x, y), or None."""
        if not (self._branch_open or self._branch_progress > 0.12):
            return None
        cx, cy = self._core_center()
        dx = float(x) - cx
        dy = float(y) - cy
        dist = math.hypot(dx, dy)
        angle_deg = (math.degrees(math.atan2(dy, dx)) + 90.0) % 360.0

        _, branches, _ = self._compute_petal_geometries()
        for b_geom in branches:
            r_min = b_geom.r_in - 4.0
            r_max = b_geom.r_out + 12.0
            if r_min <= dist <= r_max:
                delta = ((angle_deg - b_geom.mid_cw_deg + 180.0) % 360.0) - 180.0
                if abs(delta) <= (b_geom.span_deg / 2.0) + 3.0:
                    return b_geom.index
        return None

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
            if seg.is_custom and (seg.force_prompt or not self._custom_configured):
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

        self._awaiting_custom_input = False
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
        self._awaiting_custom_input = True
        self.custom_prompt_started.emit()
        dlg = CustomTargetDialog(
            initial_value=self._custom_value,
            initial_unit=self._custom_unit,
            has_pending_files=bool(pending_paths),
            file_count=len(pending_paths) if pending_paths else 0,
            parent=None,
        )
        self._custom_dialog = dlg
        if self.isVisible():
            cx, cy = self._core_center()
            wx = self._pos_x if self._pos_x is not None else float(self.x())
            wy = self._pos_y if self._pos_y is not None else float(self.y())
            hint_sz = dlg.sizeHint()
            dx = int(round(wx + cx - hint_sz.width() / 2.0))
            dy = int(round(wy + cy - hint_sz.height() / 2.0))
            geom = self._screen_available_geometry()
            if geom is not None:
                dx = max(geom.left() + 8, min(geom.left() + geom.width() - hint_sz.width() - 8, dx))
                dy = max(geom.top() + 8, min(geom.top() + geom.height() - hint_sz.height() - 8, dy))
            dlg.move(dx, dy)

        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        dlg.value_spin.setFocus()
        dlg.value_spin.selectAll()

        accepted = dlg.exec_() == QDialog.Accepted
        self._custom_dialog = None
        self._awaiting_custom_input = False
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
            self._awaiting_custom_input = False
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
                cx, cy = self._core_center()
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
        self._reposition_center_offset = None
        self._reposition_mouse_confirmed_down = False
        self._last_left_press_time = None
        self._last_left_release_time = None
        self._last_left_press_pos = None
        self._last_left_release_pos = None
        if QWidget.mouseGrabber() is self:
            self.releaseMouse()
        self.unsetCursor()

    def _layout_for_screen_center(
        self,
        gx: float,
        gy: float,
    ) -> Tuple[float, float, float, float]:
        """Compute clamped window origin (wx, wy) and local core offset (ox, oy).

        Keeps the QWidget window within the screen's availableGeometry() while
        allowing the donut core itself to sit within _CORE_EDGE_MARGIN of any
        screen edge or corner.
        """
        half = self._CANVAS_SIZE / 2.0
        screen = (
            QApplication.screenAt(QPoint(int(round(gx)), int(round(gy))))
            or QApplication.primaryScreen()
        )
        if screen is None:
            return gx - half, gy - half, 0.0, 0.0

        geom = screen.availableGeometry()
        g_left = float(geom.left())
        g_top = float(geom.top())
        g_right = float(geom.left() + geom.width())
        g_bottom = float(geom.top() + geom.height())

        margin = self._CORE_EDGE_MARGIN
        clamped_gx = max(g_left + margin, min(g_right - margin, gx))
        clamped_gy = max(g_top + margin, min(g_bottom - margin, gy))

        max_wx = max(g_left, g_right - float(self._CANVAS_SIZE))
        max_wy = max(g_top, g_bottom - float(self._CANVAS_SIZE))
        wx = max(g_left, min(max_wx, clamped_gx - half))
        wy = max(g_top, min(max_wy, clamped_gy - half))

        ox = clamped_gx - (wx + half)
        oy = clamped_gy - (wy + half)
        return wx, wy, ox, oy

    def _move_for_reposition(self, global_x: int, global_y: int) -> None:
        """Move the donut to follow the pointer smoothly, including near screen edges."""
        offset = self._reposition_center_offset or QPoint(0, 0)
        target_gx = float(global_x - offset.x())
        target_gy = float(global_y - offset.y())
        wx, wy, ox, oy = self._layout_for_screen_center(target_gx, target_gy)
        self._pos_x = wx
        self._pos_y = wy
        self._core_offset_x = ox
        self._core_offset_y = oy
        self._placed_pos = (wx, wy)
        self._placed_core_offset = (ox, oy)
        ix, iy = int(round(wx)), int(round(wy))
        if self.x() != ix or self.y() != iy:
            self.move(ix, iy)
        self._update_hit_mask()
        self.update()

    def _finish_reposition(self) -> None:
        """Complete repositioning, restore idle labels, and emit the saved position."""
        placed = self._placed_pos
        self._clear_reposition_state()
        self._status_title = "SMOL"
        self._status_subtitle = "Drop file"
        self._update_hit_mask(force=True)
        self.update()
        if placed is not None:
            self.position_changed.emit(
                int(round(placed[0])),
                int(round(placed[1])),
            )

    def _is_double_click_press(self, event) -> bool:
        """Return True if a left press is the 2nd click of a two-click drag gesture."""
        if self._last_left_press_time is None or self._last_left_press_pos is None:
            return False
        now = time.monotonic()
        # Generous human-paced two-click timing window so normal double-clicks
        # and tap-pause-hold gestures reliably start dragging on the 2nd click.
        press_interval_s = max(1.25, (QApplication.doubleClickInterval() * 2.8) / 1000.0)
        within_press = (now - self._last_left_press_time) <= press_interval_s
        within_release = False
        if self._last_left_release_time is not None:
            release_interval_s = max(0.95, (QApplication.doubleClickInterval() * 2.2) / 1000.0)
            within_release = (now - self._last_left_release_time) <= release_interval_s
        if not (within_press or within_release):
            return False

        gpos = event.globalPos()
        d_press = math.hypot(
            gpos.x() - self._last_left_press_pos.x(),
            gpos.y() - self._last_left_press_pos.y(),
        )
        d_release = d_press
        if self._last_left_release_pos is not None:
            d_release = math.hypot(
                gpos.x() - self._last_left_release_pos.x(),
                gpos.y() - self._last_left_release_pos.y(),
            )
        return min(d_press, d_release) <= 72.0 or self._is_in_core_hit(event.pos())

    def _compute_center_offset(self, global_pos: QPoint) -> QPoint:
        cx, cy = self._core_center()
        top_left = self.frameGeometry().topLeft()
        core_global = QPoint(
            int(round(top_left.x() + cx)),
            int(round(top_left.y() + cy)),
        )
        return global_pos - core_global

    def _begin_reposition(self, event) -> None:
        self._repositioning = True
        self._reposition_center_offset = self._compute_center_offset(event.globalPos())
        self._reposition_mouse_confirmed_down = False
        self._last_left_press_time = None
        self._last_left_release_time = None
        self._last_left_press_pos = None
        self._last_left_release_pos = None
        self._manual_pinned = True
        self._status_title = "Move"
        self._status_subtitle = "Release to place"
        self.setCursor(Qt.ClosedHandCursor)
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
            and self._is_in_core_hit(event.pos())
        ):
            self._begin_reposition(event)
            return
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event) -> None:
        if self._repositioning and event.button() == Qt.LeftButton:
            if self._reposition_center_offset is None:
                self._reposition_center_offset = self._compute_center_offset(event.globalPos())
            event.accept()
            return

        if (
            event.button() == Qt.LeftButton
            and not self._drag_active
            and self._state in (DonutState.SUMMONED, DonutState.HOVER_READY)
        ):
            if not self._is_in_core_hit(event.pos()):
                event.ignore()
                return
            if self._is_trigger_key_held(event) or self._is_double_click_press(event):
                self._begin_reposition(event)
                return
            self._last_left_press_time = time.monotonic()
            self._last_left_release_time = None
            self._last_left_press_pos = event.globalPos()
            self._last_left_release_pos = None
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
            self._last_left_release_pos = event.globalPos()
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
            self._dismissing = False
            self._dismiss_anim.stop()
            self.setWindowOpacity(1.0)
            self._hide_timer.stop()
            self._clear_reposition_state()
            self._drag_active = True
            self._locked_during_hover = True
            self._hover_count = len(paths)
            self._state = DonutState.HOVER_READY
            self._scale_target = 1.08
            self.expand_radial_ring()
            self._update_hit_mask(force=True)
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

        if chosen_seg is not None and chosen_seg.is_custom and (
            chosen_seg.force_prompt or not self._custom_configured
        ):
            self._pending_custom_paths = paths
            self._awaiting_custom_input = True
            self._manual_pinned = False
            self.custom_prompt_started.emit()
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
            max_x = max(float(geom.left()), float(geom.left() + geom.width() - self._CANVAS_SIZE))
            max_y = max(float(geom.top()), float(geom.top() + geom.height() - self._CANVAS_SIZE))
            tx = max(float(geom.left()), min(max_x, tx))
            ty = max(float(geom.top()), min(max_y, ty))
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
        now = time.monotonic()
        dt = min(0.05, max(0.004, now - self._last_tick_time))
        self._last_tick_time = now

        self._phase = (self._phase + dt * 5.0) % math.tau
        if (
            self._appear_anim.state() != QPropertyAnimation.Running
            and not self._dismissing
        ):
            scale_alpha = 1.0 - math.exp(-18.0 * dt)
            self._scale_current += (self._scale_target - self._scale_current) * scale_alpha

        # Frame-rate-independent smooth per-petal hover animation weights
        hover_alpha = 1.0 - math.exp(-22.0 * dt)
        for idx in range(len(self._segment_hover_weights)):
            target_w = 1.0 if idx == self._hovered_segment_index else 0.0
            cur_w = self._segment_hover_weights[idx]
            self._segment_hover_weights[idx] = cur_w + (target_w - cur_w) * hover_alpha

        for idx in range(len(self._branch_hover_weights)):
            target_w = 1.0 if idx == self._hovered_branch_index else 0.0
            cur_w = self._branch_hover_weights[idx]
            self._branch_hover_weights[idx] = cur_w + (target_w - cur_w) * hover_alpha

        center_target_w = (
            1.0
            if (self._state == DonutState.HOVER_READY and self._center_cancel_hovered)
            else 0.0
        )
        self._center_cancel_weight += (center_target_w - self._center_cancel_weight) * hover_alpha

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
            and not self._awaiting_custom_input
            and not self._dismissing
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
        if cx is None or cy is None:
            def_cx, def_cy = self._core_center()
            if cx is None:
                cx = def_cx
            if cy is None:
                cy = def_cy

        r_safe = max(10.0, float(inner_radius) - 2.5)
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
        """Render animated radial target-size petals and the Smallest/Custom sub-branch."""
        if self._radial_progress <= 0.02 or not self._segments:
            return

        p_alpha = max(0.0, min(1.0, self._radial_progress))
        primaries, branches, _ = self._compute_petal_geometries()

        for geom in primaries:
            idx = geom.index
            seg = geom.segment
            hover_w = (
                self._segment_hover_weights[idx]
                if idx < len(self._segment_hover_weights)
                else 0.0
            )
            r_in = geom.r_in + 2.0 * hover_w
            r_out = geom.r_out + 9.0 * hover_w

            start_cw_deg = geom.start_cw_deg
            arc_span = geom.span_deg
            mid_cw_deg = geom.mid_cw_deg
            qt_start_ccw = 90.0 - start_cw_deg

            outer_rect = QRectF(cx - r_out, cy - r_out, r_out * 2.0, r_out * 2.0)
            inner_rect = QRectF(cx - r_in, cy - r_in, r_in * 2.0, r_in * 2.0)

            path = QPainterPath()
            start_rad = math.radians(start_cw_deg - 90.0)
            path.moveTo(cx + r_in * math.cos(start_rad), cy + r_in * math.sin(start_rad))
            path.arcTo(outer_rect, qt_start_ccw, -arc_span)
            path.arcTo(inner_rect, qt_start_ccw - arc_span, arc_span)
            path.closeSubpath()

            alpha_bg = int(round((185 + 55 * hover_w) * p_alpha))
            if hover_w > 0.15:
                fill_color = QColor(
                    int(34 + 65 * hover_w),
                    int(40 + 62 * hover_w),
                    int(66 + 175 * hover_w),
                    alpha_bg,
                )
                border_color = QColor(129, 140, 248, int(235 * p_alpha))
            else:
                fill_color = QColor(22, 24, 34, alpha_bg)
                border_color = QColor(99, 102, 241, int(135 * p_alpha))

            if seg.has_branch and hover_w <= 0.15:
                fill_color = QColor(20, 34, 38, alpha_bg)
                border_color = QColor(56, 189, 248, int(155 * p_alpha))

            painter.setPen(QPen(border_color, 1.5 + hover_w * 0.9))
            painter.setBrush(fill_color)
            painter.drawPath(path)

            if p_alpha > 0.30:
                label_r = (r_in + r_out) / 2.0
                mid_rad = math.radians(mid_cw_deg - 90.0)
                lx = cx + label_r * math.cos(mid_rad)
                ly = cy + label_r * math.sin(mid_rad)
                text_alpha = int(min(255, max(0, (p_alpha - 0.30) / 0.70 * 255)))
                painter.setPen(QColor(248, 250, 252, text_alpha))
                compact_pt = 6.5 if arc_span < 34.0 else 7.5
                if seg.has_branch:
                    painter.setFont(QFont("Inter", int(round(compact_pt)), QFont.Bold))
                    txt_rect = QRectF(lx - 32.0, ly - 15.0, 64.0, 30.0)
                    painter.drawText(
                        txt_rect,
                        Qt.AlignCenter | Qt.TextWordWrap,
                        "Smallest\n/ Custom",
                    )
                else:
                    painter.setFont(QFont("Inter", 7 if arc_span < 34.0 else 8, QFont.Bold))
                    txt_rect = QRectF(lx - 30.0, ly - 10.0, 60.0, 20.0)
                    painter.drawText(txt_rect, Qt.AlignCenter, seg.label)

        # Render animated sub-ring branch petals fanning out from Smallest / Custom
        b_alpha = max(0.0, min(1.0, self._branch_progress * p_alpha))
        if b_alpha > 0.02 and branches:
            for b_geom in branches:
                b_idx = b_geom.index
                b_seg = b_geom.segment
                hover_w = (
                    self._branch_hover_weights[b_idx]
                    if b_idx < len(self._branch_hover_weights)
                    else 0.0
                )
                r_in = b_geom.r_in + 2.0 * hover_w
                r_out = b_geom.r_out + 8.0 * hover_w
                start_cw = b_geom.start_cw_deg
                sub_span = b_geom.span_deg
                mid_cw = b_geom.mid_cw_deg
                qt_start_ccw = 90.0 - start_cw

                outer_rect = QRectF(cx - r_out, cy - r_out, r_out * 2.0, r_out * 2.0)
                inner_rect = QRectF(cx - r_in, cy - r_in, r_in * 2.0, r_in * 2.0)

                path = QPainterPath()
                start_rad = math.radians(start_cw - 90.0)
                path.moveTo(cx + r_in * math.cos(start_rad), cy + r_in * math.sin(start_rad))
                path.arcTo(outer_rect, qt_start_ccw, -sub_span)
                path.arcTo(inner_rect, qt_start_ccw - sub_span, sub_span)
                path.closeSubpath()

                alpha_bg = int(round((195 + 50 * hover_w) * b_alpha))
                if hover_w > 0.15:
                    fill_color = QColor(
                        int(24 + 54 * hover_w),
                        int(52 + 88 * hover_w),
                        int(86 + 152 * hover_w),
                        alpha_bg,
                    )
                    border_color = QColor(56, 189, 248, int(240 * b_alpha))
                elif b_seg.is_custom:
                    fill_color = QColor(32, 26, 52, alpha_bg)
                    border_color = QColor(167, 139, 250, int(175 * b_alpha))
                else:
                    fill_color = QColor(20, 38, 44, alpha_bg)
                    border_color = QColor(56, 189, 248, int(175 * b_alpha))

                painter.setPen(QPen(border_color, 1.6 + hover_w * 0.9))
                painter.setBrush(fill_color)
                painter.drawPath(path)

                if b_alpha > 0.30:
                    label_r = (r_in + r_out) / 2.0
                    mid_rad = math.radians(mid_cw - 90.0)
                    lx = cx + label_r * math.cos(mid_rad)
                    ly = cy + label_r * math.sin(mid_rad)
                    text_alpha = int(min(255, max(0, (b_alpha - 0.30) / 0.70 * 255)))
                    painter.setPen(QColor(248, 250, 252, text_alpha))
                    if b_seg.key == "custom_edit":
                        painter.setFont(QFont("Inter", 7, QFont.Bold))
                        display_txt = "New Size…"
                    elif b_seg.is_custom and self._custom_configured:
                        painter.setFont(QFont("Inter", 8, QFont.Bold))
                        display_txt = f"Custom\n{_format_target_label(self._custom_target_bytes)}"
                    elif b_seg.is_custom:
                        painter.setFont(QFont("Inter", 8, QFont.Bold))
                        display_txt = "Custom\n(Set…)"
                    else:
                        painter.setFont(QFont("Inter", 8, QFont.Bold))
                        display_txt = b_seg.label
                    txt_rect = QRectF(lx - 36.0, ly - 15.0, 72.0, 30.0)
                    painter.drawText(txt_rect, Qt.AlignCenter | Qt.TextWordWrap, display_txt)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        cx, cy = self._core_center()

        # Subtle alpha=1 backing only over active/visible petals when drag-expanded
        # (never over empty outer space when collapsed).
        if self._state in (DonutState.SUMMONED, DonutState.HOVER_READY):
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 0, 0, 1))
            if self._drag_active or self._radial_progress > 0.03:
                primaries, branches, _ = self._compute_petal_geometries()
                for geom in primaries:
                    painter.drawPolygon(
                        self._sector_polygon(
                            cx,
                            cy,
                            max(44.0, geom.r_in - 6.0),
                            geom.r_out + 10.0,
                            geom.start_cw_deg,
                            geom.span_deg,
                            pad_deg=3.0,
                        )
                    )
                if self._branch_open or self._branch_progress > 0.05:
                    for b_geom in branches:
                        painter.drawPolygon(
                            self._sector_polygon(
                                cx,
                                cy,
                                max(44.0, b_geom.r_in - 8.0),
                                b_geom.r_out + 10.0,
                                b_geom.start_cw_deg,
                                b_geom.span_deg,
                                pad_deg=3.0,
                            )
                        )
            else:
                painter.drawEllipse(QPointF(cx, cy), self._CORE_MASK_RADIUS, self._CORE_MASK_RADIUS)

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
