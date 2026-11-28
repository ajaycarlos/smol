"""Configuration package for SMOL."""

from smol.config.defaults import (
    ACTIVATION_KEYS,
    COMPRESSION_MODES,
    DEFAULT_CONFIG,
    DEFAULT_DWELL_MS,
    DEFAULT_IMAGE_SETTINGS,
    DEFAULT_PDF_SETTINGS,
    PRESET_BYTES_MAP,
    QUALITY_PREFERENCES,
    TARGET_PRESETS,
    TRIGGER_KEYS,
)
from smol.config.store import (
    ConfigStore,
    compute_target_bytes,
    format_trigger_key_label,
    get_default_config_path,
    normalize_trigger_key,
    sanitize_config,
)

__all__ = [
    "ACTIVATION_KEYS",
    "COMPRESSION_MODES",
    "ConfigStore",
    "DEFAULT_CONFIG",
    "DEFAULT_DWELL_MS",
    "DEFAULT_IMAGE_SETTINGS",
    "DEFAULT_PDF_SETTINGS",
    "PRESET_BYTES_MAP",
    "QUALITY_PREFERENCES",
    "TARGET_PRESETS",
    "TRIGGER_KEYS",
    "compute_target_bytes",
    "format_trigger_key_label",
    "get_default_config_path",
    "normalize_trigger_key",
    "sanitize_config",
]
