# SMOL Brand Identity & Asset Guidelines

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
