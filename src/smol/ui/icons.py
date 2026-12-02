"""Crisp vector icon drawing utilities for SMOL's desktop UI.

All icons are drawn procedurally with QPainter so they scale cleanly across
HiDPI Linux and Windows displays and adapt to light/dark theme tokens without
relying on external icon packs or emoji font availability.
"""

from typing import Optional

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap


def draw_vector_icon(
    painter: QPainter,
    name: str,
    rect: QRectF,
    color: QColor,
    stroke_width: float = 1.7,
) -> None:
    """Draw a minimal, geometric vector icon inside *rect*."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    pen = QPen(color, stroke_width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)

    w = rect.width()
    h = rect.height()
    x0 = rect.x()
    y0 = rect.y()
    cx = x0 + w * 0.5
    cy = y0 + h * 0.5
    s = min(w, h)

    def px(u: float) -> float:
        return cx + (u - 0.5) * s

    def py(v: float) -> float:
        return cy + (v - 0.5) * s

    if name == "home":
        roof = QPainterPath()
        roof.moveTo(px(0.14), py(0.46))
        roof.lineTo(px(0.50), py(0.16))
        roof.lineTo(px(0.86), py(0.46))
        painter.drawPath(roof)

        body = QPainterPath()
        body.moveTo(px(0.24), py(0.42))
        body.lineTo(px(0.24), py(0.82))
        body.lineTo(px(0.76), py(0.82))
        body.lineTo(px(0.76), py(0.42))
        painter.drawPath(body)

        door = QPainterPath()
        door.moveTo(px(0.42), py(0.82))
        door.lineTo(px(0.42), py(0.58))
        door.lineTo(px(0.58), py(0.58))
        door.lineTo(px(0.58), py(0.82))
        painter.drawPath(door)

    elif name == "general":
        # Clean sliders icon
        for row_y, knob_x in ((0.28, 0.36), (0.50, 0.66), (0.72, 0.44)):
            painter.drawLine(QPointF(px(0.16), py(row_y)), QPointF(px(knob_x - 0.09), py(row_y)))
            painter.drawLine(QPointF(px(knob_x + 0.09), py(row_y)), QPointF(px(0.84), py(row_y)))
            painter.drawEllipse(QPointF(px(knob_x), py(row_y)), s * 0.075, s * 0.075)

    elif name == "presets":
        # Clean stacked layers icon
        for idx, offset_y in enumerate((0.26, 0.50, 0.72)):
            if idx == 0:
                p = QPainterPath()
                p.moveTo(px(0.50), py(0.16))
                p.lineTo(px(0.84), py(0.32))
                p.lineTo(px(0.50), py(0.48))
                p.lineTo(px(0.16), py(0.32))
                p.closeSubpath()
                painter.drawPath(p)
            else:
                p = QPainterPath()
                p.moveTo(px(0.16), py(offset_y))
                p.lineTo(px(0.50), py(offset_y + 0.14))
                p.lineTo(px(0.84), py(offset_y))
                painter.drawPath(p)

    elif name in ("donut", "shortcuts"):
        # Concentric donut ring icon
        painter.drawEllipse(QPointF(cx, cy), s * 0.34, s * 0.34)
        painter.drawEllipse(QPointF(cx, cy), s * 0.14, s * 0.14)

    elif name == "theme":
        # Clean palette / half-moon contrast icon
        painter.drawEllipse(QPointF(cx, cy), s * 0.34, s * 0.34)
        half = QPainterPath()
        half.moveTo(cx, cy - s * 0.34)
        half.arcTo(QRectF(cx - s * 0.34, cy - s * 0.34, s * 0.68, s * 0.68), 90.0, 180.0)
        half.closeSubpath()
        painter.setBrush(color)
        painter.setPen(Qt.NoPen)
        painter.drawPath(half)

    elif name == "about":
        painter.drawEllipse(QPointF(cx, cy), s * 0.35, s * 0.35)
        painter.drawLine(QPointF(cx, py(0.46)), QPointF(cx, py(0.68)))
        painter.setBrush(color)
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(QPointF(cx, py(0.32)), s * 0.048, s * 0.048)

    elif name == "sidebar":
        # Clean sidebar panel toggle icon
        box = QRectF(px(0.16), py(0.20), s * 0.68, s * 0.60)
        painter.drawRoundedRect(box, s * 0.10, s * 0.10)
        painter.drawLine(QPointF(px(0.38), py(0.20)), QPointF(px(0.38), py(0.80)))

    elif name == "upload":
        # Up-arrow into tray for dropzone badge
        arrow = QPainterPath()
        arrow.moveTo(px(0.50), py(0.64))
        arrow.lineTo(px(0.50), py(0.24))
        arrow.moveTo(px(0.34), py(0.40))
        arrow.lineTo(px(0.50), py(0.23))
        arrow.lineTo(px(0.66), py(0.40))
        painter.drawPath(arrow)

        tray = QPainterPath()
        tray.moveTo(px(0.22), py(0.62))
        tray.lineTo(px(0.22), py(0.76))
        tray.lineTo(px(0.78), py(0.76))
        tray.lineTo(px(0.78), py(0.62))
        painter.drawPath(tray)

    elif name == "clipboard":
        board = QRectF(px(0.24), py(0.24), s * 0.52, s * 0.60)
        painter.drawRoundedRect(board, s * 0.08, s * 0.08)
        clip = QRectF(px(0.36), py(0.16), s * 0.28, s * 0.14)
        painter.drawRoundedRect(clip, s * 0.05, s * 0.05)

    elif name == "github":
        # Clean code/branch emblem
        painter.drawEllipse(QPointF(px(0.32), py(0.26)), s * 0.08, s * 0.08)
        painter.drawEllipse(QPointF(px(0.32), py(0.74)), s * 0.08, s * 0.08)
        painter.drawEllipse(QPointF(px(0.70), py(0.38)), s * 0.08, s * 0.08)
        painter.drawLine(QPointF(px(0.32), py(0.34)), QPointF(px(0.32), py(0.66)))
        branch = QPainterPath()
        branch.moveTo(px(0.32), py(0.62))
        branch.quadTo(px(0.34), py(0.44), px(0.62), py(0.39))
        painter.drawPath(branch)

    elif name == "globe":
        painter.drawEllipse(QPointF(cx, cy), s * 0.34, s * 0.34)
        painter.drawEllipse(QPointF(cx, cy), s * 0.16, s * 0.34)
        painter.drawLine(QPointF(px(0.16), cy), QPointF(px(0.84), cy))

    elif name == "coffee":
        # Minimal coffee cup + handle + steam icon
        cup = QPainterPath()
        cup.moveTo(px(0.20), py(0.42))
        cup.lineTo(px(0.22), py(0.70))
        cup.quadTo(px(0.23), py(0.82), px(0.36), py(0.82))
        cup.lineTo(px(0.56), py(0.82))
        cup.quadTo(px(0.69), py(0.82), px(0.70), py(0.70))
        cup.lineTo(px(0.72), py(0.42))
        cup.closeSubpath()
        painter.drawPath(cup)

        handle = QPainterPath()
        handle.moveTo(px(0.71), py(0.47))
        handle.quadTo(px(0.86), py(0.47), px(0.86), py(0.58))
        handle.quadTo(px(0.86), py(0.69), px(0.70), py(0.69))
        painter.drawPath(handle)

        for sx in (0.36, 0.48, 0.60):
            painter.drawLine(QPointF(px(sx), py(0.20)), QPointF(px(sx), py(0.32)))

    elif name == "folder":
        folder = QPainterPath()
        folder.moveTo(px(0.16), py(0.28))
        folder.lineTo(px(0.40), py(0.28))
        folder.lineTo(px(0.48), py(0.36))
        folder.lineTo(px(0.84), py(0.36))
        folder.lineTo(px(0.84), py(0.76))
        folder.lineTo(px(0.16), py(0.76))
        folder.closeSubpath()
        painter.drawPath(folder)

    elif name == "check":
        chk = QPainterPath()
        chk.moveTo(px(0.24), py(0.52))
        chk.lineTo(px(0.43), py(0.70))
        chk.lineTo(px(0.76), py(0.32))
        painter.drawPath(chk)

    elif name == "refresh":
        arc_rect = QRectF(cx - s * 0.30, cy - s * 0.30, s * 0.60, s * 0.60)
        painter.drawArc(arc_rect, 40 * 16, 275 * 16)
        head = QPainterPath()
        head.moveTo(px(0.68), py(0.18))
        head.lineTo(px(0.76), py(0.34))
        head.lineTo(px(0.60), py(0.36))
        painter.drawPath(head)

    elif name == "chevron_right":
        p = QPainterPath()
        p.moveTo(px(0.38), py(0.26))
        p.lineTo(px(0.62), py(0.50))
        p.lineTo(px(0.38), py(0.74))
        painter.drawPath(p)

    elif name == "chevron_down":
        p = QPainterPath()
        p.moveTo(px(0.26), py(0.38))
        p.lineTo(px(0.50), py(0.62))
        p.lineTo(px(0.74), py(0.38))
        painter.drawPath(p)

    painter.restore()


def make_vector_qicon(
    name: str,
    color_hex: str,
    size: int = 18,
    stroke_width: float = 1.7,
    active_color_hex: Optional[str] = None,
) -> QIcon:
    """Create a multi-state crisp QIcon rendered at 1x and 2x DPI."""
    icon = QIcon()
    for dpr in (1, 2):
        px_size = size * dpr
        pix = QPixmap(px_size, px_size)
        pix.fill(Qt.transparent)
        pix.setDevicePixelRatio(float(dpr))
        painter = QPainter(pix)
        draw_vector_icon(
            painter,
            name,
            QRectF(1.0, 1.0, float(size - 2), float(size - 2)),
            QColor(color_hex),
            stroke_width=stroke_width,
        )
        painter.end()
        icon.addPixmap(pix, QIcon.Normal, QIcon.Off)

        if active_color_hex:
            pix_on = QPixmap(px_size, px_size)
            pix_on.fill(Qt.transparent)
            pix_on.setDevicePixelRatio(float(dpr))
            painter_on = QPainter(pix_on)
            draw_vector_icon(
                painter_on,
                name,
                QRectF(1.0, 1.0, float(size - 2), float(size - 2)),
                QColor(active_color_hex),
                stroke_width=stroke_width,
            )
            painter_on.end()
            icon.addPixmap(pix_on, QIcon.Normal, QIcon.On)
    return icon
