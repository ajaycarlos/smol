"""Floating donut overlay widget with animated radial size ring.

Renders a frameless, translucent, always-on-top custom QPainter ring target
that spawns anchored at the instant cursor position on trigger-key + drag
(or at a pinned spot when summoned manually), masks out transparent space so
surrounding desktop items remain clickable, adapts its radial wing layout
intelligently near screen edges/walls, and animates smoothly on appear,
expand, hover, and dismiss.
"""

from dataclasses import dataclass
from enum import Enum
import math
import os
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

from smol.config.defaults import (
    DEFAULT_DONUT_SCALE,
    KB_BYTES,
    MAX_DONUT_SCALE,
    MB_BYTES,
    MIN_DONUT_SCALE,
)
from smol.core.models import CompressionMode, DropTargetOverride
from smol.core.validators import is_supported_drop_path
from smol.utils.file_ops import format_size_suffix


class DonutState(Enum):
    """Visual lifecycle states for the signature SMOL donut."""

    IDLE = "idle"
    SUMMONED = "summoned"
    HOVER_READY = "hover_ready"
    UNSUPPORTED = "unsupported"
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
class ActionWing:
    """Represents a compact icon-only radial action wing on donut drag."""

    key: str
    label: str
    subtitle: str


@dataclass(frozen=True)
class _ActionWingGeometry:
    """Computed angular & radial bounds for a single radial action wing."""

    index: int
    wing: ActionWing
    start_cw_deg: float
    span_deg: float
    r_in: float
    r_out: float

    @property
    def mid_cw_deg(self) -> float:
        return (self.start_cw_deg + (self.span_deg / 2.0)) % 360.0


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


DEFAULT_ACTION_WINGS: List[ActionWing] = [
    ActionWing("settings", "Settings", "Preferences"),
    ActionWing("hide", "Hide SMOL", "Hide donut"),
    ActionWing("quit", "Quit SMOL", "Close app"),
]


DEFAULT_IMAGE_RADIAL_SEGMENTS: List[RadialSegment] = [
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

DEFAULT_MEDIA_RADIAL_SEGMENTS: List[RadialSegment] = [
    RadialSegment("5MB", "5 MB", CompressionMode.TARGET_SIZE, 5 * MB_BYTES, "_5MB"),
    RadialSegment("10MB", "10 MB", CompressionMode.TARGET_SIZE, 10 * MB_BYTES, "_10MB"),
    RadialSegment("16MB", "16 MB", CompressionMode.TARGET_SIZE, 16 * MB_BYTES, "_16MB"),
    RadialSegment("25MB", "25 MB", CompressionMode.TARGET_SIZE, 25 * MB_BYTES, "_25MB"),
    RadialSegment("50MB", "50 MB", CompressionMode.TARGET_SIZE, 50 * MB_BYTES, "_50MB"),
    RadialSegment(
        "smallest_custom",
        "Smallest / Custom",
        CompressionMode.SMALLEST,
        None,
        "_smallest",
        has_branch=True,
    ),
]

TUTORIAL_IMAGE_RADIAL_SEGMENTS: List[RadialSegment] = [
    RadialSegment("50KB", "50 KB", CompressionMode.TARGET_SIZE, 50 * KB_BYTES, "_50KB"),
    RadialSegment("100KB", "100 KB", CompressionMode.TARGET_SIZE, 100 * KB_BYTES, "_100KB"),
    RadialSegment("200KB", "200 KB", CompressionMode.TARGET_SIZE, 200 * KB_BYTES, "_200KB"),
    RadialSegment("500KB", "500 KB", CompressionMode.TARGET_SIZE, 500 * KB_BYTES, "_500KB"),
    RadialSegment("1MB", "1 MB", CompressionMode.TARGET_SIZE, MB_BYTES, "_1MB"),
]

TUTORIAL_MEDIA_RADIAL_SEGMENTS: List[RadialSegment] = [
    RadialSegment("5MB", "5 MB", CompressionMode.TARGET_SIZE, 5 * MB_BYTES, "_5MB"),
    RadialSegment("10MB", "10 MB", CompressionMode.TARGET_SIZE, 10 * MB_BYTES, "_10MB"),
    RadialSegment("16MB", "16 MB", CompressionMode.TARGET_SIZE, 16 * MB_BYTES, "_16MB"),
    RadialSegment("25MB", "25 MB", CompressionMode.TARGET_SIZE, 25 * MB_BYTES, "_25MB"),
    RadialSegment("50MB", "50 MB", CompressionMode.TARGET_SIZE, 50 * MB_BYTES, "_50MB"),
    RadialSegment("500KB", "500 KB", CompressionMode.TARGET_SIZE, 500 * KB_BYTES, "_500KB"),
]

DEFAULT_RADIAL_SEGMENTS: List[RadialSegment] = DEFAULT_IMAGE_RADIAL_SEGMENTS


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
    settings_requested = pyqtSignal()
    quit_requested = pyqtSignal()
    visibility_changed = pyqtSignal(bool)

    _CANVAS_SIZE = 440
    _FRAME_MS = 16  # ~60fps animation & drag-reposition tick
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
    _ACTION_WING_THICKNESS = 38.0
    _ACTION_REPOSITION_PAD = 22.0
    _ACTION_DRAG_START_PX = 8.0

    def __init__(
        self,
        cursor_provider: Optional[Callable[[], Tuple[int, int]]] = None,
        mouse_pressed_provider: Optional[Callable[[], bool]] = None,
        trigger_key: str = "ctrl",
        trigger_key_pressed_provider: Optional[Callable[[], bool]] = None,
        size_scale: float = DEFAULT_DONUT_SCALE,
        embedded: bool = False,
        tutorial_mode: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._cursor_provider = cursor_provider
        self._mouse_pressed_provider = mouse_pressed_provider
        self._trigger_key = str(trigger_key or "ctrl").strip().lower()
        self._trigger_key_pressed_provider = trigger_key_pressed_provider
        self._size_scale: float = self._clamp_size_scale(size_scale)
        self._embedded: bool = bool(embedded)
        self._tutorial_mode: bool = bool(tutorial_mode)
        self._embedded_opacity: float = 1.0

        if self._embedded:
            self.setWindowFlags(Qt.Widget)
            self.setAttribute(Qt.WA_TranslucentBackground, True)
            self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        else:
            self.setWindowFlags(
                Qt.FramelessWindowHint
                | Qt.WindowStaysOnTopHint
                | Qt.Tool
                | Qt.WindowDoesNotAcceptFocus
            )
            self.setAttribute(Qt.WA_TranslucentBackground, True)
            self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAcceptDrops(not self._embedded)
        self.setMouseTracking(True)
        canvas_px = self._canvas_size_px()
        self.setFixedSize(canvas_px, canvas_px)

        self._state: DonutState = DonutState.IDLE
        self._manual_pinned = False
        self._waiting_for_drag = False
        self._painter_appear_fade = False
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
        self._reposition_offset_fx: float = 0.0
        self._reposition_offset_fy: float = 0.0
        self._reposition_ease_to_center: bool = False
        self._reposition_mouse_confirmed_down: bool = False
        self._last_left_press_time: Optional[float] = None
        self._last_left_release_time: Optional[float] = None
        self._last_left_press_pos: Optional[QPoint] = None
        self._last_left_release_pos: Optional[QPoint] = None
        self._last_mask_signature: Optional[Tuple[object, ...]] = None
        self._simulated_rooms: Optional[Tuple[float, float, float, float]] = None

        # Core drag-to-action radial wing state
        self._core_drag_pressing: bool = False
        self._core_drag_press_pos: Optional[QPoint] = None
        self._core_drag_mouse_confirmed_down: bool = False
        self._action_drag_active: bool = False
        self._action_wings: List[ActionWing] = list(DEFAULT_ACTION_WINGS)
        self._action_progress: float = 0.0
        self._hovered_action_index: Optional[int] = None
        self._action_hover_weights: List[float] = [0.0] * len(self._action_wings)

        # Saved custom target state
        self._custom_value: float = 150.0
        self._custom_unit: str = "KB"
        self._custom_target_bytes: int = 150 * KB_BYTES
        self._custom_configured: bool = False

        # Radial target-size ring state
        self._segments: List[RadialSegment] = self._segments_for_category("image")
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
        self._pending_selection_paths: List[Path] = []
        self._file_selection_mode: bool = False
        self._selection_press_pos: Optional[QPoint] = None
        self._hover_file_label: Optional[str] = None
        self._custom_dialog: Optional[CustomTargetDialog] = None
        self._enable_sounds: bool = True
        self._reduce_animations: bool = False
        self._hover_file_size: Optional[int] = None
        self._hover_file_category: Optional[str] = None
        self._modifier_action: Optional[str] = None
        self._snap_sound_effect = None
        self._snap_sound_path: Optional[str] = None
        self._snap_sound_attempted: bool = False
        self._last_sound_time: float = 0.0

        self._radial_anim = QPropertyAnimation(self, b"radialProgress", self)
        self._radial_anim.setDuration(210)
        self._radial_anim.setEasingCurve(QEasingCurve.OutCubic)

        self._branch_anim = QPropertyAnimation(self, b"branchProgress", self)
        self._branch_anim.setDuration(190)
        self._branch_anim.setEasingCurve(QEasingCurve.OutCubic)

        self._action_anim = QPropertyAnimation(self, b"actionProgress", self)
        self._action_anim.setDuration(180)
        self._action_anim.setEasingCurve(QEasingCurve.OutCubic)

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
        self._hide_timer.timeout.connect(self._on_outcome_timer_expired)

        self._empty_drag_timer = QTimer(self)
        self._empty_drag_timer.setSingleShot(True)
        self._empty_drag_timer.timeout.connect(self._on_empty_drag_timeout)

    @pyqtProperty(float)
    def actionProgress(self) -> float:
        return self._action_progress

    @actionProgress.setter
    def actionProgress(self, value: float) -> None:
        self._action_progress = max(0.0, float(value))
        self._update_hit_mask()
        self.update()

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

    def _set_overlay_opacity(self, value: float) -> None:
        clamped = max(0.0, min(1.0, float(value)))
        if self._embedded:
            self._embedded_opacity = clamped
            self.update()
        else:
            self.setWindowOpacity(clamped)

    def _get_overlay_opacity(self) -> float:
        if self._embedded:
            return self._embedded_opacity
        return float(self.windowOpacity())

    @pyqtProperty(float)
    def appearProgress(self) -> float:
        return self._appear_progress

    @appearProgress.setter
    def appearProgress(self, value: float) -> None:
        self._appear_progress = max(0.0, float(value))
        self._scale_current = 0.72 + (0.28 * self._appear_progress)
        if not self._painter_appear_fade:
            self._set_overlay_opacity(max(0.0, min(1.0, self._appear_progress * 1.25)))
        self.update()

    @pyqtProperty(float)
    def dismissProgress(self) -> float:
        return self._appear_progress

    @dismissProgress.setter
    def dismissProgress(self, value: float) -> None:
        v = max(0.0, min(1.0, float(value)))
        self._appear_progress = v
        self._scale_current = 0.78 + (0.22 * v)
        self._set_overlay_opacity(v)
        self.update()

    @staticmethod
    def _clamp_size_scale(scale: float) -> float:
        try:
            val = float(scale)
            if not (val == val):
                val = DEFAULT_DONUT_SCALE
        except (TypeError, ValueError):
            val = DEFAULT_DONUT_SCALE
        return round(max(MIN_DONUT_SCALE, min(MAX_DONUT_SCALE, val)), 2)

    def _canvas_size_px(self) -> int:
        return max(240, int(round(self._CANVAS_SIZE * self._size_scale)))

    def _core_radius_px(self) -> float:
        return self._CORE_RADIUS * self._size_scale

    def _core_thickness_px(self) -> float:
        return self._CORE_THICKNESS * self._size_scale

    def _core_mask_radius_px(self) -> float:
        return self._CORE_MASK_RADIUS * self._size_scale

    def _core_edge_margin_px(self) -> float:
        return self._CORE_EDGE_MARGIN * self._size_scale

    def _radial_inner_hit_px(self) -> float:
        return self._RADIAL_INNER_HIT * self._size_scale

    def _action_wing_outer_px(self) -> float:
        inner_base = (self._CORE_RADIUS + self._CORE_THICKNESS * 0.55 + 8.0) * self._size_scale
        return inner_base + self._ACTION_WING_THICKNESS * self._size_scale

    def _action_reposition_handoff_px(self) -> float:
        return self._action_wing_outer_px() + self._ACTION_REPOSITION_PAD * self._size_scale

    @property
    def size_scale(self) -> float:
        return self._size_scale

    def set_size_scale(self, scale: float) -> None:
        """Resize the donut overlay cleanly while preserving its screen center."""
        new_scale = self._clamp_size_scale(scale)
        if abs(new_scale - self._size_scale) < 1e-4:
            return

        old_half = self.width() / 2.0
        cur_gx: Optional[float] = None
        cur_gy: Optional[float] = None
        if self.isVisible() or self._pos_x is not None:
            wx = self._pos_x if self._pos_x is not None else float(self.x())
            wy = self._pos_y if self._pos_y is not None else float(self.y())
            cur_gx = wx + old_half + self._core_offset_x
            cur_gy = wy + old_half + self._core_offset_y

        placed_gx: Optional[float] = None
        placed_gy: Optional[float] = None
        if self._placed_pos is not None:
            placed_gx = self._placed_pos[0] + old_half + self._placed_core_offset[0]
            placed_gy = self._placed_pos[1] + old_half + self._placed_core_offset[1]

        self._size_scale = new_scale
        canvas_px = self._canvas_size_px()
        self.setFixedSize(canvas_px, canvas_px)

        if placed_gx is not None and placed_gy is not None:
            wx_p, wy_p, ox_p, oy_p = self._layout_for_screen_center(placed_gx, placed_gy)
            self._placed_pos = (wx_p, wy_p)
            self._placed_core_offset = (ox_p, oy_p)

        if cur_gx is not None and cur_gy is not None:
            wx_c, wy_c, ox_c, oy_c = self._layout_for_screen_center(cur_gx, cur_gy)
            self._pos_x = wx_c
            self._pos_y = wy_c
            self._core_offset_x = ox_c
            self._core_offset_y = oy_c
            if self.isVisible():
                self.move(int(round(wx_c)), int(round(wy_c)))

        if self.isVisible():
            self._update_hit_mask(force=True)
            self.update()

    @property
    def state(self) -> DonutState:
        return self._state

    @property
    def is_manual_pinned(self) -> bool:
        return self._manual_pinned

    @property
    def is_waiting_for_drag(self) -> bool:
        """Return True while an invisible drop-catcher is awaiting an actual OS file drag."""
        return self._waiting_for_drag

    @property
    def is_overlay_visible(self) -> bool:
        """Return True only when the donut UI itself is visibly shown to the user."""
        return self.isVisible() and not self._waiting_for_drag and self._state != DonutState.IDLE

    @property
    def is_drag_active(self) -> bool:
        return self._drag_active

    @property
    def is_action_drag_active(self) -> bool:
        return self._action_drag_active

    @property
    def action_wings(self) -> List[ActionWing]:
        return list(self._action_wings)

    @property
    def hovered_action_wing(self) -> Optional[ActionWing]:
        if self._hovered_action_index is not None:
            if 0 <= self._hovered_action_index < len(self._action_wings):
                return self._action_wings[self._hovered_action_index]
        return None

    @property
    def is_repositioning(self) -> bool:
        return self._repositioning

    @property
    def is_awaiting_custom_input(self) -> bool:
        return self._awaiting_custom_input

    @property
    def is_file_selection_active(self) -> bool:
        return self._file_selection_mode and self.isVisible() and not self._dismissing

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
        half = self.width() / 2.0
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
        """Clear any user-placed position so the donut spawns at the cursor again."""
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
            if self._state in (DonutState.HOVER_READY, DonutState.UNSUPPORTED):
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

    def _init_sound_effect(self) -> None:
        self._snap_sound_effect = None
        self._snap_sound_attempted = True
        if not getattr(self, "_enable_sounds", True):
            return
        if os.environ.get("QT_QPA_PLATFORM", "").strip().lower() == "offscreen":
            return
        app = QApplication.instance()
        if app is not None and str(app.platformName()).strip().lower() == "offscreen":
            return
        try:
            import io, math, struct, tempfile, wave
            from PyQt5.QtCore import QUrl
            from PyQt5.QtMultimedia import QSoundEffect

            buf = io.BytesIO()
            with wave.open(buf, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(44100)
                frames = []
                for i in range(int(44100 * 0.016)):
                    t = i / 44100.0
                    decay = math.exp(-t * 300.0)
                    sample = int(32767.0 * 0.35 * decay * math.sin(2.0 * math.pi * 1400.0 * t))
                    frames.append(struct.pack("<h", max(-32767, min(32767, sample))))
                w.writeframes(b"".join(frames))

            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
                f.write(buf.getvalue())
                sound_path = f.name
            self._snap_sound_path = sound_path

            def _cleanup_sound_file(_obj=None, p: str = sound_path) -> None:
                try:
                    os.unlink(p)
                except OSError:
                    pass

            self.destroyed.connect(_cleanup_sound_file)

            effect = QSoundEffect(self)
            effect.setSource(QUrl.fromLocalFile(sound_path))
            effect.setVolume(0.35)
            self._snap_sound_effect = effect
        except Exception:
            self._snap_sound_effect = None

    def _play_snap_sound(self) -> None:
        if not getattr(self, "_enable_sounds", True):
            return
        if self._snap_sound_effect is None and not getattr(self, "_snap_sound_attempted", False):
            self._init_sound_effect()
        now = time.monotonic()
        if now - getattr(self, "_last_sound_time", 0.0) < 0.06:
            return
        self._last_sound_time = now
        try:
            if self._snap_sound_effect is not None:
                self._snap_sound_effect.play()
        except Exception:
            pass

    def set_reduce_animations(self, reduced: bool) -> None:
        """Shorten or disable non-essential transition animations when reduced motion is enabled."""
        self._reduce_animations = bool(reduced)
        if self._reduce_animations:
            self._radial_anim.setDuration(1)
            self._branch_anim.setDuration(1)
            self._action_anim.setDuration(1)
            self._appear_anim.setDuration(1)
            self._dismiss_anim.setDuration(1)
        else:
            self._radial_anim.setDuration(210)
            self._branch_anim.setDuration(190)
            self._action_anim.setDuration(180)
            self._appear_anim.setDuration(165)
            self._dismiss_anim.setDuration(140)

    def set_enable_sounds(self, enable: bool) -> None:
        self._enable_sounds = bool(enable)
        if not self._enable_sounds:
            self._snap_sound_attempted = False

    def _segments_for_category(self, category: Optional[str]) -> List[RadialSegment]:
        clean_cat = "media" if category == "media" else "image"
        if self._tutorial_mode:
            return list(
                TUTORIAL_MEDIA_RADIAL_SEGMENTS
                if clean_cat == "media"
                else TUTORIAL_IMAGE_RADIAL_SEGMENTS
            )
        return list(
            DEFAULT_MEDIA_RADIAL_SEGMENTS
            if clean_cat == "media"
            else DEFAULT_IMAGE_RADIAL_SEGMENTS
        )

    def set_file_category(self, category: Optional[str]) -> None:
        """Switch petal presets adaptively: 'media' (audio/video) vs 'image' (images/PDFs/docs)."""
        clean_cat = "media" if category == "media" else "image"
        if clean_cat == getattr(self, "_hover_file_category", None):
            return
        self._hover_file_category = clean_cat
        self._segments = self._segments_for_category(clean_cat)
        self._segment_hover_weights = [0.0] * len(self._segments)
        self._branch_segments = self._build_branch_segments()
        self._branch_hover_weights = [0.0] * len(self._branch_segments)
        self._refresh_hover_labels()
        self._update_hit_mask(force=True)
        self.update()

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
        if self._reduce_animations:
            self._radial_progress = 1.0 if expand else 0.0
            self._update_hit_mask()
            self.update()
            return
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

    def _animate_action_wings(self, expand: bool) -> None:
        self._action_anim.stop()
        self._action_anim.setDuration(180 if expand else 135)
        curve = QEasingCurve(QEasingCurve.OutBack if expand else QEasingCurve.InOutCubic)
        if expand:
            curve.setOvershoot(1.10)
        self._action_anim.setEasingCurve(curve)
        self._action_anim.setStartValue(self._action_progress)
        self._action_anim.setEndValue(1.0 if expand else 0.0)
        self._action_anim.start()

    def expand_action_wings(self) -> None:
        """Fan out the compact icon-only action wings smoothly around the donut."""
        self._animate_action_wings(True)

    def collapse_action_wings(self) -> None:
        """Collapse the radial action wings smoothly back into the donut."""
        self._hovered_action_index = None
        self._animate_action_wings(False)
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

    def _start_appear_animation(self, painter_only: bool = False) -> None:
        self._dismissing = False
        self._painter_appear_fade = bool(painter_only)
        self._dismiss_anim.stop()
        self._appear_anim.stop()
        curve = QEasingCurve(QEasingCurve.OutBack)
        curve.setOvershoot(1.15)
        self._appear_anim.setEasingCurve(curve)
        self._appear_anim.setStartValue(0.0)
        self._appear_anim.setEndValue(1.0)
        self._set_overlay_opacity(1.0 if painter_only else 0.0)
        self._appear_anim.start()

    def _on_empty_drag_timeout(self) -> None:
        """Close the invisible drop-catcher if a drag release event was missed."""
        if self._waiting_for_drag and self._state == DonutState.IDLE:
            self.hide_overlay()

    def _on_outcome_timer_expired(self) -> None:
        if self._manual_pinned and self._state in (
            DonutState.SUCCESS,
            DonutState.WARNING,
            DonutState.ERROR,
        ):
            self._return_to_pinned_summoned()
            return
        self.dismiss_animated()

    def _return_to_pinned_summoned(self) -> None:
        """Return a GUI-summoned donut cleanly to ready state after outcome or cancel."""
        self._hide_timer.stop()
        self._drag_active = False
        self._hover_count = 0
        self._progress = 0.0
        self._awaiting_custom_input = False
        self._pending_custom_paths = []
        self._file_selection_mode = False
        self._pending_selection_paths = []
        self._selection_press_pos = None
        self._hover_file_label = None
        self._hovered_segment_index = None
        self._hovered_branch_index = None
        self._center_cancel_hovered = False
        self._center_cancel_weight = 0.0
        self.collapse_radial_ring()
        self.collapse_action_wings()
        self._state = DonutState.SUMMONED
        self._scale_target = 1.0
        self._status_title = "SMOL"
        self._status_subtitle = "Drop file"
        self._update_hit_mask(force=True)
        self.update()

    def _cancel_drag_keeping_summoned(self) -> None:
        """Cancel current file drag-and-drop without hiding a GUI-summoned donut."""
        self._return_to_pinned_summoned()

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
        self.collapse_action_wings()
        self._dismiss_anim.stop()
        self._dismiss_anim.setEasingCurve(QEasingCurve.InCubic)
        self._dismiss_anim.setStartValue(max(0.05, min(1.0, self._get_overlay_opacity())))
        self._dismiss_anim.setEndValue(0.0)
        self._dismiss_anim.start()

    def _on_dismiss_anim_finished(self) -> None:
        if self._dismissing:
            self._dismissing = False
            self.hide_overlay()

    def summon_for_drag(self) -> None:
        """Arm an invisible, non-activating drop-catcher at the cursor until real files enter.

        Matching Filee's drag-mode window lifecycle: an empty Ctrl+drag (rubber-band selection,
        text selection, canvas pan) never pops up any visible donut, radial petals, or action wings.
        The donut only reveals itself when dragEnterEvent delivers actual local file paths.
        """
        if self._state == DonutState.COMPRESSING:
            self.raise_()
            return
        if self._waiting_for_drag and self.isVisible():
            return
        was_visually_shown = (
            self.isVisible() and not self._waiting_for_drag and self._state != DonutState.IDLE
        )
        self._dismissing = False
        self._dismiss_anim.stop()
        self._appear_anim.stop()
        self._hide_timer.stop()
        self._empty_drag_timer.stop()
        self._radial_anim.stop()
        self._branch_anim.stop()
        self._action_anim.stop()
        self._anim_timer.stop()
        self._manual_pinned = False
        self._waiting_for_drag = True
        self._painter_appear_fade = False
        self._drag_active = False
        self._awaiting_custom_input = False
        self._file_selection_mode = False
        self._pending_selection_paths = []
        self._selection_press_pos = None
        self._hover_file_label = None
        self._hover_count = 0
        self._progress = 0.0
        self._radial_progress = 0.0
        self._branch_progress = 0.0
        self._action_progress = 0.0
        self._branch_open = False
        self._hovered_segment_index = None
        self._hovered_branch_index = None
        self._hovered_action_index = None
        self._center_cancel_hovered = False
        self._center_cancel_weight = 0.0
        self._action_hover_weights = [0.0] * len(self._action_wings)
        self._clear_reposition_state()
        self._clear_core_drag_state()
        self._state = DonutState.IDLE
        self._scale_current = 0.72
        self._scale_target = 1.0
        self._status_title = "SMOL"
        self._status_subtitle = "Drop file"
        self._core_offset_x = 0.0
        self._core_offset_y = 0.0
        self._snap_to_cursor(initial=True)
        self._set_overlay_opacity(1.0)
        self._update_hit_mask(force=True)
        self.show()
        self.raise_()
        self.update()
        self._empty_drag_timer.start(10000)
        if was_visually_shown:
            self.visibility_changed.emit(False)

    def summon(self, manual_pinned: bool = False) -> None:
        """Show the donut anchored at the cursor (or placed spot when pinned)."""
        if self._state == DonutState.COMPRESSING:
            self.raise_()
            return
        was_visible = (
            self.isVisible()
            and not self._dismissing
            and not self._waiting_for_drag
            and self._state != DonutState.IDLE
        )
        self._dismissing = False
        self._waiting_for_drag = False
        self._painter_appear_fade = False
        self._empty_drag_timer.stop()
        self._dismiss_anim.stop()
        self._hide_timer.stop()
        self._manual_pinned = manual_pinned
        self._drag_active = False
        self._awaiting_custom_input = False
        self._file_selection_mode = False
        self._pending_selection_paths = []
        self._selection_press_pos = None
        self._hover_file_label = None
        self._hover_count = 0
        self._progress = 0.0
        self._hovered_segment_index = None
        self._hovered_branch_index = None
        self._hovered_action_index = None
        self._center_cancel_hovered = False
        self._center_cancel_weight = 0.0
        self._branch_open = False
        self._radial_anim.stop()
        self._branch_anim.stop()
        self._action_anim.stop()
        self._radial_progress = 0.0
        self._branch_progress = 0.0
        self._action_progress = 0.0
        self._action_hover_weights = [0.0] * len(self._action_wings)
        self._state = DonutState.SUMMONED
        self._clear_reposition_state()
        self._clear_core_drag_state()
        self._status_title = "SMOL"
        self._status_subtitle = "Drop file"
        self._scale_target = 1.0
        # Trigger-key summon (manual_pinned=False) ALWAYS spawns at the exact instant
        # cursor position and stays anchored there (never chasing the cursor), even if
        # a parked position was saved from an earlier GUI summon or an outcome badge was visible.
        if not was_visible or not manual_pinned:
            if not was_visible:
                self._scale_current = 0.72
            if manual_pinned and self._placed_pos is not None:
                half = self.width() / 2.0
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
            if not was_visible:
                self.show()
                self.raise_()
                self._start_appear_animation()
            else:
                self._set_overlay_opacity(1.0)
                self.raise_()
        else:
            self._set_overlay_opacity(1.0)
            self._update_hit_mask(force=True)
        self._last_tick_time = time.monotonic()
        if not self._anim_timer.isActive():
            self._anim_timer.start()
        self.update()
        if not was_visible:
            self.visibility_changed.emit(True)

    def summon_for_file_selection(
        self,
        paths: List[Path],
        anchor_global_pos: Optional[QPoint] = None,
    ) -> bool:
        """Open the radial donut with target petals for click-selection after Choose Files."""
        clean_paths = [Path(p) for p in paths if p]
        if not clean_paths:
            return False

        if not any(is_supported_drop_path(p) for p in clean_paths):
            if anchor_global_pos is not None and not self._embedded:
                wx, wy, ox, oy = self._layout_for_screen_center(
                    float(anchor_global_pos.x()),
                    float(anchor_global_pos.y()),
                )
                self._pos_x = wx
                self._pos_y = wy
                self._core_offset_x = ox
                self._core_offset_y = oy
                self.move(int(round(wx)), int(round(wy)))
            self.show_outcome(
                DonutState.ERROR,
                "Unsupported format",
                "",
                auto_hide_ms=1400,
            )
            return False

        was_visible = (
            self.isVisible()
            and not self._dismissing
            and not self._waiting_for_drag
            and self._state != DonutState.IDLE
        )
        self._dismissing = False
        self._waiting_for_drag = False
        self._painter_appear_fade = False
        self._empty_drag_timer.stop()
        self._dismiss_anim.stop()
        self._hide_timer.stop()
        self._manual_pinned = False
        self._awaiting_custom_input = False
        self._pending_custom_paths = []
        self._clear_core_drag_state()
        self._clear_reposition_state()

        total_sz = 0
        has_media = False
        for p in clean_paths:
            try:
                sfx = p.suffix.lower()
                if sfx in (
                    ".mp4", ".mov", ".mkv", ".webm", ".avi", ".flv",
                    ".mp3", ".m4a", ".ogg", ".opus", ".wav", ".flac",
                ):
                    has_media = True
                if p.exists() and p.is_file():
                    total_sz += p.stat().st_size
            except Exception:
                pass

        if len(clean_paths) == 1:
            ext = clean_paths[0].suffix.lstrip(".").upper() or "FILE"
            file_label = f"1 × {ext}"
        else:
            file_label = f"{len(clean_paths)} files"

        self._file_selection_mode = True
        self._pending_selection_paths = clean_paths
        self._selection_press_pos = None
        self._hover_file_label = file_label
        self._drag_active = True
        self._hover_count = len(clean_paths)
        self._hover_file_size = total_sz if total_sz > 0 else None
        self._modifier_action = None
        self._hovered_segment_index = None
        self._hovered_branch_index = None
        self._hovered_action_index = None
        self._center_cancel_hovered = False
        self._center_cancel_weight = 0.0
        self._branch_open = False
        self._branch_anim.stop()
        self._branch_progress = 0.0
        self._action_anim.stop()
        self._action_progress = 0.0
        self._action_hover_weights = [0.0] * len(self._action_wings)
        self.set_file_category("media" if has_media else "image")

        self._state = DonutState.HOVER_READY
        self._scale_target = 1.08

        if not self._embedded:
            if anchor_global_pos is not None:
                wx, wy, ox, oy = self._layout_for_screen_center(
                    float(anchor_global_pos.x()),
                    float(anchor_global_pos.y()),
                )
                self._pos_x = wx
                self._pos_y = wy
                self._core_offset_x = ox
                self._core_offset_y = oy
                self.move(int(round(wx)), int(round(wy)))
            else:
                self._core_offset_x = 0.0
                self._core_offset_y = 0.0
                self._snap_to_cursor(initial=True)

        self.expand_radial_ring()
        self._refresh_hover_labels()
        self._update_hit_mask(force=True)
        if not was_visible:
            self._scale_current = 0.72
            self.show()
            self.raise_()
            self._start_appear_animation()
        else:
            self._set_overlay_opacity(1.0)
            self.raise_()

        self._last_tick_time = time.monotonic()
        if not self._anim_timer.isActive():
            self._anim_timer.start()
        self.update()
        if not was_visible:
            self.visibility_changed.emit(True)
        return True

    def set_compressing(self, progress: int = 0, label: Optional[str] = None) -> None:
        """Transition donut into compressing progress ring state."""
        was_visible = (
            self.isVisible() and not self._waiting_for_drag and self._state != DonutState.IDLE
        )
        self._dismissing = False
        self._waiting_for_drag = False
        self._painter_appear_fade = False
        self._empty_drag_timer.stop()
        self._dismiss_anim.stop()
        self._appear_anim.stop()
        self._set_overlay_opacity(1.0)
        self._hide_timer.stop()
        self._drag_active = False
        self._awaiting_custom_input = False
        self._file_selection_mode = False
        self._pending_selection_paths = []
        self._selection_press_pos = None
        self._hover_file_label = None
        self._hovered_segment_index = None
        self._hovered_branch_index = None
        self._hovered_action_index = None
        self._center_cancel_hovered = False
        self._center_cancel_weight = 0.0
        self._set_branch_open(False)
        if self._radial_progress > 0.0:
            self._animate_radial(False)
        if self._action_progress > 0.0:
            self._animate_action_wings(False)
        self._state = DonutState.COMPRESSING
        self._progress = max(0.0, min(100.0, float(progress)))
        self._status_title = f"{int(round(self._progress))}%"
        self._status_subtitle = label or "Smolifying"
        self._scale_target = 1.02
        if not was_visible:
            if self._manual_pinned and self._placed_pos is not None:
                half = self.width() / 2.0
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
        """Display final success, warning, or error state and auto-hide (or return if pinned)."""
        was_visible = (
            self.isVisible() and not self._waiting_for_drag and self._state != DonutState.IDLE
        )
        self._dismissing = False
        self._waiting_for_drag = False
        self._painter_appear_fade = False
        self._empty_drag_timer.stop()
        self._dismiss_anim.stop()
        self._appear_anim.stop()
        self._set_overlay_opacity(1.0)
        self._state = state
        self._drag_active = False
        self._awaiting_custom_input = False
        self._file_selection_mode = False
        self._pending_selection_paths = []
        self._selection_press_pos = None
        self._hover_file_label = None
        self._hovered_segment_index = None
        self._hovered_branch_index = None
        self._hovered_action_index = None
        self._center_cancel_hovered = False
        self._center_cancel_weight = 0.0
        self._branch_open = False
        self._radial_anim.stop()
        self._branch_anim.stop()
        self._action_anim.stop()
        self._radial_progress = 0.0
        self._branch_progress = 0.0
        self._action_progress = 0.0
        self._status_title = title
        self._status_subtitle = subtitle
        self._scale_target = 1.06 if state == DonutState.SUCCESS else 1.0
        if not was_visible:
            if self._manual_pinned and self._placed_pos is not None:
                half = self.width() / 2.0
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
        was_visible = (
            (self.isVisible() and not self._waiting_for_drag)
            or self._state != DonutState.IDLE
        )
        self._dismissing = False
        self._waiting_for_drag = False
        self._painter_appear_fade = False
        self._empty_drag_timer.stop()
        self._hide_timer.stop()
        self._appear_anim.stop()
        self._dismiss_anim.stop()
        self._radial_anim.stop()
        self._branch_anim.stop()
        self._action_anim.stop()
        self._anim_timer.stop()
        if self._custom_dialog is not None:
            dlg = self._custom_dialog
            self._custom_dialog = None
            try:
                dlg.reject()
                dlg.deleteLater()
            except Exception:
                pass
        self._pending_custom_paths = []
        self._pending_selection_paths = []
        self._file_selection_mode = False
        self._selection_press_pos = None
        self._hover_file_label = None
        self._awaiting_custom_input = False
        self._state = DonutState.IDLE
        self._manual_pinned = False
        self._drag_active = False
        self._clear_core_drag_state()
        self._clear_reposition_state()
        self._hover_count = 0
        self._progress = 0.0
        self._radial_progress = 0.0
        self._branch_progress = 0.0
        self._action_progress = 0.0
        self._branch_open = False
        self._hovered_segment_index = None
        self._hovered_branch_index = None
        self._hovered_action_index = None
        self._center_cancel_hovered = False
        self._center_cancel_weight = 0.0
        self._segment_hover_weights = [0.0] * len(self._segments)
        self._branch_hover_weights = [0.0] * len(self._branch_segments)
        self._action_hover_weights = [0.0] * len(self._action_wings)
        self._status_title = "SMOL"
        self._status_subtitle = "Drop file"
        self._pos_x = None
        self._pos_y = None
        self._core_offset_x = 0.0
        self._core_offset_y = 0.0
        self._last_mask_signature = None
        if not self._embedded:
            self.clearMask()
        self._set_overlay_opacity(1.0)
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
        return dist < self._radial_inner_hit_px()

    def _is_in_core_hit(self, pos: QPoint) -> bool:
        cx, cy = self._core_center()
        return math.hypot(float(pos.x()) - cx, float(pos.y()) - cy) <= (
            self._core_mask_radius_px() + 4.0 * self._size_scale
        )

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
        if self._simulated_rooms is not None:
            return self._simulated_rooms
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

        s = self._size_scale
        room_l, room_r, room_t, room_b = self._available_directional_rooms()
        min_room = min(room_l, room_r, room_t, room_b)
        is_free = min_room >= 126.0 * s

        inner_base = (self._CORE_RADIUS + self._CORE_THICKNESS * 0.55 + 8.0) * s
        p = min(1.08, self._radial_progress) if self._radial_progress > 0.0 else 1.0

        primaries: List[_PetalGeometry] = []
        open_start = 0.0
        open_span = 360.0

        if is_free:
            count = len(self._segments)
            step_deg = 360.0 / float(count)
            gap_deg = 5.0
            arc_span = max(10.0, step_deg - gap_deg)
            r_out = inner_base + (54.0 * s) * p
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
            open_start, _, open_span = self._largest_open_arc(118.0 * s, room_l, room_r, room_t, room_b)
            if open_span < 95.0:
                open_start, _, open_span = self._largest_open_arc(102.0 * s, room_l, room_r, room_t, room_b)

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
                target_out = min(124.0 * s, max(106.0 * s, min_arc_r - 8.0 * s))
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
                tier1_in = inner_base - 1.0 * s
                tier1_out_full = min(104.0 * s, max(92.0 * s, (min_arc_r - 10.0 * s) * 0.60))
                tier2_in_full = tier1_out_full + 5.0 * s
                tier2_out_full = min(160.0 * s, max(tier2_in_full + 36.0 * s, min_arc_r - 12.0 * s))

                tier1_out = tier1_in + (tier1_out_full - tier1_in) * p
                tier2_in = tier1_out + 5.0 * s * p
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
            sub_r_in = parent_geom.r_out + 7.0 * s * b
            sub_r_out_target = sub_r_in + 56.0 * s * b

            # Center branch around parent petal, nudging away from nearby walls if needed
            desired_mid = parent_geom.mid_cw_deg
            half_fan = self._BRANCH_FAN_SPAN_DEG / 2.0
            if not is_free:
                # Clamp branch mid angle inside the open arc
                rel_mid = (desired_mid - open_start) % 360.0
                min_rel = min(open_span * 0.45, half_fan + 2.0)
                max_rel = max(open_span * 0.55, open_span - half_fan - 2.0)
                clamped_rel = max(min_rel, min(max_rel, rel_mid))
                desired_mid = (open_start + clamped_rel) % 360.0
                avail_branch_r = self._max_ray_distance(desired_mid, room_l, room_r, room_t, room_b) - 8.0 * s
                if avail_branch_r > sub_r_in + 26.0 * s:
                    sub_r_out_target = min(sub_r_out_target, avail_branch_r)
            else:
                # Even if primary petals fit freely, check if branch reaches a nearby wall
                min_branch_room = min(
                    self._max_ray_distance((desired_mid + off) % 360.0, room_l, room_r, room_t, room_b)
                    for off in (-half_fan * 0.75, 0.0, half_fan * 0.75)
                )
                if min_branch_room < sub_r_in + 62.0 * s:
                    b_start, _, b_span = self._largest_open_arc(
                        sub_r_in + 54.0 * s, room_l, room_r, room_t, room_b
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
                edit_in = sub_r_out_target + 4.0 * s * b
                edit_out = edit_in + 36.0 * s * b
                avail_edit_r = self._max_ray_distance(
                    (b1_start + sub_span / 2.0) % 360.0, room_l, room_r, room_t, room_b
                ) - 6.0 * s
                if avail_edit_r >= edit_in + 22.0 * s:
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

    def _compute_action_wing_geometries(self) -> Tuple[List[_ActionWingGeometry], bool, float]:
        """Compute compact icon-only radial action wing geometries with edge/sponge adaptation."""
        if not self._action_wings:
            return [], True, 0.0

        s = self._size_scale
        room_l, room_r, room_t, room_b = self._available_directional_rooms()
        min_room = min(room_l, room_r, room_t, room_b)
        is_free = min_room >= 106.0 * s

        inner_base = (self._CORE_RADIUS + self._CORE_THICKNESS * 0.55 + 8.0) * s
        a = min(1.08, self._action_progress) if self._action_progress > 0.0 else 1.0
        count = len(self._action_wings)
        wings: List[_ActionWingGeometry] = []
        full_r_out = inner_base + self._ACTION_WING_THICKNESS * s

        if is_free:
            step_deg = 360.0 / float(count)
            gap_deg = 22.0
            arc_span = max(18.0, step_deg - gap_deg)
            r_out = inner_base + (self._ACTION_WING_THICKNESS * s) * a
            for idx, wing in enumerate(self._action_wings):
                start_cw = (idx * step_deg - (arc_span / 2.0)) % 360.0
                wings.append(
                    _ActionWingGeometry(
                        index=idx,
                        wing=wing,
                        start_cw_deg=start_cw,
                        span_deg=arc_span,
                        r_in=inner_base,
                        r_out=r_out,
                    )
                )
        else:
            open_start, _, open_span = self._largest_open_arc(100.0 * s, room_l, room_r, room_t, room_b)
            if open_span < 80.0:
                open_start, _, open_span = self._largest_open_arc(86.0 * s, room_l, room_r, room_t, room_b)

            step_deg = open_span / float(count)
            gap_deg = min(10.0, max(3.0, step_deg * 0.14))
            arc_span = max(16.0, step_deg - gap_deg)
            min_arc_r = min(
                self._max_ray_distance(open_start + (i + 0.5) * step_deg, room_l, room_r, room_t, room_b)
                for i in range(count)
            )
            full_r_out = min(
                inner_base + 42.0 * s,
                max(inner_base + 28.0 * s, min_arc_r - 8.0 * s),
            )
            r_out = inner_base + (full_r_out - inner_base) * a
            for idx, wing in enumerate(self._action_wings):
                start_cw = (open_start + idx * step_deg + (gap_deg / 2.0)) % 360.0
                wings.append(
                    _ActionWingGeometry(
                        index=idx,
                        wing=wing,
                        start_cw_deg=start_cw,
                        span_deg=arc_span,
                        r_in=inner_base,
                        r_out=r_out,
                    )
                )

        return wings, is_free, full_r_out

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
        if self._embedded:
            return
        if self._state == DonutState.IDLE:
            if self._waiting_for_drag:
                catcher_r = int(math.ceil(max(self._core_mask_radius_px(), 120.0 * self._size_scale)))
                cx, cy = self._core_center()
                sig = (
                    "waiting",
                    round(self._size_scale, 2),
                    int(round(cx)),
                    int(round(cy)),
                    catcher_r,
                )
                if not force and sig == self._last_mask_signature:
                    return
                self._last_mask_signature = sig
                self.setMask(
                    QRegion(
                        int(round(cx - catcher_r)),
                        int(round(cy - catcher_r)),
                        catcher_r * 2,
                        catcher_r * 2,
                        QRegion.Ellipse,
                    )
                )
                return
            if self._last_mask_signature is not None or force:
                self._last_mask_signature = None
                self.clearMask()
            return

        s = self._size_scale
        cx, cy = self._core_center()
        expanded_size = (
            self._state in (DonutState.SUMMONED, DonutState.HOVER_READY)
            and (self._drag_active or self._radial_progress > 0.03 or self._branch_open)
        )
        expanded_actions = (
            self._state in (DonutState.SUMMONED, DonutState.HOVER_READY)
            and (self._action_drag_active or self._action_progress > 0.03)
        )
        sig = (
            round(s, 2),
            int(round(cx)),
            int(round(cy)),
            expanded_size,
            expanded_actions,
            round(self._radial_progress, 1),
            self._branch_open,
            round(self._branch_progress, 1),
            round(self._action_progress, 1),
            self._custom_configured,
        )
        if not force and sig == self._last_mask_signature:
            return
        self._last_mask_signature = sig

        core_r = int(math.ceil(self._core_mask_radius_px()))
        region = QRegion(
            int(round(cx - core_r)),
            int(round(cy - core_r)),
            core_r * 2,
            core_r * 2,
            QRegion.Ellipse,
        )
        if expanded_size:
            primaries, branches, _ = self._compute_petal_geometries()
            for geom in primaries:
                poly = self._sector_polygon(
                    cx,
                    cy,
                    max(44.0 * s, geom.r_in - 8.0 * s),
                    geom.r_out + 12.0 * s,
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
                        max(44.0 * s, b_geom.r_in - 10.0 * s),
                        b_geom.r_out + 12.0 * s,
                        b_geom.start_cw_deg,
                        b_geom.span_deg,
                        pad_deg=4.0,
                    )
                    region = region.united(QRegion(poly.toPolygon()))
        if expanded_actions:
            wings, _, _ = self._compute_action_wing_geometries()
            for w_geom in wings:
                poly = self._sector_polygon(
                    cx,
                    cy,
                    max(44.0 * s, w_geom.r_in - 8.0 * s),
                    w_geom.r_out + 12.0 * s,
                    w_geom.start_cw_deg,
                    w_geom.span_deg,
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
        s = self._size_scale
        cx, cy = self._core_center()
        dx = float(x) - cx
        dy = float(y) - cy
        dist = math.hypot(dx, dy)
        inner_hit = self._radial_inner_hit_px()
        if dist < inner_hit:
            return None

        angle_deg = (math.degrees(math.atan2(dy, dx)) + 90.0) % 360.0
        primaries, _, _ = self._compute_petal_geometries()
        expanding = (
            self._file_selection_mode
            or (
                self._radial_anim.state() == QPropertyAnimation.Running
                and self._radial_anim.endValue() == 1.0
            )
        )
        full_outer_reach = (self._CORE_RADIUS + self._CORE_THICKNESS * 0.55 + 62.0) * s
        for geom in primaries:
            # Allow slightly forgiving hit envelope around painted primary petals
            r_min = max(inner_hit, geom.r_in - 4.0 * s)
            r_max = max(geom.r_out + 14.0 * s, full_outer_reach + 14.0 * s if expanding else 0.0)
            if r_min <= dist <= r_max:
                delta = ((angle_deg - geom.mid_cw_deg + 180.0) % 360.0) - 180.0
                if abs(delta) <= (geom.span_deg / 2.0) + 3.0:
                    return geom.index
        return None

    def branch_segment_at_point(self, x: float, y: float) -> Optional[int]:
        """Return index of fanned-out branch petal at local (x, y), or None."""
        if not (self._branch_open or self._branch_progress > 0.12):
            return None
        s = self._size_scale
        cx, cy = self._core_center()
        dx = float(x) - cx
        dy = float(y) - cy
        dist = math.hypot(dx, dy)
        angle_deg = (math.degrees(math.atan2(dy, dx)) + 90.0) % 360.0

        _, branches, _ = self._compute_petal_geometries()
        for b_geom in branches:
            r_min = b_geom.r_in - 4.0 * s
            r_max = b_geom.r_out + 12.0 * s
            if r_min <= dist <= r_max:
                delta = ((angle_deg - b_geom.mid_cw_deg + 180.0) % 360.0) - 180.0
                if abs(delta) <= (b_geom.span_deg / 2.0) + 3.0:
                    return b_geom.index
        return None

    def action_wing_at_point(self, x: float, y: float) -> Optional[int]:
        """Return index of compact radial action wing at local coordinates (x, y), or None."""
        if not self._action_wings:
            return None
        s = self._size_scale
        cx, cy = self._core_center()
        dx = float(x) - cx
        dy = float(y) - cy
        dist = math.hypot(dx, dy)
        inner_hit = self._radial_inner_hit_px() - 2.0 * s
        if dist < inner_hit:
            return None

        angle_deg = (math.degrees(math.atan2(dy, dx)) + 90.0) % 360.0
        wings, _, _ = self._compute_action_wing_geometries()
        for w_geom in wings:
            r_min = max(inner_hit, w_geom.r_in - 6.0 * s)
            r_max = w_geom.r_out + 14.0 * s
            if r_min <= dist <= r_max:
                delta = ((angle_deg - w_geom.mid_cw_deg + 180.0) % 360.0) - 180.0
                if abs(delta) <= (w_geom.span_deg / 2.0) + 4.0:
                    return w_geom.index
        return None

    def select_action_wing_at(self, x: float, y: float) -> Optional[ActionWing]:
        """Update hovered radial action wing and reveal its label in the donut center."""
        idx = self.action_wing_at_point(x, y)
        changed = idx != self._hovered_action_index
        self._hovered_action_index = idx
        if idx is not None and 0 <= idx < len(self._action_wings):
            wing = self._action_wings[idx]
            self._status_title = wing.label
            self._status_subtitle = wing.subtitle
        else:
            self._status_title = "Actions"
            self._status_subtitle = "Drag past to move"
        if changed:
            self.update()
        return self.hovered_action_wing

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
                self._play_snap_sound()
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
            if idx is not None:
                self._play_snap_sound()
            self._refresh_hover_labels()
            self.update()
        return self.hovered_segment

    def _refresh_hover_labels(self) -> None:
        seg = self.hovered_segment
        if self._file_selection_mode:
            if seg is not None:
                self._status_title = seg.label
                if seg.is_custom and (seg.force_prompt or not self._custom_configured):
                    self._status_subtitle = "Click → Set size…"
                elif seg.has_branch:
                    self._status_subtitle = "Choose"
                elif self._hover_file_size is not None and seg.target_bytes is not None:
                    if seg.target_bytes < self._hover_file_size:
                        pct = int(round((1.0 - seg.target_bytes / float(self._hover_file_size)) * 100))
                        self._status_subtitle = f"Click → {seg.label} (-{pct}%)"
                    else:
                        self._status_subtitle = f"Click → {seg.label}"
                else:
                    self._status_subtitle = f"Click → {seg.label}"
            elif self._center_cancel_hovered:
                self._status_title = "Cancel"
                self._status_subtitle = "Click / Esc"
            else:
                self._status_title = self._hover_file_label or (
                    f"{self._hover_count} file" if self._hover_count == 1 else f"{self._hover_count} files"
                )
                self._status_subtitle = "Click target\nEsc to close"
            return

        if seg is not None:
            self._status_title = seg.label
            if seg.is_custom and (seg.force_prompt or not self._custom_configured):
                self._status_subtitle = "Set size…"
            elif self._hover_file_size is not None and seg.target_bytes is not None:
                if seg.target_bytes < self._hover_file_size:
                    pct = int(round((1.0 - seg.target_bytes / float(self._hover_file_size)) * 100))
                    self._status_subtitle = f"{_format_target_label(self._hover_file_size)} → {seg.label} (-{pct}%)"
                else:
                    self._status_subtitle = f"{_format_target_label(self._hover_file_size)} (already smaller)"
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

        if getattr(self, "_modifier_action", None) == "clipboard":
            self._status_subtitle = f"{self._status_subtitle} · 📋 Clipboard"
        elif getattr(self, "_modifier_action", None) == "replace":
            self._status_subtitle = f"{self._status_subtitle} · ♻ Replace"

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
            if self._embedded:
                g_top_left = self.mapToGlobal(QPoint(0, 0))
                wx = float(g_top_left.x())
                wy = float(g_top_left.y())
            else:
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

        dlg.open()
        dlg.raise_()
        dlg.activateWindow()
        dlg.value_spin.setFocus()
        dlg.value_spin.selectAll()

        def _on_custom_dialog_finished(result: int) -> None:
            if self._custom_dialog is not dlg:
                try:
                    dlg.deleteLater()
                except Exception:
                    pass
                return
            self._custom_dialog = None
            self._awaiting_custom_input = False
            accepted = result == QDialog.Accepted
            val = dlg.selected_value()
            unit = dlg.selected_unit()
            try:
                dlg.deleteLater()
            except Exception:
                pass
            if accepted:
                self.apply_custom_target_input(
                    val,
                    unit,
                    paths=pending_paths,
                )
            elif pending_paths:
                if self._manual_pinned:
                    self._cancel_drag_keeping_summoned()
                else:
                    self.hide_overlay()

        dlg.finished.connect(_on_custom_dialog_finished)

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
        if self._waiting_for_drag:
            event.ignore()
            return
        if self._repositioning:
            gpos = event.globalPos()
            self._move_for_reposition(gpos.x(), gpos.y())
            event.accept()
            return

        if (
            self._core_drag_pressing
            and not self._drag_active
            and self._state in (DonutState.SUMMONED, DonutState.HOVER_READY)
        ):
            self._update_core_drag_at_global_pos(event.globalPos())
            event.accept()
            return

        # Never expand radial target options on casual cursor hover; only respond when
        # a file drag session is actively in progress.
        if self._state in (DonutState.SUMMONED, DonutState.HOVER_READY):
            if self._file_selection_mode:
                pos = event.pos()
                if self._radial_progress < 0.05:
                    self.expand_radial_ring()
                self.select_segment_at(pos.x(), pos.y())
            elif self._drag_active:
                pos = event.pos()
                cx, cy = self._core_center()
                dist = math.hypot(pos.x() - cx, pos.y() - cy)
                inner_hit = self._radial_inner_hit_px()
                if dist >= inner_hit and self._radial_progress < 0.05:
                    self.expand_radial_ring()
                if self._radial_progress > 0.1 or dist >= inner_hit:
                    self.select_segment_at(pos.x(), pos.y())
            elif self._radial_progress > 0.0 or self._branch_open or self._hovered_segment_index is not None:
                self.collapse_radial_ring()
                self._status_title = "SMOL"
                self._status_subtitle = "Drop file"
                self.update()
        super().mouseMoveEvent(event)

    def _clear_core_drag_state(self) -> None:
        self._core_drag_pressing = False
        self._core_drag_press_pos = None
        self._core_drag_mouse_confirmed_down = False
        self._action_drag_active = False
        self._hovered_action_index = None
        self._action_hover_weights = [0.0] * len(self._action_wings)
        if QWidget.mouseGrabber() is self and not self._repositioning:
            self.releaseMouse()

    def _clear_reposition_state(self) -> None:
        self._repositioning = False
        self._reposition_center_offset = None
        self._reposition_offset_fx = 0.0
        self._reposition_offset_fy = 0.0
        self._reposition_ease_to_center = False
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
        allowing the donut core itself to sit within _core_edge_margin_px() of any
        screen edge or corner.
        """
        canvas_px = float(self.width())
        half = canvas_px / 2.0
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

        margin = self._core_edge_margin_px()
        clamped_gx = max(g_left + margin, min(g_right - margin, gx))
        clamped_gy = max(g_top + margin, min(g_bottom - margin, gy))

        max_wx = max(g_left, g_right - canvas_px)
        max_wy = max(g_top, g_bottom - canvas_px)
        wx = max(g_left, min(max_wx, clamped_gx - half))
        wy = max(g_top, min(max_wy, clamped_gy - half))

        ox = clamped_gx - (wx + half)
        oy = clamped_gy - (wy + half)
        return wx, wy, ox, oy

    def _move_for_reposition(self, global_x: int, global_y: int) -> None:
        """Move the donut to follow the pointer smoothly, including near screen edges."""
        if self._reposition_ease_to_center:
            ox_off = self._reposition_offset_fx
            oy_off = self._reposition_offset_fy
        else:
            offset = self._reposition_center_offset or QPoint(0, 0)
            ox_off = float(offset.x())
            oy_off = float(offset.y())
        target_gx = float(global_x) - ox_off
        target_gy = float(global_y) - oy_off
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
        self._clear_core_drag_state()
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
        # Generous human-paced two-click timing window & spatial buffer so normal
        # human clicks and tap-pause-hold gestures reliably start dragging on click 2.
        press_interval_s = max(2.2, (QApplication.doubleClickInterval() * 4.5) / 1000.0)
        within_press = (now - self._last_left_press_time) <= press_interval_s
        within_release = False
        if self._last_left_release_time is not None:
            release_interval_s = max(1.8, (QApplication.doubleClickInterval() * 4.0) / 1000.0)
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
        move_tol = max(110.0, self._core_mask_radius_px() * 2.0)
        return min(d_press, d_release) <= move_tol or self._is_in_core_hit(event.pos())

    def _compute_center_offset(self, global_pos: QPoint) -> QPoint:
        cx, cy = self._core_center()
        top_left = self.frameGeometry().topLeft()
        core_global = QPoint(
            int(round(top_left.x() + cx)),
            int(round(top_left.y() + cy)),
        )
        return global_pos - core_global

    def _begin_reposition(self, event, ease_to_center: bool = False) -> None:
        self._clear_core_drag_state()
        self.collapse_action_wings()
        self._repositioning = True
        offset = self._compute_center_offset(event.globalPos())
        self._reposition_center_offset = offset
        self._reposition_offset_fx = float(offset.x())
        self._reposition_offset_fy = float(offset.y())
        self._reposition_ease_to_center = ease_to_center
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

    def _begin_reposition_from_drag(self, global_pos: QPoint) -> None:
        """Transition smoothly from action-wing drag into repositioning on the same gesture."""
        self._clear_core_drag_state()
        self.collapse_action_wings()
        self._repositioning = True
        offset = self._compute_center_offset(global_pos)
        self._reposition_center_offset = offset
        self._reposition_offset_fx = float(offset.x())
        self._reposition_offset_fy = float(offset.y())
        self._reposition_ease_to_center = True
        self._reposition_mouse_confirmed_down = self._is_dragging_with_mouse()
        self._last_left_press_time = None
        self._last_left_release_time = None
        self._last_left_press_pos = None
        self._last_left_release_pos = None
        self._manual_pinned = True
        self._status_title = "Move"
        self._status_subtitle = "Release to place"
        self.setCursor(Qt.ClosedHandCursor)
        self._move_for_reposition(global_pos.x(), global_pos.y())

    def _update_core_drag_at_global_pos(self, global_pos: QPoint) -> None:
        """Update compact action wings or hand off to repositioning when dragged past wings."""
        if not self._core_drag_pressing or self._core_drag_press_pos is None:
            return
        drag_dist = math.hypot(
            float(global_pos.x() - self._core_drag_press_pos.x()),
            float(global_pos.y() - self._core_drag_press_pos.y()),
        )
        if not self._action_drag_active:
            if drag_dist < self._ACTION_DRAG_START_PX:
                return
            self._action_drag_active = True
            self._status_title = "Actions"
            self._status_subtitle = "Drag past to move"
            self.expand_action_wings()

        top_left = self.frameGeometry().topLeft()
        lx = float(global_pos.x() - top_left.x())
        ly = float(global_pos.y() - top_left.y())
        cx, cy = self._core_center()
        dist = math.hypot(lx - cx, ly - cy)
        _, _, full_wing_r = self._compute_action_wing_geometries()
        handoff_dist = max(self._action_reposition_handoff_px(), full_wing_r + self._ACTION_REPOSITION_PAD * self._size_scale)

        if dist > handoff_dist:
            self._begin_reposition_from_drag(global_pos)
            return

        self.select_action_wing_at(lx, ly)

    def _execute_action_wing(self, wing: ActionWing) -> None:
        if wing.key == "hide":
            self.hide_overlay()
        elif wing.key == "settings":
            self._status_title = "SMOL"
            self._status_subtitle = "Drop file"
            self.update()
            self.settings_requested.emit()
        elif wing.key == "quit":
            self.quit_requested.emit()

    def _finish_core_drag(self, global_pos: Optional[QPoint] = None) -> None:
        """Finish core drag: run selected action wing, or record 1st click if no drag occurred."""
        was_action_active = self._action_drag_active
        chosen: Optional[ActionWing] = None
        if was_action_active:
            if global_pos is not None:
                top_left = self.frameGeometry().topLeft()
                chosen = self.select_action_wing_at(
                    float(global_pos.x() - top_left.x()),
                    float(global_pos.y() - top_left.y()),
                )
            else:
                chosen = self.hovered_action_wing

        self._clear_core_drag_state()
        self.collapse_action_wings()

        if was_action_active:
            self._last_left_press_time = None
            self._last_left_release_time = None
            self._last_left_press_pos = None
            self._last_left_release_pos = None
            if chosen is not None:
                self._execute_action_wing(chosen)
                return
            self._status_title = "SMOL"
            self._status_subtitle = "Drop file"
            self.update()
            return

        if self._last_left_press_time is not None:
            self._last_left_release_time = time.monotonic()
            self._last_left_release_pos = global_pos or QCursor.pos()

    def mouseDoubleClickEvent(self, event) -> None:
        if self._waiting_for_drag:
            event.ignore()
            return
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
        if self._waiting_for_drag:
            self.hide_overlay()
            event.ignore()
            return
        if self._repositioning and event.button() == Qt.LeftButton:
            if self._reposition_center_offset is None:
                offset = self._compute_center_offset(event.globalPos())
                self._reposition_center_offset = offset
                self._reposition_offset_fx = float(offset.x())
                self._reposition_offset_fy = float(offset.y())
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
            self._core_drag_pressing = True
            self._core_drag_press_pos = event.globalPos()
            self._core_drag_mouse_confirmed_down = False
            self._action_drag_active = False
            self._hovered_action_index = None
            event.accept()
            return

        if self._file_selection_mode and event.button() == Qt.LeftButton and self._state in (
            DonutState.SUMMONED,
            DonutState.HOVER_READY,
        ):
            self._selection_press_pos = event.pos()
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

    def _submit_file_selection_at(self, pos: QPoint, modifiers: Qt.KeyboardModifiers = Qt.NoModifier) -> None:
        """Handle clicking a radial petal or center cancel during Choose Files selection."""
        if not self._file_selection_mode:
            return
        if self.is_center_cancel_at(pos.x(), pos.y()):
            self.cancel_and_dismiss()
            return

        chosen_seg = self.select_segment_at(pos.x(), pos.y())
        if chosen_seg is None:
            return
        if chosen_seg.has_branch and self._hovered_branch_index is None:
            self._set_branch_open(True)
            self._refresh_hover_labels()
            self.update()
            return

        paths = list(self._pending_selection_paths)
        self._file_selection_mode = False
        self._pending_selection_paths = []
        self._selection_press_pos = None
        self._hover_file_label = None
        self._drag_active = False

        if not paths:
            self.hide_overlay()
            return

        if chosen_seg.is_custom and (chosen_seg.force_prompt or not self._custom_configured):
            self._pending_custom_paths = paths
            self._awaiting_custom_input = True
            self.custom_prompt_started.emit()
            self.collapse_radial_ring()
            self._status_title = "Custom"
            self._status_subtitle = "Enter size"
            self.update()
            QTimer.singleShot(0, self._prompt_custom_target_for_drop)
            return

        copy_clipboard = bool(modifiers & Qt.ShiftModifier)
        replace_original = bool(modifiers & Qt.AltModifier)
        drop_override = chosen_seg.to_drop_override()
        drop_override.copy_to_clipboard = copy_clipboard
        drop_override.replace_original = replace_original

        self.set_compressing(5, chosen_seg.label)
        self.files_dropped_with_override.emit(paths, drop_override)
        self.files_dropped.emit(paths)

    def mouseReleaseEvent(self, event) -> None:
        if self._waiting_for_drag:
            event.ignore()
            return
        if self._file_selection_mode and event.button() == Qt.LeftButton and self._state in (
            DonutState.SUMMONED,
            DonutState.HOVER_READY,
        ):
            self._selection_press_pos = None
            mods = (
                event.modifiers()
                if hasattr(event, "modifiers")
                else QApplication.keyboardModifiers()
            )
            self._submit_file_selection_at(event.pos(), mods)
            event.accept()
            return
        if self._repositioning and event.button() == Qt.LeftButton:
            self._finish_reposition()
            event.accept()
            return
        if (
            event.button() == Qt.LeftButton
            and not self._drag_active
            and (self._core_drag_pressing or self._action_drag_active or self._last_left_press_time is not None)
        ):
            self._finish_core_drag(event.globalPos())
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event) -> None:
        if self._repositioning or self._core_drag_pressing or self._action_drag_active:
            super().leaveEvent(event)
            return
        if self._file_selection_mode and self._state in (DonutState.SUMMONED, DonutState.HOVER_READY):
            self._hovered_segment_index = None
            self._hovered_branch_index = None
            self._center_cancel_hovered = False
            self._set_branch_open(False)
            self._refresh_hover_labels()
            self.update()
            super().leaveEvent(event)
            return
        if self._state in (DonutState.SUMMONED, DonutState.HOVER_READY, DonutState.UNSUPPORTED):
            if self._radial_progress > 0.0 or self._branch_open or self._hovered_segment_index is not None:
                self.collapse_radial_ring()
            if not self._drag_active:
                if self._state in (DonutState.HOVER_READY, DonutState.UNSUPPORTED):
                    self._state = DonutState.SUMMONED
                    self._scale_target = 1.0
                self._status_title = "SMOL"
                self._status_subtitle = "Drop file"
            self.update()
        super().leaveEvent(event)

    def _enter_unsupported_hover(self, count: int) -> None:
        self._drag_active = False
        self._hover_count = count
        self._hovered_segment_index = None
        self._hovered_branch_index = None
        self._center_cancel_hovered = False
        self._center_cancel_weight = 0.0
        self._state = DonutState.UNSUPPORTED
        self._scale_target = 0.96
        self.collapse_radial_ring()
        self._status_title = "Unsupported format"
        self._status_subtitle = ""
        self._update_hit_mask(force=True)
        self.update()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        paths = self._extract_local_paths(event.mimeData())
        if not paths:
            event.ignore()
            return

        revealed_from_wait = self._waiting_for_drag
        if revealed_from_wait:
            self._empty_drag_timer.stop()
            self._waiting_for_drag = False
            self._scale_current = 0.72
            self._last_tick_time = time.monotonic()
            if not self._anim_timer.isActive():
                self._anim_timer.start()

        self._dismissing = False
        self._dismiss_anim.stop()
        self._set_overlay_opacity(1.0)
        self._hide_timer.stop()
        self._clear_core_drag_state()
        self._clear_reposition_state()
        self._action_anim.stop()
        self._action_progress = 0.0

        if not any(is_supported_drop_path(p) for p in paths):
            self._enter_unsupported_hover(len(paths))
            if revealed_from_wait:
                self._start_appear_animation(painter_only=True)
                self.visibility_changed.emit(True)
            event.acceptProposedAction()
            return

        # Adaptive contextual petal presets & dynamic reduction sizing
        total_sz = 0
        has_media = False
        for p in paths:
            try:
                sfx = p.suffix.lower()
                if sfx in (
                    ".mp4", ".mov", ".mkv", ".webm", ".avi", ".flv",
                    ".mp3", ".m4a", ".ogg", ".opus", ".wav", ".flac",
                ):
                    has_media = True
                if p.exists() and p.is_file():
                    total_sz += p.stat().st_size
            except Exception:
                pass
        self.set_file_category("media" if has_media else "image")
        self._hover_file_size = total_sz if total_sz > 0 else None

        self._drag_active = True
        self._hover_count = len(paths)
        self._state = DonutState.HOVER_READY
        self._scale_target = 1.08
        self.expand_radial_ring()
        self._update_hit_mask(force=True)
        pos = event.pos()
        self.select_segment_at(pos.x(), pos.y())
        self._refresh_hover_labels()
        if revealed_from_wait:
            self._start_appear_animation(painter_only=True)
            self.visibility_changed.emit(True)
        event.acceptProposedAction()
        self.update()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        paths = self._extract_local_paths(event.mimeData())
        if not paths:
            event.ignore()
            return
        if not any(is_supported_drop_path(p) for p in paths):
            if self._state != DonutState.UNSUPPORTED:
                self._enter_unsupported_hover(len(paths))
            event.acceptProposedAction()
            return

        mods = (
            event.keyboardModifiers()
            if hasattr(event, "keyboardModifiers")
            else QApplication.keyboardModifiers()
        )
        if bool(mods & Qt.ShiftModifier):
            self._modifier_action = "clipboard"
        elif bool(mods & Qt.AltModifier):
            self._modifier_action = "replace"
        else:
            self._modifier_action = None

        self._state = DonutState.HOVER_READY
        self._scale_target = 1.08
        self._drag_active = True
        if self._radial_progress < 0.05:
            self.expand_radial_ring()
        pos = event.pos()
        self.select_segment_at(pos.x(), pos.y())
        self._refresh_hover_labels()
        event.acceptProposedAction()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self._drag_active = False
        self._hover_file_size = None
        self._modifier_action = None
        self._center_cancel_hovered = False
        self._center_cancel_weight = 0.0
        self.collapse_radial_ring()
        self.set_file_category(None)
        if self._state in (DonutState.HOVER_READY, DonutState.UNSUPPORTED):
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

        if not any(is_supported_drop_path(p) for p in paths):
            event.acceptProposedAction()
            self.show_outcome(
                DonutState.ERROR,
                "Unsupported format",
                "",
                auto_hide_ms=1200,
            )
            return

        mods = (
            event.keyboardModifiers()
            if hasattr(event, "keyboardModifiers")
            else QApplication.keyboardModifiers()
        )
        copy_clipboard = (
            bool(mods & Qt.ShiftModifier)
            or getattr(self, "_modifier_action", None) == "clipboard"
        )
        replace_original = (
            bool(mods & Qt.AltModifier)
            or getattr(self, "_modifier_action", None) == "replace"
        )

        pos = event.pos()
        is_center = self.is_center_cancel_at(pos.x(), pos.y())
        chosen_seg = None if is_center else self.select_segment_at(pos.x(), pos.y())
        event.acceptProposedAction()

        if is_center or chosen_seg is None:
            if self._manual_pinned:
                self._cancel_drag_keeping_summoned()
            else:
                self.cancel_and_dismiss()
            return

        if chosen_seg is not None and chosen_seg.is_custom and (
            chosen_seg.force_prompt or not self._custom_configured
        ):
            self._pending_custom_paths = paths
            self._awaiting_custom_input = True
            self.custom_prompt_started.emit()
            self.collapse_radial_ring()
            self._status_title = "Custom"
            self._status_subtitle = "Enter size"
            self.update()
            QTimer.singleShot(0, self._prompt_custom_target_for_drop)
            return

        drop_override = chosen_seg.to_drop_override() if chosen_seg is not None else None
        if drop_override is not None:
            drop_override.copy_to_clipboard = copy_clipboard
            drop_override.replace_original = replace_original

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
        canvas_px = float(self.width())
        half = canvas_px / 2.0
        screen = (
            QApplication.screenAt(QPoint(int(round(tx + half)), int(round(ty + half))))
            or QApplication.primaryScreen()
        )
        if screen is not None:
            geom = screen.availableGeometry()
            max_x = max(float(geom.left()), float(geom.left() + geom.width() - canvas_px))
            max_y = max(float(geom.top()), float(geom.top() + geom.height() - canvas_px))
            tx = max(float(geom.left()), min(max_x, tx))
            ty = max(float(geom.top()), min(max_y, ty))
        return tx, ty

    def _target_window_origin(self) -> Tuple[float, float]:
        cx, cy = self._query_cursor()
        half = self.width() / 2.0
        return self._clamp_window_origin(cx - half, cy - half)

    def _snap_to_cursor(self, initial: bool = True) -> None:
        """Anchor the donut once at the exact instant cursor point (clamped to screen)."""
        if self._embedded:
            return
        tx, ty = self._target_window_origin()
        self._pos_x = tx
        self._pos_y = ty
        self._core_offset_x = 0.0
        self._core_offset_y = 0.0
        self.move(int(round(self._pos_x)), int(round(self._pos_y)))

    def summon_embedded(
        self,
        center_x: float,
        center_y: float,
        bounds_w: float,
        bounds_h: float,
        file_size: Optional[int] = None,
        category: Optional[str] = None,
    ) -> None:
        """Summon and expand the donut embedded inside a parent sandbox widget."""
        half = self.width() / 2.0
        wx = float(center_x) - half
        wy = float(center_y) - half
        self._pos_x = wx
        self._pos_y = wy
        self._core_offset_x = 0.0
        self._core_offset_y = 0.0
        self._simulated_rooms = (
            max(0.0, float(center_x) - 8.0),
            max(0.0, float(bounds_w) - float(center_x) - 8.0),
            max(0.0, float(center_y) - 8.0),
            max(0.0, float(bounds_h) - float(center_y) - 8.0),
        )
        self.move(int(round(wx)), int(round(wy)))
        self.set_file_category(category)
        self._hover_file_size = file_size
        self._hover_count = 1
        self._modifier_action = None
        self.summon(manual_pinned=False)
        self._drag_active = True
        self._state = DonutState.HOVER_READY
        self._scale_target = 1.08
        self.expand_radial_ring()
        self._refresh_hover_labels()
        self.raise_()
        self.update()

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

        for idx in range(len(self._action_hover_weights)):
            target_w = 1.0 if idx == self._hovered_action_index else 0.0
            cur_w = self._action_hover_weights[idx]
            self._action_hover_weights[idx] = cur_w + (target_w - cur_w) * hover_alpha

        center_target_w = (
            1.0
            if (self._state == DonutState.HOVER_READY and self._center_cancel_hovered)
            else 0.0
        )
        self._center_cancel_weight += (center_target_w - self._center_cancel_weight) * hover_alpha

        if self._repositioning:
            if self._reposition_ease_to_center:
                ease_alpha = 1.0 - math.exp(-16.0 * dt)
                self._reposition_offset_fx *= (1.0 - ease_alpha)
                self._reposition_offset_fy *= (1.0 - ease_alpha)
                if abs(self._reposition_offset_fx) < 0.5 and abs(self._reposition_offset_fy) < 0.5:
                    self._reposition_offset_fx = 0.0
                    self._reposition_offset_fy = 0.0
                    self._reposition_ease_to_center = False
                    self._reposition_center_offset = QPoint(0, 0)
            if self._is_dragging_with_mouse():
                self._reposition_mouse_confirmed_down = True
                cx, cy = self._query_cursor()
                self._move_for_reposition(cx, cy)
            elif self._reposition_mouse_confirmed_down:
                self._finish_reposition()
        elif self._core_drag_pressing:
            if self._is_dragging_with_mouse():
                self._core_drag_mouse_confirmed_down = True
                cx, cy = self._query_cursor()
                self._update_core_drag_at_global_pos(QPoint(cx, cy))
            elif self._core_drag_mouse_confirmed_down:
                cx, cy = self._query_cursor()
                self._finish_core_drag(QPoint(cx, cy))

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
        bounds = fm.boundingRect(QRectF(0.0, 0.0, box_w, max_h * 2.0), flags, text)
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
        s = self._size_scale
        if inner_radius is None:
            inner_radius = max(12.0, self._core_radius_px() - self._core_thickness_px() * 0.45)
        if cx is None or cy is None:
            def_cx, def_cy = self._core_center()
            if cx is None:
                cx = def_cx
            if cy is None:
                cy = def_cy

        r_safe = max(9.0, float(inner_radius) - 2.5 * s)
        box_w = r_safe * 1.50
        box_h = r_safe * 1.30
        safe_rect = QRectF(cx - box_w / 2.0, cy - box_h / 2.0, box_w, box_h)

        has_sub = bool(subtitle)
        gap = 2.0 * s if has_sub else 0.0
        title_max_h = box_h * 0.67 if has_sub else box_h
        font_scale = max(0.76, min(1.35, s))

        title_font, title_flags, title_bounds = self._fit_text_block(
            title,
            QFont.Bold,
            max_pt=11.0 * font_scale,
            min_pt=max(4.0, 4.5 * min(1.0, font_scale)),
            box_w=box_w,
            max_h=title_max_h,
            allow_wrap=True,
        )
        title_h = min(title_max_h, max(10.0 * font_scale, title_bounds.height() + 1.0))

        sub_font: Optional[QFont] = None
        sub_rect: Optional[QRectF] = None
        sub_flags = int(Qt.AlignCenter)
        sub_h = 0.0
        if has_sub:
            sub_max_h = max(8.0 * font_scale, box_h - title_h - gap)
            sub_font, sub_flags, sub_bounds = self._fit_text_block(
                subtitle,
                QFont.Medium,
                max_pt=8.0 * font_scale,
                min_pt=max(4.5, 5.5 * min(1.0, font_scale)),
                box_w=box_w,
                max_h=sub_max_h,
                allow_wrap=True,
            )
            sub_h = min(sub_max_h, max(8.0 * font_scale, sub_bounds.height() + 1.0))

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

        s = self._size_scale
        font_scale = max(0.75, min(1.30, s))
        p_alpha = max(0.0, min(1.0, self._radial_progress))
        primaries, branches, _ = self._compute_petal_geometries()

        # Dynamic current-size marker ring on drag hover
        if getattr(self, "_hover_file_size", None) is not None and primaries and p_alpha > 0.15:
            first_geom = primaries[0]
            marker_r = max(first_geom.r_in - 3.0 * s, self._core_radius_px() + 5.0 * s)
            marker_pen = QPen(QColor(56, 189, 248, int(135 * p_alpha)), 1.5, Qt.DashLine)
            painter.setPen(marker_pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(QPointF(cx, cy), marker_r, marker_r)

        for geom in primaries:
            idx = geom.index
            seg = geom.segment
            hover_w = (
                self._segment_hover_weights[idx]
                if idx < len(self._segment_hover_weights)
                else 0.0
            )
            r_in = geom.r_in + (2.0 * s) * hover_w
            r_out = geom.r_out + (9.0 * s) * hover_w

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

            # Dynamic reduction visualizer on hover
            is_reduction = False
            pct_savings = 0
            is_larger = False
            if self._hover_file_size is not None and seg.target_bytes is not None:
                if seg.target_bytes < self._hover_file_size:
                    is_reduction = True
                    pct_savings = int(round((1.0 - seg.target_bytes / float(self._hover_file_size)) * 100))
                else:
                    is_larger = True

            alpha_bg = int(round((185 + 55 * hover_w) * p_alpha))
            if hover_w > 0.15:
                if is_reduction:
                    fill_color = QColor(
                        int(20 + 35 * hover_w),
                        int(50 + 65 * hover_w),
                        int(45 + 55 * hover_w),
                        alpha_bg,
                    )
                    border_color = QColor(52, 211, 153, int(245 * p_alpha))
                else:
                    fill_color = QColor(
                        int(34 + 65 * hover_w),
                        int(40 + 62 * hover_w),
                        int(66 + 175 * hover_w),
                        alpha_bg,
                    )
                    border_color = QColor(129, 140, 248, int(235 * p_alpha))
            elif is_reduction:
                fill_color = QColor(18, 32, 28, alpha_bg)
                border_color = QColor(16, 185, 129, int(175 * p_alpha))
            elif is_larger:
                fill_color = QColor(20, 22, 28, int(alpha_bg * 0.85))
                border_color = QColor(100, 105, 125, int(110 * p_alpha))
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
                compact_pt = (6.5 if arc_span < 34.0 else 7.5) * font_scale
                if seg.has_branch:
                    f = QFont("Inter")
                    f.setPointSizeF(compact_pt)
                    f.setWeight(QFont.Bold)
                    painter.setFont(f)
                    txt_rect = QRectF(lx - 32.0 * s, ly - 15.0 * s, 64.0 * s, 30.0 * s)
                    painter.drawText(
                        txt_rect,
                        Qt.AlignCenter | Qt.TextWordWrap,
                        "Smallest\n/ Custom",
                    )
                elif is_reduction and pct_savings > 0 and arc_span >= 30.0:
                    f = QFont("Inter")
                    f.setPointSizeF((6.5 if arc_span < 34.0 else 7.5) * font_scale)
                    f.setWeight(QFont.Bold)
                    painter.setFont(f)
                    txt_rect = QRectF(lx - 30.0 * s, ly - 14.0 * s, 60.0 * s, 15.0 * s)
                    painter.drawText(txt_rect, Qt.AlignCenter, seg.label)
                    bf = QFont("Inter")
                    bf.setPointSizeF(compact_pt * 0.85)
                    bf.setWeight(QFont.Bold)
                    painter.setFont(bf)
                    painter.setPen(QColor(52, 211, 153, text_alpha))
                    badge_rect = QRectF(lx - 28.0 * s, ly + 1.0 * s, 56.0 * s, 14.0 * s)
                    painter.drawText(badge_rect, Qt.AlignCenter, f"-{pct_savings}%")
                elif is_larger and arc_span >= 30.0:
                    f = QFont("Inter")
                    f.setPointSizeF((6.5 if arc_span < 34.0 else 7.5) * font_scale)
                    f.setWeight(QFont.Bold)
                    painter.setFont(f)
                    txt_rect = QRectF(lx - 30.0 * s, ly - 14.0 * s, 60.0 * s, 15.0 * s)
                    painter.drawText(txt_rect, Qt.AlignCenter, seg.label)
                    bf = QFont("Inter")
                    bf.setPointSizeF(compact_pt * 0.78)
                    painter.setFont(bf)
                    painter.setPen(QColor(148, 163, 184, int(text_alpha * 0.85)))
                    badge_rect = QRectF(lx - 28.0 * s, ly + 1.0 * s, 56.0 * s, 14.0 * s)
                    painter.drawText(badge_rect, Qt.AlignCenter, "larger")
                else:
                    f = QFont("Inter")
                    f.setPointSizeF((7.0 if arc_span < 34.0 else 8.0) * font_scale)
                    f.setWeight(QFont.Bold)
                    painter.setFont(f)
                    txt_rect = QRectF(lx - 30.0 * s, ly - 10.0 * s, 60.0 * s, 20.0 * s)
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
                r_in = b_geom.r_in + (2.0 * s) * hover_w
                r_out = b_geom.r_out + (8.0 * s) * hover_w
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
                        pt = 7.0 * font_scale
                        display_txt = "New Size…"
                    elif b_seg.is_custom and self._custom_configured:
                        pt = 8.0 * font_scale
                        display_txt = f"Custom\n{_format_target_label(self._custom_target_bytes)}"
                    elif b_seg.is_custom:
                        pt = 8.0 * font_scale
                        display_txt = "Custom\n(Set…)"
                    else:
                        pt = 8.0 * font_scale
                        display_txt = b_seg.label
                    f = QFont("Inter")
                    f.setPointSizeF(pt)
                    f.setWeight(QFont.Bold)
                    painter.setFont(f)
                    txt_rect = QRectF(lx - 36.0 * s, ly - 15.0 * s, 72.0 * s, 30.0 * s)
                    painter.drawText(txt_rect, Qt.AlignCenter | Qt.TextWordWrap, display_txt)

    @staticmethod
    def _paint_action_wing_icon(
        painter: QPainter,
        key: str,
        ix: float,
        iy: float,
        icon_r: float,
        color: QColor,
    ) -> None:
        """Render crisp vector-drawn icons (Settings gear, Hide eye-slash, Quit power)."""
        painter.save()
        pen = QPen(color, max(1.4, icon_r * 0.19), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)

        if key == "settings":
            # Gear outer ring + 6 radial teeth + center axle hole
            ring_r = icon_r * 0.56
            tooth_r_in = icon_r * 0.62
            tooth_r_out = icon_r * 0.92
            painter.drawEllipse(QPointF(ix, iy), ring_r, ring_r)
            painter.drawEllipse(QPointF(ix, iy), icon_r * 0.22, icon_r * 0.22)
            for i in range(6):
                ang = math.radians(i * 60.0)
                painter.drawLine(
                    QPointF(ix + tooth_r_in * math.cos(ang), iy + tooth_r_in * math.sin(ang)),
                    QPointF(ix + tooth_r_out * math.cos(ang), iy + tooth_r_out * math.sin(ang)),
                )
        elif key == "hide":
            # Eye outline + pupil + diagonal slash
            ew = icon_r * 0.95
            eh = icon_r * 0.62
            eye_path = QPainterPath()
            eye_path.moveTo(ix - ew, iy)
            eye_path.quadTo(ix, iy - eh * 1.45, ix + ew, iy)
            eye_path.quadTo(ix, iy + eh * 1.45, ix - ew, iy)
            painter.drawPath(eye_path)
            painter.drawEllipse(QPointF(ix, iy), icon_r * 0.24, icon_r * 0.24)
            painter.drawLine(
                QPointF(ix - icon_r * 0.78, iy + icon_r * 0.72),
                QPointF(ix + icon_r * 0.78, iy - icon_r * 0.72),
            )
        else:
            # Quit / power symbol: open top arc + vertical stem
            arc_r = icon_r * 0.72
            arc_rect = QRectF(ix - arc_r, iy - arc_r + icon_r * 0.08, arc_r * 2.0, arc_r * 2.0)
            painter.drawArc(arc_rect, 128 * 16, 284 * 16)
            painter.drawLine(
                QPointF(ix, iy - icon_r * 0.88),
                QPointF(ix, iy - icon_r * 0.05),
            )

        painter.restore()

    def _paint_action_wings(self, painter: QPainter, cx: float, cy: float) -> None:
        """Render compact icon-only action wings (active action label displays in donut center)."""
        if self._action_progress <= 0.02 or not self._action_wings:
            return

        s = self._size_scale
        a_alpha = max(0.0, min(1.0, self._action_progress))
        wings, _, _ = self._compute_action_wing_geometries()

        for w_geom in wings:
            idx = w_geom.index
            wing = w_geom.wing
            hover_w = (
                self._action_hover_weights[idx]
                if idx < len(self._action_hover_weights)
                else 0.0
            )
            r_in = w_geom.r_in + (2.0 * s) * hover_w
            r_out = w_geom.r_out + (7.0 * s) * hover_w

            start_cw_deg = w_geom.start_cw_deg
            arc_span = w_geom.span_deg
            mid_cw_deg = w_geom.mid_cw_deg
            qt_start_ccw = 90.0 - start_cw_deg

            outer_rect = QRectF(cx - r_out, cy - r_out, r_out * 2.0, r_out * 2.0)
            inner_rect = QRectF(cx - r_in, cy - r_in, r_in * 2.0, r_in * 2.0)

            path = QPainterPath()
            start_rad = math.radians(start_cw_deg - 90.0)
            path.moveTo(cx + r_in * math.cos(start_rad), cy + r_in * math.sin(start_rad))
            path.arcTo(outer_rect, qt_start_ccw, -arc_span)
            path.arcTo(inner_rect, qt_start_ccw - arc_span, arc_span)
            path.closeSubpath()

            alpha_bg = int(round((192 + 52 * hover_w) * a_alpha))
            is_quit = wing.key == "quit"
            if hover_w > 0.15:
                if is_quit:
                    fill_color = QColor(
                        int(48 + 125 * hover_w),
                        int(24 + 20 * hover_w),
                        int(34 + 34 * hover_w),
                        alpha_bg,
                    )
                    border_color = QColor(251, 113, 133, int(240 * a_alpha))
                else:
                    fill_color = QColor(
                        int(32 + 60 * hover_w),
                        int(40 + 62 * hover_w),
                        int(68 + 168 * hover_w),
                        alpha_bg,
                    )
                    border_color = QColor(129, 140, 248, int(238 * a_alpha))
            else:
                fill_color = QColor(24, 26, 38, alpha_bg)
                border_color = (
                    QColor(244, 63, 94, int(145 * a_alpha))
                    if is_quit
                    else QColor(99, 102, 241, int(145 * a_alpha))
                )

            painter.setPen(QPen(border_color, 1.5 + hover_w * 0.9))
            painter.setBrush(fill_color)
            painter.drawPath(path)

            if a_alpha > 0.25:
                icon_r_dist = (r_in + r_out) / 2.0
                mid_rad = math.radians(mid_cw_deg - 90.0)
                ix = cx + icon_r_dist * math.cos(mid_rad)
                iy = cy + icon_r_dist * math.sin(mid_rad)
                icon_alpha = int(min(255, max(0, (a_alpha - 0.25) / 0.75 * 255)))
                icon_col = (
                    QColor(255, 228, 230, icon_alpha)
                    if (is_quit and hover_w > 0.15)
                    else QColor(248, 250, 252, icon_alpha)
                )
                self._paint_action_wing_icon(
                    painter,
                    wing.key,
                    ix,
                    iy,
                    icon_r=max(6.5, min(10.5 * s, (r_out - r_in) * 0.28)),
                    color=icon_col,
                )

    def render_overlay_contents(
        self,
        painter: QPainter,
        cx: float,
        cy: float,
        include_hit_backing: bool = True,
    ) -> None:
        """Render the complete donut, optional size/action wings, and inner status text."""
        s = self._size_scale

        # Invisible drop-catcher mode: only alpha=1 hit surface is painted so OS dragEnterEvent
        # can reach the window without displaying any donut core, petals, or wings.
        if self._waiting_for_drag:
            if include_hit_backing:
                catcher_r = max(self._core_mask_radius_px(), 120.0 * s)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(0, 0, 0, 1))
                painter.drawEllipse(QPointF(cx, cy), catcher_r, catcher_r)
            return

        # Subtle alpha=1 backing only over active/visible petals when drag-expanded
        # (never over empty outer space when collapsed).
        if include_hit_backing and self._state in (DonutState.SUMMONED, DonutState.HOVER_READY, DonutState.UNSUPPORTED):
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 0, 0, 1))
            if self._drag_active or self._radial_progress > 0.03:
                primaries, branches, _ = self._compute_petal_geometries()
                for geom in primaries:
                    painter.drawPolygon(
                        self._sector_polygon(
                            cx,
                            cy,
                            max(44.0 * s, geom.r_in - 6.0 * s),
                            geom.r_out + 10.0 * s,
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
                                max(44.0 * s, b_geom.r_in - 8.0 * s),
                                b_geom.r_out + 10.0 * s,
                                b_geom.start_cw_deg,
                                b_geom.span_deg,
                                pad_deg=3.0,
                            )
                        )
            elif self._action_drag_active or self._action_progress > 0.03:
                wings, _, _ = self._compute_action_wing_geometries()
                for w_geom in wings:
                    painter.drawPolygon(
                        self._sector_polygon(
                            cx,
                            cy,
                            max(44.0 * s, w_geom.r_in - 6.0 * s),
                            w_geom.r_out + 10.0 * s,
                            w_geom.start_cw_deg,
                            w_geom.span_deg,
                            pad_deg=3.0,
                        )
                    )
            else:
                mask_r = self._core_mask_radius_px()
                painter.drawEllipse(QPointF(cx, cy), mask_r, mask_r)

        fade_saved = False
        if self._painter_appear_fade and self._appear_anim.state() == QPropertyAnimation.Running:
            painter.save()
            painter.setOpacity(max(0.0, min(1.0, self._appear_progress * 1.25)))
            fade_saved = True

        # Draw outer radial petals / action wings first so center ring overlaps cleanly
        self._paint_radial_petals(painter, cx, cy)
        self._paint_action_wings(painter, cx, cy)

        pulse = 0.0
        pulse_amp = 0.0
        if self._state in (DonutState.SUMMONED, DonutState.COMPRESSING):
            pulse_amp = 1.8 * s
            pulse = math.sin(self._phase * 1.4) * pulse_amp

        base_radius = self._core_radius_px() * self._scale_current + pulse
        ring_thickness = self._core_thickness_px() * self._scale_current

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
        elif self._state == DonutState.UNSUPPORTED:
            ring_primary = QColor("#64748b")
            ring_secondary = QColor("#94a3b8")
            glow_color = QColor(100, 116, 139, 45)
            center_bg = QColor(24, 26, 33, 232)
            text_color = QColor("#cbd5e1")
        elif self._state == DonutState.COMPRESSING:
            ring_primary = QColor("#6366f1")
            ring_secondary = QColor("#22d3ee")
            glow_color = QColor(56, 189, 248, 90)
            center_bg = QColor(17, 19, 28, 238)
            text_color = QColor("#f8fafc")
        elif self._state == DonutState.SUCCESS:
            ring_primary = QColor("#10b981")
            ring_secondary = QColor("#34d399")
            glow_color = QColor(16, 185, 129, 120) if not self._status_title else QColor(16, 185, 129, 100)
            center_bg = QColor(5, 150, 105, 246) if not self._status_title else QColor(15, 29, 25, 238)
            text_color = QColor("#ffffff") if not self._status_title else QColor("#ecfdf5")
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

        inner_radius = max(12.0, base_radius - ring_thickness * 0.45)
        if self._embedded:
            center_bg.setAlpha(255)
        painter.setBrush(center_bg)
        painter.drawEllipse(QPointF(cx, cy), inner_radius, inner_radius)

        if self._state == DonutState.HOVER_READY:
            inner_cue_r = max(8.0, inner_radius - 3.5 * s)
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
                dash_pad = 10.0 * s
                dash_rect = ring_rect.adjusted(-dash_pad, -dash_pad, dash_pad, dash_pad)
                painter.drawEllipse(dash_rect)

        painter.setPen(text_color)
        if self._state == DonutState.SUCCESS and not self._status_title:
            path = QPainterPath()
            path.moveTo(cx - 12 * s, cy + 1 * s)
            path.lineTo(cx - 3 * s, cy + 10 * s)
            path.lineTo(cx + 13 * s, cy - 8 * s)
            painter.setPen(QPen(text_color, 3.8 * s, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawPath(path)
        else:
            # Compute inner text layout against the minimum pulse radius so
            # breathing/wiggle animations never flip labels between 1 and 2 lines.
            layout_inner_radius = max(
                12.0,
                (self._core_radius_px() * self._scale_current - pulse_amp) - ring_thickness * 0.45,
            )
            layout = self.compute_inner_text_layout(
                self._status_title,
                self._status_subtitle,
                inner_radius=layout_inner_radius,
                cx=cx,
                cy=cy,
            )
            painter.setFont(layout.title_font)
            painter.drawText(layout.title_rect, layout.title_flags, self._status_title)

            if self._status_subtitle and layout.sub_font is not None and layout.sub_rect is not None:
                painter.setFont(layout.sub_font)
                painter.setPen(QColor(text_color.red(), text_color.green(), text_color.blue(), 195))
                painter.drawText(layout.sub_rect, layout.sub_flags, self._status_subtitle)
        if fade_saved:
            painter.restore()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        if self._embedded and self._embedded_opacity < 0.999:
            painter.setOpacity(max(0.0, min(1.0, self._embedded_opacity)))
        cx, cy = self._core_center()
        self.render_overlay_contents(painter, cx, cy, include_hit_backing=not self._embedded)
