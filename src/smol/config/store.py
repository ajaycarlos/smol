"""Local JSON configuration persistence store.

Handles reading, writing, and validating user preferences on disk with zero cloud syncing.
"""

from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any, Dict, Optional

from smol.config.defaults import (
    CLOSE_BEHAVIORS,
    COMPRESSION_MODES,
    DEFAULT_CONFIG,
    DEFAULT_CUSTOM_TARGET,
    DEFAULT_DONUT_SCALE,
    DEFAULT_DWELL_MS,
    KB_BYTES,
    MAX_DONUT_SCALE,
    MB_BYTES,
    MIN_DONUT_SCALE,
    PRESET_BYTES_MAP,
    QUALITY_PREFERENCES,
)


def get_default_config_path() -> Path:
    """Return platform-standard config.json path for SMOL."""
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        base_dir = Path(appdata) if appdata else (Path.home() / "AppData" / "Roaming")
        return base_dir / "SMOL" / "config.json"

    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    base_dir = Path(xdg_config) if xdg_config else (Path.home() / ".config")
    return base_dir / "smol" / "config.json"


def normalize_trigger_key(raw_key: Optional[str]) -> str:
    """Normalize a configured trigger key name, rejecting reserved or empty values."""
    clean = str(raw_key or "ctrl").strip().lower()
    if not clean or clean in ("esc", "escape"):
        return "ctrl"

    aliases = {
        "control": "ctrl",
        "left ctrl": "ctrl_l",
        "right ctrl": "ctrl_r",
        "left alt": "alt_l",
        "right alt": "alt_r",
        "left shift": "shift_l",
        "right shift": "shift_r",
        "win": "super",
        "cmd": "super",
        "meta": "super",
        "windows": "super",
        "super_l": "super_l",
        "super_r": "super_r",
        "cmd_l": "super_l",
        "cmd_r": "super_r",
    }
    normalized = aliases.get(clean, clean)
    # Keep only safe single-token key identifiers
    normalized = normalized.replace(" ", "_")
    if len(normalized) > 24:
        return "ctrl"
    return normalized


def format_trigger_key_label(trigger_key: str) -> str:
    """Return a clean human-readable label for a trigger key identifier."""
    norm = normalize_trigger_key(trigger_key)
    labels = {
        "ctrl": "Ctrl",
        "ctrl_l": "Left Ctrl",
        "ctrl_r": "Right Ctrl",
        "alt": "Alt",
        "alt_l": "Left Alt",
        "alt_r": "Right Alt",
        "alt_gr": "AltGr",
        "shift": "Shift",
        "shift_l": "Left Shift",
        "shift_r": "Right Shift",
        "super": "Super",
        "super_l": "Left Super",
        "super_r": "Right Super",
        "caps_lock": "Caps Lock",
    }
    if norm in labels:
        return labels[norm]
    return norm.upper() if len(norm) <= 3 else norm.replace("_", " ").title()


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    """Recursively merge override values onto a deep copy of base."""
    merged = deepcopy(base)
    for key, value in override.items():
        if (
            key in merged
            and isinstance(merged[key], dict)
            and isinstance(value, dict)
        ):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = deepcopy(value)
    return merged


def compute_target_bytes(preset: str, custom_value: float, custom_unit: str) -> int:
    """Compute target ceiling in decimal SI bytes from a preset label or custom value."""
    if preset in PRESET_BYTES_MAP:
        return PRESET_BYTES_MAP[preset]
    unit = (custom_unit or "KB").upper()
    multiplier = MB_BYTES if unit == "MB" else KB_BYTES
    try:
        val = float(custom_value)
    except (TypeError, ValueError):
        val = 200.0
    return max(KB_BYTES, int(round(val * multiplier)))


def _sanitize_media_section(section: Dict[str, Any], defaults: Dict[str, Any]) -> Dict[str, Any]:
    """Validate and normalize image or PDF preference section."""
    cleaned = deepcopy(defaults)
    cleaned.update(section)

    if cleaned.get("mode") not in COMPRESSION_MODES:
        cleaned["mode"] = defaults["mode"]

    if cleaned.get("quality_preference") not in QUALITY_PREFERENCES:
        cleaned["quality_preference"] = defaults["quality_preference"]

    preset = str(cleaned.get("preset", defaults["preset"]))
    if preset not in PRESET_BYTES_MAP and preset != "Custom":
        preset = defaults["preset"]
    cleaned["preset"] = preset

    unit = str(cleaned.get("custom_unit", defaults["custom_unit"])).upper()
    if unit not in ("KB", "MB"):
        unit = defaults["custom_unit"]
    cleaned["custom_unit"] = unit

    try:
        custom_val = float(cleaned.get("custom_value", defaults["custom_value"]))
        if custom_val <= 0:
            custom_val = float(defaults["custom_value"])
    except (TypeError, ValueError):
        custom_val = float(defaults["custom_value"])
    cleaned["custom_value"] = custom_val

    cleaned["target_bytes"] = compute_target_bytes(preset, custom_val, unit)
    if "preserve_metadata" in defaults:
        cleaned["preserve_metadata"] = bool(cleaned.get("preserve_metadata", False))

    return cleaned


def _sanitize_custom_target(
    section: Dict[str, Any],
    image_section: Dict[str, Any],
    pdf_section: Dict[str, Any],
) -> Dict[str, Any]:
    """Validate and normalize the saved radial Custom target size."""
    cleaned = deepcopy(DEFAULT_CUSTOM_TARGET)
    if isinstance(section, dict):
        cleaned.update(section)

    unit = str(cleaned.get("unit", DEFAULT_CUSTOM_TARGET["unit"])).upper()
    if unit not in ("KB", "MB"):
        unit = str(DEFAULT_CUSTOM_TARGET["unit"])

    try:
        val = float(cleaned.get("value", DEFAULT_CUSTOM_TARGET["value"]))
        if val <= 0:
            val = float(DEFAULT_CUSTOM_TARGET["value"])
    except (TypeError, ValueError):
        val = float(DEFAULT_CUSTOM_TARGET["value"])

    configured = bool(cleaned.get("configured", False))

    # Promote legacy Custom preset from image/pdf preferences if radial custom wasn't saved yet
    if not configured:
        for media_sec in (image_section, pdf_section):
            if media_sec.get("preset") == "Custom":
                val = float(media_sec.get("custom_value", val))
                unit = str(media_sec.get("custom_unit", unit)).upper()
                if unit not in ("KB", "MB"):
                    unit = "KB"
                configured = True
                break

    return {
        "value": val,
        "unit": unit,
        "target_bytes": compute_target_bytes("Custom", val, unit),
        "configured": configured,
    }


def apply_custom_target_to_config(
    config: Dict[str, Any],
    value: float,
    unit: str,
) -> Dict[str, Any]:
    """Return an updated config dict persisting a user-entered custom target size."""
    updated = deepcopy(config)
    clean_unit = "MB" if str(unit or "KB").strip().upper() == "MB" else "KB"
    try:
        clean_val = max(1.0, float(value))
    except (TypeError, ValueError):
        clean_val = float(DEFAULT_CUSTOM_TARGET["value"])

    target_bytes = compute_target_bytes("Custom", clean_val, clean_unit)
    updated["custom_target"] = {
        "value": clean_val,
        "unit": clean_unit,
        "target_bytes": target_bytes,
        "configured": True,
    }
    for key in ("image", "pdf", "document", "media"):
        section = dict(updated.get(key, {}))
        if not section:
            continue
        section["custom_value"] = clean_val
        section["custom_unit"] = clean_unit
        if section.get("preset") == "Custom":
            section["target_bytes"] = target_bytes
        updated[key] = section
    return updated


def sanitize_config(data: Dict[str, Any]) -> Dict[str, Any]:
    """Merge and validate configuration values against DEFAULT_CONFIG."""
    raw_dict = data if isinstance(data, dict) else {}
    merged = _deep_merge(DEFAULT_CONFIG, raw_dict)

    # Support legacy activation_key migration if trigger_key wasn't explicitly saved
    raw_trigger = raw_dict.get("trigger_key")
    if raw_trigger is None and "activation_key" in raw_dict:
        raw_trigger = raw_dict.get("activation_key")
    merged["trigger_key"] = normalize_trigger_key(raw_trigger)
    merged.pop("activation_key", None)

    try:
        dwell = int(merged.get("dwell_ms", DEFAULT_DWELL_MS))
    except (TypeError, ValueError):
        dwell = DEFAULT_DWELL_MS
    merged["dwell_ms"] = max(100, min(2000, dwell))

    suffix = str(merged.get("output_suffix", DEFAULT_CONFIG["output_suffix"])).strip()
    suffix = suffix.replace("/", "").replace("\\", "")
    merged["output_suffix"] = suffix if suffix else "_smol"

    merged["output_directory"] = str(merged.get("output_directory", "") or "").strip()
    merged["show_notifications"] = bool(merged.get("show_notifications", True))
    merged["enable_sounds"] = bool(merged.get("enable_sounds", True))
    merged["launch_on_login"] = bool(merged.get("launch_on_login", False))
    close_behav = str(merged.get("close_behavior", "tray")).lower()
    merged["close_behavior"] = close_behav if close_behav in CLOSE_BEHAVIORS else "tray"
    merged["keep_history"] = bool(merged.get("keep_history", True))
    try:
        hist_lim = int(merged.get("history_limit", 100))
    except (TypeError, ValueError):
        hist_lim = 100
    merged["history_limit"] = max(10, min(500, hist_lim))
    merged["watch_folder_enabled"] = bool(merged.get("watch_folder_enabled", False))
    merged["watch_folder_path"] = str(merged.get("watch_folder_path", "") or "").strip()
    merged["safe_replace_original"] = bool(merged.get("safe_replace_original", False))
    merged["first_run_completed"] = bool(merged.get("first_run_completed", False))

    theme = str(merged.get("theme", "auto")).lower()
    merged["theme"] = theme if theme in ("auto", "dark", "light") else "auto"

    raw_accent = str(merged.get("accent_color", "#6366f1") or "#6366f1").strip().lower()
    if raw_accent.startswith("#") and len(raw_accent) in (4, 7):
        valid_hex = all(ch in "0123456789abcdef" for ch in raw_accent[1:])
        merged["accent_color"] = raw_accent if valid_hex else "#6366f1"
    else:
        merged["accent_color"] = "#6366f1"

    merged["reduce_animations"] = bool(merged.get("reduce_animations", False))
    merged["sidebar_collapsed"] = bool(merged.get("sidebar_collapsed", False))

    try:
        concurrency = int(merged.get("batch_concurrency", 2))
    except (TypeError, ValueError):
        concurrency = 2
    merged["batch_concurrency"] = max(1, min(4, concurrency))

    raw_pos = merged.get("donut_position")
    if isinstance(raw_pos, (list, tuple)) and len(raw_pos) == 2:
        try:
            merged["donut_position"] = [int(raw_pos[0]), int(raw_pos[1])]
        except (TypeError, ValueError):
            merged["donut_position"] = None
    else:
        merged["donut_position"] = None

    raw_offset = merged.get("donut_core_offset")
    if isinstance(raw_offset, (list, tuple)) and len(raw_offset) == 2:
        try:
            merged["donut_core_offset"] = [int(raw_offset[0]), int(raw_offset[1])]
        except (TypeError, ValueError):
            merged["donut_core_offset"] = None
    else:
        merged["donut_core_offset"] = None

    try:
        scale = float(merged.get("donut_scale", DEFAULT_DONUT_SCALE))
        if not (scale == scale):  # NaN guard
            scale = DEFAULT_DONUT_SCALE
    except (TypeError, ValueError):
        scale = DEFAULT_DONUT_SCALE
    merged["donut_scale"] = round(max(MIN_DONUT_SCALE, min(MAX_DONUT_SCALE, scale)), 2)

    merged["image"] = _sanitize_media_section(
        merged.get("image", {}) if isinstance(merged.get("image"), dict) else {},
        DEFAULT_CONFIG["image"],
    )
    merged["pdf"] = _sanitize_media_section(
        merged.get("pdf", {}) if isinstance(merged.get("pdf"), dict) else {},
        DEFAULT_CONFIG["pdf"],
    )
    merged["document"] = _sanitize_media_section(
        merged.get("document", {}) if isinstance(merged.get("document"), dict) else {},
        DEFAULT_CONFIG["document"],
    )
    merged["media"] = _sanitize_media_section(
        merged.get("media", {}) if isinstance(merged.get("media"), dict) else {},
        DEFAULT_CONFIG["media"],
    )
    merged["custom_target"] = _sanitize_custom_target(
        merged.get("custom_target", {}) if isinstance(merged.get("custom_target"), dict) else {},
        merged["image"],
        merged["pdf"],
    )
    return merged


class ConfigStore:
    """Manages persistent reading and writing of user configuration."""

    def __init__(self, config_path: Optional[Path] = None):
        self.config_path = Path(config_path) if config_path else get_default_config_path()
        self._config: Dict[str, Any] = deepcopy(DEFAULT_CONFIG)

    @property
    def path(self) -> Path:
        """Alias for config_path."""
        return self.config_path

    @property
    def current(self) -> Dict[str, Any]:
        """Return a copy of the in-memory configuration."""
        return deepcopy(self._config)

    def load(self) -> Dict[str, Any]:
        """Load configuration from disk, falling back to defaults on error."""
        if not self.config_path.exists():
            self._config = deepcopy(DEFAULT_CONFIG)
            return deepcopy(self._config)

        try:
            raw = self.config_path.read_text(encoding="utf-8")
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                raise ValueError("Configuration root must be a JSON object")
            self._config = sanitize_config(parsed)
        except Exception:
            self._config = deepcopy(DEFAULT_CONFIG)
        return deepcopy(self._config)

    def save(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Validate and atomically persist updated configuration to disk."""
        sanitized = sanitize_config(data)
        self.config_path.parent.mkdir(parents=True, exist_ok=True)

        tmp_fd, tmp_name = tempfile.mkstemp(
            prefix=".config_",
            suffix=".tmp",
            dir=str(self.config_path.parent),
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(tmp_fd, "w", encoding="utf-8") as handle:
                json.dump(sanitized, handle, indent=2, sort_keys=False)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(str(tmp_path), str(self.config_path))
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

        self._config = sanitized
        return deepcopy(self._config)
