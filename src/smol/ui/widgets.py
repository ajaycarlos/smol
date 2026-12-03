"""Reusable, theme-aware custom widgets and subtle animations for SMOL."""

from typing import Any, Optional

from PyQt5.QtCore import (
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QVariantAnimation,
    pyqtSignal,
)
from PyQt5.QtGui import QColor, QMouseEvent, QPainter, QPen
from PyQt5.QtWidgets import (
    QAbstractButton,
    QCheckBox,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QStackedWidget,
    QStyle,
    QStyleOptionButton,
    QVBoxLayout,
    QWidget,
)

from smol.ui.icons import draw_vector_icon
from smol.ui.theme import ThemePalette, get_theme_palette


class ToggleSwitch(QAbstractButton):
    """Sleek animated pill toggle switch matching modern desktop conventions."""

    def __init__(
        self,
        checked: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(bool(checked))
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(44, 24)
        self._palette: ThemePalette = get_theme_palette()
        self._reduce_animations: bool = False
        self._thumb_pos: float = 1.0 if self.isChecked() else 0.0
        self._hovered: bool = False

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim_value)
        self.toggled.connect(self._animate_to_state)

    def sizeHint(self) -> QSize:  # type: ignore[override]
        return QSize(44, 24)

    def set_reduce_animations(self, reduced: bool) -> None:
        self._reduce_animations = bool(reduced)

    def refresh_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def _on_anim_value(self, value: Any) -> None:
        self._thumb_pos = max(0.0, min(1.0, float(value)))
        self.update()

    def _animate_to_state(self, checked: bool) -> None:
        target = 1.0 if checked else 0.0
        self._anim.stop()
        if self._reduce_animations or not self.isVisible():
            self._thumb_pos = target
            self.update()
            return
        self._anim.setStartValue(self._thumb_pos)
        self._anim.setEndValue(target)
        self._anim.start()

    def enterEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        p = self._palette

        w = float(self.width())
        h = float(self.height())
        track_rect = QRectF(1.0, 1.0, w - 2.0, h - 2.0)
        radius = (h - 2.0) * 0.5

        off_bg = QColor(p.border_strong if p.mode == "dark" else "#cbd2e0")
        on_bg = QColor(p.accent_hover if self._hovered else p.accent)
        t = self._thumb_pos
        track_color = QColor(
            int(round(off_bg.red() + (on_bg.red() - off_bg.red()) * t)),
            int(round(off_bg.green() + (on_bg.green() - off_bg.green()) * t)),
            int(round(off_bg.blue() + (on_bg.blue() - off_bg.blue()) * t)),
        )
        if not self.isEnabled():
            track_color.setAlpha(120)

        painter.setPen(Qt.NoPen)
        painter.setBrush(track_color)
        painter.drawRoundedRect(track_rect, radius, radius)

        thumb_d = h - 8.0
        min_x = 4.0
        max_x = w - thumb_d - 4.0
        cx = min_x + (max_x - min_x) * t
        thumb_rect = QRectF(cx, 4.0, thumb_d, thumb_d)

        thumb_color = QColor("#ffffff")
        if not self.isEnabled():
            thumb_color.setAlpha(190)
        painter.setBrush(thumb_color)
        painter.drawEllipse(thumb_rect)


class AccentSwatchButton(QAbstractButton):
    """Circular vibrant accent color swatch with animated check indicator."""

    def __init__(
        self,
        swatch_id: str,
        label: str,
        dark_hex: str,
        light_hex: str,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.swatch_id = swatch_id
        self.swatch_label = label
        self.dark_hex = dark_hex
        self.light_hex = light_hex
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(label)
        self.setFixedSize(32, 32)
        self._palette: ThemePalette = get_theme_palette()
        self._hovered = False

    def refresh_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def display_hex(self) -> str:
        return self.dark_hex if self._palette.mode == "dark" else self.light_hex

    def enterEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        fill_color = QColor(self.display_hex())

        if self.isChecked() or self._hovered:
            ring_color = QColor(self._palette.text_primary if self.isChecked() else self._palette.border_strong)
            painter.setPen(QPen(ring_color, 2.0))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(QPointF(cx, cy), 14.0, 14.0)

        painter.setPen(Qt.NoPen)
        painter.setBrush(fill_color)
        painter.drawEllipse(QPointF(cx, cy), 11.0, 11.0)

        if self.isChecked():
            check_rect = QRectF(cx - 6.5, cy - 6.5, 13.0, 13.0)
            draw_vector_icon(painter, "check", check_rect, QColor("#ffffff"), stroke_width=2.0)


class CheckmarkCheckBox(QCheckBox):
    """QCheckBox with a crisp vector tick mark and high-contrast Light/Dark styling."""

    def __init__(
        self,
        text: str = "",
        palette: Optional[ThemePalette] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(text, parent)
        self.setCursor(Qt.PointingHandCursor)
        self._palette: ThemePalette = palette or get_theme_palette()
        self.refresh_theme(self._palette)

    def refresh_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        p = palette
        unchecked_bg = p.card_bg if p.mode == "light" else p.input_bg
        unchecked_border = p.text_muted
        self.setStyleSheet(
            f"""
            CheckmarkCheckBox {{
                color: {p.text_primary};
                spacing: 8px;
                background-color: transparent;
            }}
            CheckmarkCheckBox:disabled {{
                color: {p.text_muted};
            }}
            CheckmarkCheckBox::indicator {{
                width: 16px;
                height: 16px;
                border-radius: 4px;
                background-color: {unchecked_bg};
                border: 1.5px solid {unchecked_border};
            }}
            CheckmarkCheckBox::indicator:hover {{
                border-color: {p.accent};
            }}
            CheckmarkCheckBox::indicator:checked {{
                background-color: {p.accent};
                border: 1.5px solid {p.accent};
            }}
            CheckmarkCheckBox::indicator:disabled {{
                background-color: {p.card_alt_bg};
                border-color: {p.border};
            }}
            """
        )
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        super().paintEvent(event)
        if not self.isChecked():
            return
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        ind_rect = self.style().subElementRect(QStyle.SE_CheckBoxIndicator, opt, self)
        if not ind_rect.isValid():
            return
        painter = QPainter(self)
        tick_hex = self._palette.text_on_accent if self.isEnabled() else self._palette.text_muted
        stroke = max(2.0, float(ind_rect.width()) * 0.125)
        draw_vector_icon(painter, "check", QRectF(ind_rect), QColor(tick_hex), stroke_width=stroke)


class SettingRow(QWidget):
    """Clean horizontal setting row: title + description on left, control on right."""

    def __init__(
        self,
        title: str,
        description: str = "",
        control: Optional[QWidget] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 2, 0, 2)
        row.setSpacing(16)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)

        self.title_label = QLabel(title)
        self.title_label.setStyleSheet("font-weight: 600; font-size: 13px;")
        self.title_label.setWordWrap(True)
        text_col.addWidget(self.title_label)

        self.desc_label = QLabel(description)
        self.desc_label.setObjectName("SubtitleLabel")
        self.desc_label.setWordWrap(True)
        if not description:
            self.desc_label.hide()
        text_col.addWidget(self.desc_label)

        row.addLayout(text_col, 1)

        self._control_slot = QHBoxLayout()
        self._control_slot.setContentsMargins(0, 0, 0, 0)
        self._control_slot.setSpacing(8)
        if control is not None:
            self._control_slot.addWidget(control)
        row.addLayout(self._control_slot, 0)

    def set_control(self, control: QWidget) -> None:
        self._control_slot.addWidget(control)


class AnimatedStackedWidget(QStackedWidget):
    """QStackedWidget with subtle, snappy page fade transitions (respecting reduce_animations)."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._reduce_animations: bool = False
        self._fade_anim: Optional[QPropertyAnimation] = None
        self._fade_effect: Optional[QGraphicsOpacityEffect] = None

    def set_reduce_animations(self, reduced: bool) -> None:
        self._reduce_animations = bool(reduced)

    def switch_to(self, index: int) -> None:
        if index == self.currentIndex():
            return
        if self._fade_anim is not None:
            self._fade_anim.stop()
        if self._fade_effect is not None:
            self._fade_effect.setOpacity(1.0)
            self._fade_effect.setEnabled(False)

        self.setCurrentIndex(index)
        page = self.widget(index)
        if page is None or self._reduce_animations or not self.isVisible():
            return

        effect = page.graphicsEffect()
        if not isinstance(effect, QGraphicsOpacityEffect):
            effect = QGraphicsOpacityEffect(page)
            page.setGraphicsEffect(effect)
        effect.setEnabled(True)
        effect.setOpacity(0.0)
        self._fade_effect = effect

        anim = QPropertyAnimation(effect, b"opacity", self)
        anim.setDuration(140)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.finished.connect(lambda eff=effect: eff.setEnabled(False))
        self._fade_anim = anim
        anim.start()
