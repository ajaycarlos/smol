"""Default configuration values and presets for SMOL.

Specifies default keybindings, anti-lasso dwell timing, compression targets,
quality presets for images and PDFs, output naming patterns, and UI preferences.
"""

from copy import deepcopy
from typing import Any, Dict, List, Tuple

KB_BYTES: int = 1000
MB_BYTES: int = 1000 * 1000

TARGET_PRESETS: List[Tuple[str, int]] = [
    ("50 KB", 50 * KB_BYTES),
    ("100 KB", 100 * KB_BYTES),
    ("200 KB", 200 * KB_BYTES),
    ("500 KB", 500 * KB_BYTES),
    ("1 MB", MB_BYTES),
]

MEDIA_TARGET_PRESETS: List[Tuple[str, int]] = [
    ("5 MB", 5 * MB_BYTES),
    ("10 MB", 10 * MB_BYTES),
    ("16 MB", 16 * MB_BYTES),
    ("25 MB", 25 * MB_BYTES),
    ("50 MB", 50 * MB_BYTES),
]

PLATFORM_QUICK_LIMITS: List[Tuple[str, str, int]] = [
    ("discord", "Discord (25 MB)", 25 * MB_BYTES),
    ("email", "Email Attachment (25 MB)", 25 * MB_BYTES),
    ("whatsapp", "WhatsApp Media (16 MB)", 16 * MB_BYTES),
    ("job_portal", "Job / Resume Portal (500 KB)", 500 * KB_BYTES),
    ("gov_upload", "Gov / ID Upload (200 KB)", 200 * KB_BYTES),
    ("web_avatar", "Web Avatar (100 KB)", 100 * KB_BYTES),
]

DEFAULT_ENABLE_SOUNDS: bool = True

PRESET_BYTES_MAP: Dict[str, int] = {label: size for label, size in TARGET_PRESETS}

# Canonical trigger key choices shown in UI; custom keys are also supported.
TRIGGER_KEYS: List[str] = ["ctrl", "alt", "shift", "super"]
ACTIVATION_KEYS: List[str] = ["Ctrl", "Alt", "Shift", "Super"]

DEFAULT_DWELL_MS: int = 300
DEFAULT_DONUT_SCALE: float = 1.0
MIN_DONUT_SCALE: float = 0.70
MAX_DONUT_SCALE: float = 1.50

COMPRESSION_MODES: List[str] = ["target_size", "smallest"]

QUALITY_PREFERENCES: List[str] = ["high_readability", "balanced", "max_compact"]

DEFAULT_IMAGE_SETTINGS: Dict[str, Any] = {
    "mode": "target_size",
    "preset": "200 KB",
    "target_bytes": 200 * KB_BYTES,
    "custom_value": 200,
    "custom_unit": "KB",
    "quality_preference": "balanced",
    "preserve_metadata": False,
}

DEFAULT_PDF_SETTINGS: Dict[str, Any] = {
    "mode": "target_size",
    "preset": "500 KB",
    "target_bytes": 500 * KB_BYTES,
    "custom_value": 500,
    "custom_unit": "KB",
    "quality_preference": "balanced",
}

DEFAULT_DOCUMENT_SETTINGS: Dict[str, Any] = {
    "mode": "target_size",
    "preset": "500 KB",
    "target_bytes": 500 * KB_BYTES,
    "custom_value": 500,
    "custom_unit": "KB",
    "quality_preference": "balanced",
}

DEFAULT_MEDIA_SETTINGS: Dict[str, Any] = {
    "mode": "target_size",
    "preset": "1 MB",
    "target_bytes": MB_BYTES,
    "custom_value": 1,
    "custom_unit": "MB",
    "quality_preference": "balanced",
}

DEFAULT_CUSTOM_TARGET: Dict[str, Any] = {
    "value": 150.0,
    "unit": "KB",
    "target_bytes": 150 * KB_BYTES,
    "configured": False,
}

CLOSE_BEHAVIORS: List[str] = ["tray", "ask", "quit"]

DEFAULT_CONFIG: Dict[str, Any] = {
    "trigger_key": "ctrl",
    "dwell_ms": DEFAULT_DWELL_MS,
    "output_suffix": "_smol",
    "output_directory": "",  # Empty implies saving adjacent to source file
    "show_notifications": True,
    "enable_sounds": True,
    "launch_on_login": False,
    "close_behavior": "tray",  # "tray", "ask", "quit"
    "keep_history": True,
    "history_limit": 100,
    "watch_folder_enabled": False,
    "watch_folder_path": "",
    "safe_replace_original": False,
    "preset_profiles": {},
    "theme": "auto",  # "auto", "dark", "light"
    "accent_color": "#6366f1",
    "reduce_animations": False,
    "sidebar_collapsed": False,
    "first_run_completed": False,
    "batch_concurrency": 2,
    "donut_position": None,  # Optional [x, y] screen coordinates when user-placed
    "donut_core_offset": None,  # Optional [dx, dy] core offset inside canvas near screen edges
    "donut_scale": DEFAULT_DONUT_SCALE,  # User-configurable donut size multiplier (0.70 - 1.50)
    "custom_target": deepcopy(DEFAULT_CUSTOM_TARGET),
    "image": deepcopy(DEFAULT_IMAGE_SETTINGS),
    "pdf": deepcopy(DEFAULT_PDF_SETTINGS),
    "document": deepcopy(DEFAULT_DOCUMENT_SETTINGS),
    "media": deepcopy(DEFAULT_MEDIA_SETTINGS),
}
