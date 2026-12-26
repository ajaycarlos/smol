#!/usr/bin/env python3
"""Generate Microsoft Store MSIX visual assets for SMOL.

Produces all required base logos and scale/targetsize variants under
``packaging/msix/Assets/`` from the repository's existing brand assets:
  - Square44x44Logo.png (+ scale-100/125/150/200/400 and targetsize-16/24/32/48/256)
  - Square150x150Logo.png (+ scale-100/125/150/200/400)
  - Wide310x150Logo.png (+ scale-100/125/150/200/400)
  - StoreLogo.png (50x50 + scale-100/125/150/200/400)

Usage:
    python packaging/msix/generate_msix_assets.py
"""

from pathlib import Path
from typing import Tuple

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[2]
APP_ICON_PATH = REPO_ROOT / "assets" / "icons" / "smol_app_icon.png"
WORDMARK_DARK_PATH = REPO_ROOT / "assets" / "brand" / "smol_wordmark_dark.png"
OUT_DIR = Path(__file__).resolve().parent / "Assets"

# Canonical SMOL obsidian canvas color (matches AppxManifest BackgroundColor)
BG_OBSIDIAN_RGBA = (19, 20, 26, 255)  # #13141A

# Pillow >= 9.1 uses Image.Resampling.LANCZOS; older Pillow uses Image.LANCZOS
RESAMPLE_LANCZOS = getattr(getattr(Image, "Resampling", Image), "LANCZOS")

# Standard Windows Store / MSIX scale factors
SCALE_FACTORS = (
    ("scale-100", 1.0),
    ("scale-125", 1.25),
    ("scale-150", 1.5),
    ("scale-200", 2.0),
    ("scale-400", 4.0),
)

TARGET_SIZES = (16, 24, 32, 48, 256)
STORE_DISPLAY_SIZES = (300, 150, 71)


def _scaled_dim(base_w: int, base_h: int, factor: float) -> Tuple[int, int]:
    return int(base_w * factor + 0.5), int(base_h * factor + 0.5)


def _save_resized(src: Image.Image, size: Tuple[int, int], dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    resized = src.resize(size, RESAMPLE_LANCZOS)
    resized.save(dest, format="PNG")


def _build_full_bleed_square(app_icon: Image.Image) -> Image.Image:
    """Extract a borderless, full-bleed square master from ``smol_app_icon.png``.

    Crops cleanly inside the rounded-squircle stroke and transparent corner
    padding (58..454 on a 512px canvas) so Store tiles and display images have
    edge-to-edge dark gradient coverage with identical centered donut geometry.
    """
    if app_icon.width != app_icon.height:
        raise ValueError(f"Expected square app icon, got {app_icon.size}")
    inset = max(0, int(round(app_icon.width * (58.0 / 512.0))))
    if inset * 2 >= app_icon.width:
        raise ValueError(f"Invalid crop inset {inset} for icon width {app_icon.width}")
    return app_icon.crop((inset, inset, app_icon.width - inset, app_icon.height - inset))


def _build_wide_master(wordmark: Image.Image, width: int = 1240, height: int = 600) -> Image.Image:
    """Compose a centered dark-obsidian wide tile from the SMOL dark wordmark."""
    canvas = Image.new("RGBA", (width, height), BG_OBSIDIAN_RGBA)
    max_w = int(width * 0.80)
    max_h = int(height * 0.62)
    scale = min(max_w / float(wordmark.width), max_h / float(wordmark.height))
    target_w = max(1, int(round(wordmark.width * scale)))
    target_h = max(1, int(round(wordmark.height * scale)))
    fg = wordmark.resize((target_w, target_h), RESAMPLE_LANCZOS)
    offset = ((width - target_w) // 2, (height - target_h) // 2)
    canvas.alpha_composite(fg, dest=offset)
    return canvas


def generate_msix_assets(out_dir: Path = OUT_DIR) -> int:
    """Generate all MSIX Store assets and return the number of files written."""
    if not APP_ICON_PATH.exists():
        raise FileNotFoundError(f"Missing source app icon: {APP_ICON_PATH}")
    if not WORDMARK_DARK_PATH.exists():
        raise FileNotFoundError(f"Missing source wordmark: {WORDMARK_DARK_PATH}")

    out_dir.mkdir(parents=True, exist_ok=True)
    written = 0

    with Image.open(APP_ICON_PATH) as raw_icon, Image.open(WORDMARK_DARK_PATH) as raw_wordmark:
        app_icon = raw_icon.convert("RGBA")
        full_bleed_square = _build_full_bleed_square(app_icon)
        wordmark = raw_wordmark.convert("RGBA")
        wide_master = _build_wide_master(wordmark)

        square_specs = (
            ("Square44x44Logo", 44, 44, app_icon),
            ("Square150x150Logo", 150, 150, full_bleed_square),
            ("StoreLogo", 50, 50, full_bleed_square),
        )

        for stem, base_w, base_h, square_src in square_specs:
            _save_resized(square_src, (base_w, base_h), out_dir / f"{stem}.png")
            written += 1
            for suffix, factor in SCALE_FACTORS:
                dim = _scaled_dim(base_w, base_h, factor)
                _save_resized(square_src, dim, out_dir / f"{stem}.{suffix}.png")
                written += 1

        # Taskbar / Explorer targetsize & unplated variants for Square44x44Logo
        for sz in TARGET_SIZES:
            _save_resized(
                app_icon,
                (sz, sz),
                out_dir / f"Square44x44Logo.targetsize-{sz}.png",
            )
            _save_resized(
                app_icon,
                (sz, sz),
                out_dir / f"Square44x44Logo.targetsize-{sz}_altform-unplated.png",
            )
            written += 2

        # Wide310x150Logo + scale variants
        _save_resized(wide_master, (310, 150), out_dir / "Wide310x150Logo.png")
        written += 1
        for suffix, factor in SCALE_FACTORS:
            dim = _scaled_dim(310, 150, factor)
            _save_resized(wide_master, dim, out_dir / f"Wide310x150Logo.{suffix}.png")
            written += 1

    return written


def generate_store_display_images(
    out_dir: Path = REPO_ROOT / "store-assets",
) -> int:
    """Generate Microsoft Partner Center 1:1 Store display images (300, 150, 71)."""
    if not APP_ICON_PATH.exists():
        raise FileNotFoundError(f"Missing source app icon: {APP_ICON_PATH}")

    out_dir.mkdir(parents=True, exist_ok=True)
    written = 0
    with Image.open(APP_ICON_PATH) as raw_icon:
        full_bleed = _build_full_bleed_square(raw_icon.convert("RGBA"))
        for sz in STORE_DISPLAY_SIZES:
            _save_resized(full_bleed, (sz, sz), out_dir / f"store-display-{sz}x{sz}.png")
            written += 1
    return written


def main() -> None:
    count = generate_msix_assets()
    print(f"Generated {count} MSIX visual assets in {OUT_DIR}")
    store_count = generate_store_display_images()
    print(f"Generated {store_count} Store display images in {REPO_ROOT / 'store-assets'}")


if __name__ == "__main__":
    main()
