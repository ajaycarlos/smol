"""Data models representing compression tasks, settings, formats, and results."""

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Optional

from smol.config.defaults import KB_BYTES, MB_BYTES, PRESET_BYTES_MAP


class FileType(Enum):
    """Supported file categories for compression."""

    IMAGE = "image"
    PDF = "pdf"
    DOCUMENT = "document"
    ARCHIVE = "archive"
    AUDIO = "audio"
    VIDEO = "video"
    UNKNOWN = "unknown"


class CompressionMode(Enum):
    """User-selectable compression goal."""

    TARGET_SIZE = "target_size"
    SMALLEST = "smallest"


class QualityPreference(Enum):
    """Quality-vs-size trade-off preference."""

    HIGH_READABILITY = "high_readability"
    BALANCED = "balanced"
    MAX_COMPACT = "max_compact"


class JobStatus(Enum):
    """Lifecycle status of an individual compression job."""

    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    SKIPPED = "skipped"
    WARNING = "warning"
    ERROR = "error"
    CANCELLED = "cancelled"


@dataclass
class DropTargetOverride:
    """Per-drop target size/mode override chosen via radial donut segment."""

    mode: CompressionMode = CompressionMode.TARGET_SIZE
    target_bytes: Optional[int] = None
    label: str = ""
    size_suffix: str = ""
    copy_to_clipboard: bool = False
    replace_original: bool = False


@dataclass
class CompressionSettings:
    """Resolved compression settings for a single file category."""

    mode: CompressionMode = CompressionMode.TARGET_SIZE
    target_bytes: int = 200 * KB_BYTES
    quality_preference: QualityPreference = QualityPreference.BALANCED
    preserve_metadata: bool = False
    output_suffix: str = "_smol"
    output_directory: Optional[Path] = None

    @classmethod
    def from_config(cls, config: Dict[str, Any], file_type: FileType) -> "CompressionSettings":
        """Build typed CompressionSettings from the persisted config dictionary."""
        if file_type == FileType.PDF:
            section_key = "pdf"
        elif file_type in (FileType.DOCUMENT, FileType.ARCHIVE):
            section_key = "document" if "document" in config else "pdf"
        elif file_type in (FileType.AUDIO, FileType.VIDEO):
            section_key = "media" if "media" in config else "pdf"
        else:
            section_key = "image"
        section = config.get(section_key, {})

        raw_mode = section.get("mode", "target_size")
        mode = (
            CompressionMode.SMALLEST
            if raw_mode == CompressionMode.SMALLEST.value
            else CompressionMode.TARGET_SIZE
        )

        raw_pref = section.get("quality_preference", "balanced")
        if raw_pref == QualityPreference.HIGH_READABILITY.value:
            pref = QualityPreference.HIGH_READABILITY
        elif raw_pref == QualityPreference.MAX_COMPACT.value:
            pref = QualityPreference.MAX_COMPACT
        else:
            pref = QualityPreference.BALANCED

        raw_out_dir = str(config.get("output_directory", "") or "").strip()
        out_dir = Path(raw_out_dir) if raw_out_dir else None

        raw_target = section.get("target_bytes")
        if raw_target is not None:
            resolved_target = max(KB_BYTES, int(raw_target))
        else:
            preset = str(section.get("preset", "") or "")
            if preset in PRESET_BYTES_MAP:
                resolved_target = PRESET_BYTES_MAP[preset]
            elif "custom_value" in section:
                unit = str(section.get("custom_unit", "KB") or "KB").upper()
                mult = MB_BYTES if unit == "MB" else KB_BYTES
                resolved_target = max(KB_BYTES, int(round(float(section["custom_value"]) * mult)))
            else:
                resolved_target = 200 * KB_BYTES

        return cls(
            mode=mode,
            target_bytes=resolved_target,
            quality_preference=pref,
            preserve_metadata=bool(section.get("preserve_metadata", False)),
            output_suffix=str(config.get("output_suffix", "_smol") or "_smol"),
            output_directory=out_dir,
        )


@dataclass
class CompressionJob:
    """Represents an individual file compression task and its outcome."""

    source_path: Path
    output_path: Optional[Path] = None
    file_type: FileType = FileType.UNKNOWN
    original_size: int = 0
    compressed_size: int = 0
    target_bytes: Optional[int] = None
    target_met: bool = False
    skipped_already_smaller: bool = False
    kept_smaller_original: bool = False
    status: JobStatus = JobStatus.PENDING
    progress: int = 0
    strategy_used: str = ""
    summary_message: str = ""
    error_message: Optional[str] = None
    elapsed_ms: int = 0
    target_override: Optional[DropTargetOverride] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def saved_bytes(self) -> int:
        if self.original_size <= 0 or self.compressed_size <= 0:
            return 0
        return max(0, self.original_size - self.compressed_size)

    @property
    def reduction_percent(self) -> float:
        if self.original_size <= 0 or self.compressed_size <= 0:
            return 0.0
        return max(0.0, ((self.original_size - self.compressed_size) / float(self.original_size)) * 100.0)
