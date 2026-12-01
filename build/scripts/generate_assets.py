#!/usr/bin/env python3
"""Reproducible brand & icon asset generator for SMOL.

Generates all logos, app/tray/window icons (.png, .ico, .svg), banners,
and social media profile/header graphics under assets/ using SMOL's signature
donut color palette and bundled Cantarell brand typography.

Usage:
    QT_QPA_PLATFORM=offscreen ./venv/bin/python build/scripts/generate_assets.py
"""

import math
import os
from pathlib import Path
import sys
from typing import List, Optional, Tuple

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import (
    QColor,
    QConicalGradient,
    QFont,
    QFontDatabase,
    QFontMetricsF,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PyQt5.QtWidgets import QApplication

REPO_ROOT = Path(__file__).resolve().parents[2]
ASSETS_DIR = REPO_ROOT / "assets"
ICONS_DIR = ASSETS_DIR / "icons"
BRAND_DIR = ASSETS_DIR / "brand"
SOCIAL_DIR = ASSETS_DIR / "social"
FONTS_DIR = ASSETS_DIR / "fonts"

# Canonical SMOL Brand Palette (aligned with DonutOverlay & ThemePalette)
COLOR_BG_OBSIDIAN = "#13141A"
COLOR_SURFACE_CARD = "#1B1D26"
COLOR_DONUT_CORE = "#14182A"
COLOR_INDIGO = "#6366F1"
COLOR_IRIS = "#818CF8"
COLOR_CYAN = "#38BDF8"
COLOR_CYAN_BRIGHT = "#22D3EE"
COLOR_EMERALD = "#10B981"
COLOR_TEXT_LIGHT = "#F8FAFC"
COLOR_TEXT_MUTED = "#94A3B8"
COLOR_TEXT_DARK = "#0F172A"
COLOR_TEXT_DARK_MUTED = "#475569"
COLOR_BORDER = "#2B2E3B"

# Canonical DonutOverlay geometry ratios (_CORE_RADIUS = 42.0, _CORE_THICKNESS = 13.0)
CANONICAL_CORE_RADIUS = 42.0
CANONICAL_CORE_THICKNESS = 13.0
CANONICAL_THICKNESS_RATIO = CANONICAL_CORE_THICKNESS / CANONICAL_CORE_RADIUS
CANONICAL_INNER_FILL_FACTOR = 0.45
CANONICAL_HALO_FACTOR = 0.65
CANONICAL_PETAL_INNER_RATIO = 54.0 / CANONICAL_CORE_RADIUS
CANONICAL_PETAL_OUTER_RATIO = 148.0 / CANONICAL_CORE_RADIUS

BRAND_FONT_FAMILY = "Cantarell"


def canonical_thickness(radius: float) -> float:
    """Return the exact DonutOverlay ring stroke thickness for a given radius."""
    return float(radius) * CANONICAL_THICKNESS_RATIO


def _load_fonts() -> str:
    """Register bundled Cantarell fonts with Qt and return active family name."""
    loaded_families: List[str] = []
    for fname in ("Cantarell-Regular.otf", "Cantarell-Bold.otf", "Cantarell-ExtraBold.otf"):
        fpath = FONTS_DIR / fname
        if fpath.exists():
            fid = QFontDatabase.addApplicationFont(str(fpath))
            if fid >= 0:
                loaded_families.extend(QFontDatabase.applicationFontFamilies(fid))
    return loaded_families[0] if loaded_families else BRAND_FONT_FAMILY


def _make_font(family: str, px: float, weight: int = QFont.Bold) -> QFont:
    font = QFont(family)
    font.setPixelSize(max(8, int(round(px))))
    font.setWeight(weight)
    return font


def _new_canvas(width: int, height: int, transparent: bool = True) -> QImage:
    img = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
    if transparent:
        img.fill(Qt.transparent)
    else:
        img.fill(QColor(COLOR_BG_OBSIDIAN))
    return img


def _save_qimage(img: QImage, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(path), "PNG")


def _draw_ambient_backdrop(painter: QPainter, w: float, h: float, glow_cx: float, glow_cy: float) -> None:
    """Draw SMOL's deep obsidian backdrop with subtle indigo/cyan glows and dot grid."""
    bg_grad = QLinearGradient(0.0, 0.0, w, h)
    bg_grad.setColorAt(0.0, QColor("#101117"))
    bg_grad.setColorAt(0.55, QColor(COLOR_BG_OBSIDIAN))
    bg_grad.setColorAt(1.0, QColor("#171926"))
    painter.fillRect(QRectF(0.0, 0.0, w, h), bg_grad)

    # Primary indigo glow behind hero mark
    g1 = QRadialGradient(QPointF(glow_cx, glow_cy), max(w, h) * 0.45)
    g1.setColorAt(0.0, QColor(99, 102, 241, 78))
    g1.setColorAt(0.5, QColor(56, 189, 248, 26))
    g1.setColorAt(1.0, QColor(19, 20, 26, 0))
    painter.fillRect(QRectF(0.0, 0.0, w, h), g1)

    # Secondary cyan rim glow
    g2 = QRadialGradient(QPointF(w * 0.88, h * 0.16), max(w, h) * 0.36)
    g2.setColorAt(0.0, QColor(56, 189, 248, 42))
    g2.setColorAt(1.0, QColor(19, 20, 26, 0))
    painter.fillRect(QRectF(0.0, 0.0, w, h), g2)

    # Subtle dot matrix
    painter.setPen(QPen(QColor(148, 163, 184, 24), 1.4))
    step = max(24, int(round(min(w, h) / 16.0)))
    for gx in range(step // 2, int(w), step):
        for gy in range(step // 2, int(h), step):
            painter.drawPoint(gx, gy)


def _draw_donut_emblem(
    painter: QPainter,
    cx: float,
    cy: float,
    radius: float,
    thickness: Optional[float] = None,
    *,
    with_glow: bool = True,
    with_center_fill: bool = True,
    with_center_text: Optional[str] = None,
    with_sub_text: Optional[str] = None,
    font_family: str = BRAND_FONT_FAMILY,
    outer_rim: bool = False,
) -> None:
    """Render the signature SMOL donut emblem matching DonutOverlay geometry & palette."""
    painter.save()
    stroke_w = canonical_thickness(radius) if thickness is None else float(thickness)

    if with_glow:
        halo_r = radius + stroke_w * 0.95
        halo = QRadialGradient(QPointF(cx, cy), halo_r)
        halo.setColorAt(0.0, QColor(99, 102, 241, 96))
        halo.setColorAt(0.65, QColor(56, 189, 248, 38))
        halo.setColorAt(1.0, QColor(56, 189, 248, 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(QPointF(cx, cy), halo_r, halo_r)

    inner_r = max(4.0, radius - stroke_w * CANONICAL_INNER_FILL_FACTOR)
    if with_center_fill:
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(COLOR_DONUT_CORE))
        painter.drawEllipse(QPointF(cx, cy), inner_r, inner_r)

    if outer_rim:
        # Crisp hairline rim outside the ring stroke so light/dark system trays stay legible
        # without altering the visible ring thickness or hole proportion.
        rim_r = radius + stroke_w * 0.5 + max(1.5, stroke_w * 0.08)
        painter.setPen(QPen(QColor(19, 20, 26, 220), max(2.0, stroke_w * 0.12)))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(QPointF(cx, cy), rim_r, rim_r)

    ring_rect = QRectF(cx - radius, cy - radius, radius * 2.0, radius * 2.0)

    # Faint track matching DonutOverlay
    painter.setPen(QPen(QColor(255, 255, 255, 32), stroke_w, Qt.SolidLine, Qt.RoundCap))
    painter.setBrush(Qt.NoBrush)
    painter.drawEllipse(ring_rect)

    # Signature DonutOverlay conical sweep (#6366F1 -> #38BDF8 -> #6366F1)
    grad = QConicalGradient(QPointF(cx, cy), 42.0)
    grad.setColorAt(0.00, QColor(COLOR_INDIGO))
    grad.setColorAt(0.50, QColor(COLOR_CYAN))
    grad.setColorAt(1.00, QColor(COLOR_INDIGO))

    ring_pen = QPen(grad, stroke_w, Qt.SolidLine, Qt.RoundCap)
    painter.setPen(ring_pen)
    painter.drawEllipse(ring_rect)

    if with_center_text:
        painter.setPen(QColor(COLOR_TEXT_LIGHT))
        if with_sub_text:
            title_f = _make_font(font_family, inner_r * 0.52, QFont.ExtraBold)
            painter.setFont(title_f)
            painter.drawText(
                QRectF(cx - inner_r * 0.9, cy - inner_r * 0.58, inner_r * 1.8, inner_r * 0.72),
                Qt.AlignCenter,
                with_center_text,
            )
            sub_f = _make_font(font_family, inner_r * 0.30, QFont.DemiBold)
            painter.setFont(sub_f)
            painter.setPen(QColor(203, 213, 225, 215))
            painter.drawText(
                QRectF(cx - inner_r * 0.9, cy + inner_r * 0.04, inner_r * 1.8, inner_r * 0.48),
                Qt.AlignCenter,
                with_sub_text,
            )
        else:
            title_f = _make_font(font_family, inner_r * 0.54, QFont.ExtraBold)
            painter.setFont(title_f)
            painter.drawText(
                QRectF(cx - inner_r * 0.9, cy - inner_r * 0.45, inner_r * 1.8, inner_r * 0.9),
                Qt.AlignCenter,
                with_center_text,
            )

    painter.restore()


def _draw_radial_petals_demo(
    painter: QPainter,
    cx: float,
    cy: float,
    r_in: float,
    r_out: float,
    font_family: str,
    highlight_idx: int = 1,
) -> None:
    """Render SMOL's 6 signature radial target-size petals around a donut."""
    labels = ["50 KB", "100 KB", "200 KB", "500 KB", "1 MB", "Smallest"]
    count = len(labels)
    step = 360.0 / float(count)
    gap = 5.5
    span = step - gap

    painter.save()
    for idx, label in enumerate(labels):
        is_hl = idx == highlight_idx
        is_branch = idx == count - 1
        ri = r_in + (3.0 if is_hl else 0.0)
        ro = r_out + (10.0 if is_hl else 0.0)
        start_cw = idx * step + gap / 2.0
        qt_start_ccw = 90.0 - start_cw

        outer_rect = QRectF(cx - ro, cy - ro, ro * 2.0, ro * 2.0)
        inner_rect = QRectF(cx - ri, cy - ri, ri * 2.0, ri * 2.0)

        path = QPainterPath()
        start_rad = math.radians(start_cw - 90.0)
        path.moveTo(cx + ri * math.cos(start_rad), cy + ri * math.sin(start_rad))
        path.arcTo(outer_rect, qt_start_ccw, -span)
        path.arcTo(inner_rect, qt_start_ccw - span, span)
        path.closeSubpath()

        if is_hl:
            fill = QColor(78, 86, 216, 225)
            border = QColor(129, 140, 248, 250)
        elif is_branch:
            fill = QColor(20, 38, 46, 205)
            border = QColor(56, 189, 248, 175)
        else:
            fill = QColor(24, 27, 39, 210)
            border = QColor(99, 102, 241, 150)

        painter.setPen(QPen(border, 2.2 if is_hl else 1.5))
        painter.setBrush(fill)
        painter.drawPath(path)

        mid_rad = math.radians((start_cw + span / 2.0) - 90.0)
        lr = (ri + ro) / 2.0
        lx = cx + lr * math.cos(mid_rad)
        ly = cy + lr * math.sin(mid_rad)

        painter.setPen(QColor(COLOR_TEXT_LIGHT))
        f = _make_font(font_family, max(10.0, (ro - ri) * 0.21), QFont.Bold)
        painter.setFont(f)
        box_w = max(90.0, (ro - ri) * 1.6)
        box_h = max(32.0, (ro - ri) * 0.6)
        painter.drawText(
            QRectF(lx - box_w / 2.0, ly - box_h / 2.0, box_w, box_h),
            Qt.AlignCenter,
            label,
        )
    painter.restore()


def _draw_pill_badge(
    painter: QPainter,
    x: float,
    y: float,
    text: str,
    font: QFont,
    accent: str = COLOR_INDIGO,
) -> float:
    """Draw a rounded pill badge at (x, y) and return its width."""
    painter.save()
    painter.setFont(font)
    fm = QFontMetricsF(font)
    pad_x = 16.0
    h = fm.height() + 12.0
    w = fm.horizontalAdvance(text) + pad_x * 2.0
    rect = QRectF(x, y, w, h)

    bg = QColor(27, 29, 42, 220)
    border = QColor(accent)
    border.setAlpha(155)
    painter.setPen(QPen(border, 1.4))
    painter.setBrush(bg)
    painter.drawRoundedRect(rect, h / 2.0, h / 2.0)

    painter.setPen(QColor(COLOR_TEXT_LIGHT))
    painter.drawText(rect, Qt.AlignCenter, text)
    painter.restore()
    return w


def _draw_wordmark_lockup(
    painter: QPainter,
    x: float,
    cy: float,
    donut_r: float,
    dark_bg: bool,
    font_family: str,
    subtitle: Optional[str] = None,
) -> None:
    """Draw the horizontal SMOL donut mark + wordmark lockup."""
    _draw_donut_emblem(
        painter,
        x + donut_r,
        cy,
        radius=donut_r,
        with_glow=dark_bg,
        with_center_fill=True,
        font_family=font_family,
    )

    text_x = x + donut_r * 2.38
    word_px = donut_r * 1.42
    word_font = _make_font(font_family, word_px, QFont.ExtraBold)
    word_font.setLetterSpacing(QFont.PercentageSpacing, 104)
    painter.setFont(word_font)

    if dark_bg:
        grad = QLinearGradient(text_x, cy - word_px * 0.5, text_x + word_px * 3.2, cy + word_px * 0.5)
        grad.setColorAt(0.0, QColor(COLOR_TEXT_LIGHT))
        grad.setColorAt(0.68, QColor("#E0E7FF"))
        grad.setColorAt(1.0, QColor(COLOR_CYAN))
        painter.setPen(QPen(grad, 1.0))
    else:
        painter.setPen(QColor(COLOR_TEXT_DARK))

    if subtitle:
        painter.drawText(
            QRectF(text_x, cy - word_px * 0.85, 600.0, word_px * 1.05),
            Qt.AlignLeft | Qt.AlignVCenter,
            "SMOL",
        )
        sub_font = _make_font(font_family, donut_r * 0.44, QFont.DemiBold)
        painter.setFont(sub_font)
        painter.setPen(QColor(COLOR_TEXT_MUTED if dark_bg else COLOR_TEXT_DARK_MUTED))
        painter.drawText(
            QRectF(text_x + 2.0, cy + word_px * 0.14, 600.0, donut_r * 0.72),
            Qt.AlignLeft | Qt.AlignVCenter,
            subtitle,
        )
    else:
        painter.drawText(
            QRectF(text_x, cy - word_px * 0.58, 600.0, word_px * 1.16),
            Qt.AlignLeft | Qt.AlignVCenter,
            "SMOL",
        )


def generate_icons(font_family: str) -> None:
    """Generate PNG, ICO, and SVG application and tray icons with canonical 13:42 donut geometry."""
    # 1. Pure donut ring mark (transparent, 512x512)
    ring_img = _new_canvas(512, 512, transparent=True)
    p = QPainter(ring_img)
    p.setRenderHint(QPainter.Antialiasing, True)
    _draw_donut_emblem(p, 256.0, 256.0, 176.0, with_glow=True, with_center_fill=True)
    p.end()
    _save_qimage(ring_img, ICONS_DIR / "smol_donut_ring.png")

    # 2. High-contrast tray icon (256x256, canonical proportions + crisp outer hairline)
    tray_img = _new_canvas(256, 256, transparent=True)
    p = QPainter(tray_img)
    p.setRenderHint(QPainter.Antialiasing, True)
    _draw_donut_emblem(
        p,
        128.0,
        128.0,
        88.0,
        with_glow=False,
        with_center_fill=True,
        outer_rim=True,
    )
    p.end()
    _save_qimage(tray_img, ICONS_DIR / "smol_tray.png")

    # 3. Rounded-squircle App Icon (512x512 + scaled variants + Windows .ico)
    app_512 = _new_canvas(512, 512, transparent=True)
    p = QPainter(app_512)
    p.setRenderHint(QPainter.Antialiasing, True)
    card_rect = QRectF(24.0, 24.0, 464.0, 464.0)
    card_bg = QLinearGradient(24.0, 24.0, 488.0, 488.0)
    card_bg.setColorAt(0.0, QColor("#1A1C28"))
    card_bg.setColorAt(1.0, QColor("#101117"))
    p.setPen(QPen(QColor(129, 140, 248, 120), 4.0))
    p.setBrush(card_bg)
    p.drawRoundedRect(card_rect, 110.0, 110.0)
    _draw_donut_emblem(
        p,
        256.0,
        256.0,
        138.0,
        with_glow=True,
        with_center_fill=True,
        font_family=font_family,
    )
    p.end()
    _save_qimage(app_512, ICONS_DIR / "smol_app_icon.png")

    for sz in (256, 128, 64, 48, 32, 24, 16):
        scaled = app_512.scaled(sz, sz, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        _save_qimage(scaled, ICONS_DIR / f"smol_app_icon_{sz}.png")

    # Build multi-size smol.ico via Pillow using BMP/DIB frames for universal Windows 7/10/11 Explorer compatibility
    pil_icon = Image.open(str(ICONS_DIR / "smol_app_icon.png")).convert("RGBA")
    pil_icon.save(
        str(ICONS_DIR / "smol.ico"),
        format="ICO",
        bitmap_format="bmp",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )

    # 4. Crisp vector SVG mark (canonical r=138, stroke=138*(13/42)=42.71, inner_r=118.78)
    svg_r = 138.0
    svg_sw = round(canonical_thickness(svg_r), 2)
    svg_inner = round(svg_r - svg_sw * CANONICAL_INNER_FILL_FACTOR, 2)
    svg_mark = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="512" height="512">
  <defs>
    <radialGradient id="smolGlow" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="#6366F1" stop-opacity="0.38"/>
      <stop offset="65%" stop-color="#38BDF8" stop-opacity="0.15"/>
      <stop offset="100%" stop-color="#38BDF8" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="smolGradA" x1="15%" y1="15%" x2="85%" y2="85%">
      <stop offset="0%" stop-color="#6366F1"/>
      <stop offset="100%" stop-color="#38BDF8"/>
    </linearGradient>
    <linearGradient id="cardBg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#1A1C28"/>
      <stop offset="100%" stop-color="#101117"/>
    </linearGradient>
  </defs>
  <rect x="24" y="24" width="464" height="464" rx="110" fill="url(#cardBg)" stroke="#818CF8" stroke-opacity="0.45" stroke-width="4"/>
  <circle cx="256" cy="256" r="{round(svg_r + svg_sw * 0.95, 2)}" fill="url(#smolGlow)"/>
  <circle cx="256" cy="256" r="{svg_inner}" fill="#14182A"/>
  <circle cx="256" cy="256" r="{svg_r}" fill="none" stroke="#FFFFFF" stroke-opacity="0.12" stroke-width="{svg_sw}"/>
  <circle cx="256" cy="256" r="{svg_r}" fill="none" stroke="url(#smolGradA)" stroke-width="{svg_sw}"/>
</svg>
"""
    (ICONS_DIR / "smol_mark.svg").write_text(svg_mark, encoding="utf-8")


def generate_brand_lockups(font_family: str) -> None:
    """Generate dark & light horizontal wordmark lockups and README hero banner."""
    # Wordmarks (480x140)
    for dark_bg, fname in ((True, "smol_wordmark_dark.png"), (False, "smol_wordmark_light.png")):
        img = _new_canvas(480, 140, transparent=True)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        _draw_wordmark_lockup(
            p,
            x=20.0,
            cy=70.0,
            donut_r=42.0,
            dark_bg=dark_bg,
            font_family=font_family,
            subtitle="Local File Compressor",
        )
        p.end()
        _save_qimage(img, BRAND_DIR / fname)

    # Vector wordmark SVGs (canonical 13:42 donut proportions)
    wm_r = 46.0
    wm_sw = round(canonical_thickness(wm_r), 2)
    wm_inner = round(wm_r - wm_sw * CANONICAL_INNER_FILL_FACTOR, 2)
    for dark_bg, fname in ((True, "smol_wordmark_dark.svg"), (False, "smol_wordmark_light.svg")):
        word_fill = "#F8FAFC" if dark_bg else "#0F172A"
        sub_fill = "#94A3B8" if dark_bg else "#475569"
        svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 160" width="640" height="160">
  <defs>
    <linearGradient id="ring" x1="15%" y1="15%" x2="85%" y2="85%">
      <stop offset="0%" stop-color="#6366F1"/>
      <stop offset="100%" stop-color="#38BDF8"/>
    </linearGradient>
  </defs>
  <circle cx="80" cy="80" r="{wm_inner}" fill="#14182A"/>
  <circle cx="80" cy="80" r="{wm_r}" fill="none" stroke="#FFFFFF" stroke-opacity="0.12" stroke-width="{wm_sw}"/>
  <circle cx="80" cy="80" r="{wm_r}" fill="none" stroke="url(#ring)" stroke-width="{wm_sw}"/>
  <text x="156" y="88" font-family="Cantarell, Inter, Segoe UI, sans-serif" font-weight="800" font-size="68" letter-spacing="2" fill="{word_fill}">SMOL</text>
  <text x="158" y="122" font-family="Cantarell, Inter, Segoe UI, sans-serif" font-weight="600" font-size="22" fill="{sub_fill}">Local File Compressor</text>
</svg>
"""
        (BRAND_DIR / fname).write_text(svg, encoding="utf-8")

    # Hero Banner (1280x420)
    banner = _new_canvas(1280, 420, transparent=False)
    p = QPainter(banner)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    _draw_ambient_backdrop(p, 1280.0, 420.0, 270.0, 210.0)

    # Border frame
    p.setPen(QPen(QColor(99, 102, 241, 70), 2.0))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(1.0, 1.0, 1278.0, 418.0), 20.0, 20.0)

    # Left: Radial Donut Illustration (canonical DonutOverlay proportions)
    donut_cx, donut_cy = 270.0, 210.0
    banner_r = 50.0
    _draw_radial_petals_demo(
        p,
        donut_cx,
        donut_cy,
        banner_r * CANONICAL_PETAL_INNER_RATIO,
        banner_r * 3.04,
        font_family=font_family,
        highlight_idx=1,
    )
    _draw_donut_emblem(
        p,
        donut_cx,
        donut_cy,
        radius=banner_r,
        with_glow=True,
        with_center_fill=True,
        with_center_text="100 KB",
        with_sub_text="Drop file",
        font_family=font_family,
    )

    # Right: Brand Wordmark + Tagline + Badges
    rx = 505.0
    title_f = _make_font(font_family, 76.0, QFont.ExtraBold)
    title_f.setLetterSpacing(QFont.PercentageSpacing, 104)
    p.setFont(title_f)
    t_grad = QLinearGradient(rx, 80.0, rx + 300.0, 160.0)
    t_grad.setColorAt(0.0, QColor(COLOR_TEXT_LIGHT))
    t_grad.setColorAt(0.75, QColor("#E0E7FF"))
    t_grad.setColorAt(1.0, QColor(COLOR_CYAN))
    p.setPen(QPen(t_grad, 1.0))
    p.drawText(QRectF(rx, 66.0, 720.0, 92.0), Qt.AlignLeft | Qt.AlignVCenter, "SMOL")

    tag_f = _make_font(font_family, 28.0, QFont.Bold)
    p.setFont(tag_f)
    p.setPen(QColor(COLOR_IRIS))
    p.drawText(QRectF(rx, 158.0, 720.0, 40.0), Qt.AlignLeft | Qt.AlignVCenter, "Hold. Drag. Drop. SMOL.")

    desc_f = _make_font(font_family, 19.0, QFont.Normal)
    p.setFont(desc_f)
    p.setPen(QColor(COLOR_TEXT_MUTED))
    p.drawText(
        QRectF(rx, 208.0, 710.0, 62.0),
        Qt.AlignLeft | Qt.TextWordWrap,
        "Local-first desktop file compressor. Zero cloud uploads, strict size targets, and your originals are never overwritten.",
    )

    badge_f = _make_font(font_family, 14.0, QFont.Bold)
    bx = rx
    by = 294.0
    for label, acc in (
        ("Images (JPG / PNG / WEBP / AVIF / GIF / TIFF)", COLOR_INDIGO),
        ("PDF (Ghostscript)", COLOR_CYAN),
        ("Office & EPUB", COLOR_IRIS),
        ("Audio & Video", COLOR_EMERALD),
        ("ZIP", COLOR_CYAN),
    ):
        fm = QFontMetricsF(badge_f)
        est_w = fm.horizontalAdvance(label) + 34.0
        if bx + est_w > 1225.0:
            bx = rx
            by += 40.0
        w_used = _draw_pill_badge(p, bx, by, label, badge_f, accent=acc)
        bx += w_used + 10.0

    p.end()
    _save_qimage(banner, BRAND_DIR / "smol_hero_banner.png")


def generate_social_assets(font_family: str) -> None:
    """Generate GitHub, X (Twitter), and Instagram brand assets."""
    # 1. GitHub Social Preview (1280x640)
    gh = _new_canvas(1280, 640, transparent=False)
    p = QPainter(gh)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    _draw_ambient_backdrop(p, 1280.0, 640.0, 340.0, 320.0)

    _draw_radial_petals_demo(p, 340.0, 320.0, 66.0 * CANONICAL_PETAL_INNER_RATIO, 198.0, font_family=font_family, highlight_idx=2)
    _draw_donut_emblem(
        p,
        340.0,
        320.0,
        radius=66.0,
        with_glow=True,
        with_center_fill=True,
        with_center_text="200 KB",
        with_sub_text="Drop file",
        font_family=font_family,
    )

    rx = 610.0
    title_f = _make_font(font_family, 96.0, QFont.ExtraBold)
    title_f.setLetterSpacing(QFont.PercentageSpacing, 104)
    p.setFont(title_f)
    p.setPen(QColor(COLOR_TEXT_LIGHT))
    p.drawText(QRectF(rx, 150.0, 600.0, 112.0), Qt.AlignLeft | Qt.AlignVCenter, "SMOL")

    tag_f = _make_font(font_family, 34.0, QFont.Bold)
    p.setFont(tag_f)
    p.setPen(QColor(COLOR_CYAN))
    p.drawText(QRectF(rx, 266.0, 600.0, 48.0), Qt.AlignLeft | Qt.AlignVCenter, "Hold. Drag. Drop. SMOL.")

    desc_f = _make_font(font_family, 22.0, QFont.Normal)
    p.setFont(desc_f)
    p.setPen(QColor(COLOR_TEXT_MUTED))
    p.drawText(
        QRectF(rx, 332.0, 580.0, 90.0),
        Qt.AlignLeft | Qt.TextWordWrap,
        "Fast offline compression for images, PDFs, Office docs, media & archives.",
    )

    badge_f = _make_font(font_family, 16.0, QFont.Bold)
    bx = rx
    for label, acc in (("100% Offline", COLOR_EMERALD), ("Open Source", COLOR_INDIGO), ("Python + PyQt5", COLOR_CYAN)):
        bx += _draw_pill_badge(p, bx, 444.0, label, badge_f, accent=acc) + 12.0
    p.end()
    _save_qimage(gh, SOCIAL_DIR / "github_social_preview.png")

    # 2. X / Twitter Profile Avatar (400x400) & Instagram Profile Avatar (320x320)
    for size, out_name in ((400, "x_profile_400x400.png"), (320, "instagram_profile_320x320.png")):
        av = _new_canvas(size, size, transparent=False)
        p = QPainter(av)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        _draw_ambient_backdrop(p, float(size), float(size), size * 0.5, size * 0.5)
        _draw_donut_emblem(
            p,
            size * 0.5,
            size * 0.5,
            radius=size * 0.28,
            with_glow=True,
            with_center_fill=True,
            with_center_text="SMOL",
            font_family=font_family,
        )
        p.end()
        _save_qimage(av, SOCIAL_DIR / out_name)

    # 3. X / Twitter Header Banner (1500x500)
    xh = _new_canvas(1500, 500, transparent=False)
    p = QPainter(xh)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    _draw_ambient_backdrop(p, 1500.0, 500.0, 960.0, 250.0)
    # Keep bottom-left clear for X's avatar circle; place lockup & donut cleanly in center-right
    _draw_wordmark_lockup(
        p,
        x=320.0,
        cy=235.0,
        donut_r=64.0,
        dark_bg=True,
        font_family=font_family,
        subtitle="Hold. Drag. Drop. SMOL.",
    )
    _draw_radial_petals_demo(p, 1210.0, 250.0, 54.0 * CANONICAL_PETAL_INNER_RATIO, 162.0, font_family=font_family, highlight_idx=0)
    _draw_donut_emblem(
        p,
        1210.0,
        250.0,
        radius=54.0,
        with_glow=True,
        with_center_fill=True,
        with_center_text="50 KB",
        with_sub_text="Drop file",
        font_family=font_family,
    )
    p.end()
    _save_qimage(xh, SOCIAL_DIR / "x_header_1500x500.png")

    # 4. Instagram Square Feature Card (1080x1080)
    ig_sq = _new_canvas(1080, 1080, transparent=False)
    p = QPainter(ig_sq)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    _draw_ambient_backdrop(p, 1080.0, 1080.0, 540.0, 440.0)

    _draw_radial_petals_demo(p, 540.0, 430.0, 82.0 * CANONICAL_PETAL_INNER_RATIO, 246.0, font_family=font_family, highlight_idx=1)
    _draw_donut_emblem(
        p,
        540.0,
        430.0,
        radius=82.0,
        with_glow=True,
        with_center_fill=True,
        with_center_text="100 KB",
        with_sub_text="Target met",
        font_family=font_family,
    )

    p.setFont(_make_font(font_family, 82.0, QFont.ExtraBold))
    p.setPen(QColor(COLOR_TEXT_LIGHT))
    p.drawText(QRectF(90.0, 725.0, 900.0, 96.0), Qt.AlignCenter, "SMOL")

    p.setFont(_make_font(font_family, 32.0, QFont.Bold))
    p.setPen(QColor(COLOR_CYAN))
    p.drawText(QRectF(90.0, 822.0, 900.0, 46.0), Qt.AlignCenter, "Hold. Drag. Drop. SMOL.")

    p.setFont(_make_font(font_family, 22.0, QFont.Normal))
    p.setPen(QColor(COLOR_TEXT_MUTED))
    p.drawText(
        QRectF(120.0, 880.0, 840.0, 80.0),
        Qt.AlignCenter | Qt.TextWordWrap,
        "Local-first compression for Images, PDFs, Office Docs, Media & ZIPs.",
    )
    p.end()
    _save_qimage(ig_sq, SOCIAL_DIR / "instagram_post_1080x1080.png")

    # 5. Instagram Vertical Story Card (1080x1920)
    ig_st = _new_canvas(1080, 1920, transparent=False)
    p = QPainter(ig_st)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    _draw_ambient_backdrop(p, 1080.0, 1920.0, 540.0, 840.0)

    p.setFont(_make_font(font_family, 98.0, QFont.ExtraBold))
    p.setPen(QColor(COLOR_TEXT_LIGHT))
    p.drawText(QRectF(80.0, 260.0, 920.0, 120.0), Qt.AlignCenter, "SMOL")

    p.setFont(_make_font(font_family, 36.0, QFont.Bold))
    p.setPen(QColor(COLOR_IRIS))
    p.drawText(QRectF(80.0, 385.0, 920.0, 54.0), Qt.AlignCenter, "Hold. Drag. Drop. SMOL.")

    _draw_radial_petals_demo(p, 540.0, 840.0, 94.0 * CANONICAL_PETAL_INNER_RATIO, 282.0, font_family=font_family, highlight_idx=2)
    _draw_donut_emblem(
        p,
        540.0,
        840.0,
        radius=94.0,
        with_glow=True,
        with_center_fill=True,
        with_center_text="200 KB",
        with_sub_text="-68%",
        font_family=font_family,
    )

    card_y = 1230.0
    step_f_title = _make_font(font_family, 28.0, QFont.Bold)
    step_f_desc = _make_font(font_family, 22.0, QFont.Normal)
    for title_txt, desc_txt in (
        ("1. Hold Trigger + Drag", "Summon the floating donut right at your cursor"),
        ("2. Pick a Target Ring", "50 KB – 1 MB, Smallest, or Custom size"),
        ("3. 100% Local & Safe", "Zero uploads — originals are never overwritten"),
    ):
        card_r = QRectF(120.0, card_y, 840.0, 124.0)
        p.setPen(QPen(QColor(COLOR_BORDER), 2.0))
        p.setBrush(QColor(27, 29, 38, 230))
        p.drawRoundedRect(card_r, 20.0, 20.0)
        p.setFont(step_f_title)
        p.setPen(QColor(COLOR_TEXT_LIGHT))
        p.drawText(QRectF(156.0, card_y + 18.0, 768.0, 42.0), Qt.AlignLeft | Qt.AlignVCenter, title_txt)
        p.setFont(step_f_desc)
        p.setPen(QColor(COLOR_TEXT_MUTED))
        p.drawText(QRectF(156.0, card_y + 62.0, 768.0, 42.0), Qt.AlignLeft | Qt.AlignVCenter, desc_txt)
        card_y += 148.0
    p.end()
    _save_qimage(ig_st, SOCIAL_DIR / "instagram_story_1080x1920.png")


def generate_brand_guidelines() -> None:
    """Write brand_guidelines.md documenting SMOL's visual identity and assets."""
    doc = """# SMOL Brand Identity & Asset Guidelines

## 1. Brand Essence
**SMOL** (*Hold. Drag. Drop. SMOL.*) is a fast, local-first desktop file-compression utility built around a signature floating radial donut target.

## 2. Color Palette

| Token | Hex | Usage |
| --- | --- | --- |
| **Obsidian Canvas** | `#13141A` | Primary dark window & banner canvas |
| **Slate Card** | `#1B1D26` | Elevated panels, cards, and radial petals |
| **Donut Core** | `#14182A` | Center hole backdrop inside the floating donut |
| **SMOL Indigo** | `#6366F1` | Primary brand accent, buttons, active states |
| **Iris Highlight** | `#818CF8` | Hover rings, active borders, gradient midpoint |
| **Sky Cyan** | `#38BDF8` | Secondary gradient sweep & active target rings |
| **Bright Cyan** | `#22D3EE` | Progress arc & luminous highlights |
| **Emerald Success** | `#10B981` | Compression success & savings indicators |
| **Crisp White** | `#F8FAFC` | Primary dark-mode typography |
| **Muted Slate** | `#94A3B8` | Secondary captions & labels |

## 3. Canonical Donut Geometry (`DonutOverlay` Parity)
- **Ring Thickness-to-Radius Ratio**: `13 : 42` (`≈ 0.3095`) matching `DonutOverlay._CORE_THICKNESS / DonutOverlay._CORE_RADIUS`
- **Inner Core Backdrop**: `radius - thickness * 0.45` (`#14182A`)
- **Conical Ring Gradient**: `#6366F1` (SMOL Indigo) ↔ `#38BDF8` (Sky Cyan) over a `rgba(255, 255, 255, 32)` track

## 4. Typography
- **Brand Font**: **Cantarell** (SIL Open Font License 1.1, bundled in `assets/fonts/`)
  - **Wordmark (`SMOL`)**: `Cantarell ExtraBold`, uppercase, +4% tracking
  - **Headings / Badges**: `Cantarell Bold`
  - **Body / Taglines**: `Cantarell Regular`

## 4. Asset Inventory
- `assets/fonts/` — Bundled `Cantarell` OTF family + `OFL-1.1.txt`
- `assets/icons/` — `smol_app_icon.png` (512/256/128/64/32), `smol_tray.png`, `smol_donut_ring.png`, `smol.ico`, `smol_mark.svg`
- `assets/brand/` — `smol_wordmark_dark.{png,svg}`, `smol_wordmark_light.{png,svg}`, `smol_hero_banner.png`, `brand_guidelines.md`
- `assets/social/` — `github_social_preview.png` (1280×640), `x_profile_400x400.png`, `x_header_1500x500.png`, `instagram_profile_320x320.png`, `instagram_post_1080x1080.png`, `instagram_story_1080x1920.png`

Regenerate all raster/vector brand assets reproducibly via:
```bash
QT_QPA_PLATFORM=offscreen ./venv/bin/python build/scripts/generate_assets.py
```
"""
    (BRAND_DIR / "brand_guidelines.md").write_text(doc, encoding="utf-8")


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    _ = app
    font_family = _load_fonts()
    generate_icons(font_family)
    generate_brand_lockups(font_family)
    generate_social_assets(font_family)
    generate_brand_guidelines()
    print(f"Generated SMOL brand assets under {ASSETS_DIR} using font '{font_family}'.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
