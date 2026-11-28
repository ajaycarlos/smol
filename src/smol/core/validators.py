"""File validators and magic-byte inspectors.

Ensures dropped items exist, are readable regular files, match supported
image/PDF formats by both extension and file header, and fail with clear messages.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from smol.core.models import FileType

SUPPORTED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
SUPPORTED_PDF_EXTS = {".pdf"}
SUPPORTED_EXTENSIONS = SUPPORTED_IMAGE_EXTS | SUPPORTED_PDF_EXTS


@dataclass
class ValidationResult:
    """Result of validating an input path before compression."""

    is_valid: bool
    file_type: FileType = FileType.UNKNOWN
    file_size: int = 0
    error_message: Optional[str] = None


def _read_header(path: Path, size: int = 1024) -> bytes:
    with path.open("rb") as handle:
        return handle.read(size)


def _matches_jpeg(header: bytes) -> bool:
    return len(header) >= 3 and header[:3] == b"\xff\xd8\xff"


def _matches_png(header: bytes) -> bool:
    return len(header) >= 8 and header[:8] == b"\x89PNG\r\n\x1a\n"


def _matches_webp(header: bytes) -> bool:
    return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP"


def _matches_pdf(header: bytes) -> bool:
    return b"%PDF-" in header[:1024]


def identify_file_type(path: Path) -> FileType:
    """Determine the file category based on extension and magic bytes when readable."""
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        return FileType.UNKNOWN

    if not path.is_file():
        # Extension-only fallback for non-existent paths in pure helper checks
        if suffix in SUPPORTED_IMAGE_EXTS:
            return FileType.IMAGE
        if suffix in SUPPORTED_PDF_EXTS:
            return FileType.PDF
        return FileType.UNKNOWN

    try:
        header = _read_header(path)
    except OSError:
        return FileType.UNKNOWN

    if suffix in (".jpg", ".jpeg") and _matches_jpeg(header):
        return FileType.IMAGE
    if suffix == ".png" and _matches_png(header):
        return FileType.IMAGE
    if suffix == ".webp" and _matches_webp(header):
        return FileType.IMAGE
    if suffix == ".pdf" and _matches_pdf(header):
        return FileType.PDF

    return FileType.UNKNOWN


def validate_input_file(path: Path) -> ValidationResult:
    """Validate that path is a supported, non-empty, readable image or PDF."""
    if not path.exists():
        return ValidationResult(
            is_valid=False,
            error_message=f"File not found: '{path.name}'.",
        )

    if path.is_dir():
        return ValidationResult(
            is_valid=False,
            error_message=f"'{path.name}' is a folder. Please drop image (JPG, PNG, WEBP) or PDF files.",
        )

    if not path.is_file():
        return ValidationResult(
            is_valid=False,
            error_message=f"'{path.name}' is not a regular file.",
        )

    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        shown_ext = suffix if suffix else "no extension"
        return ValidationResult(
            is_valid=False,
            error_message=(
                f"Unsupported format ({shown_ext}) for '{path.name}'. "
                "SMOL supports JPG, JPEG, PNG, WEBP, and PDF files."
            ),
        )

    try:
        file_size = path.stat().st_size
    except OSError as exc:
        return ValidationResult(
            is_valid=False,
            error_message=f"Cannot read '{path.name}': {exc}.",
        )

    if file_size <= 0:
        return ValidationResult(
            is_valid=False,
            error_message=f"'{path.name}' is empty (0 bytes) and cannot be compressed.",
        )

    try:
        header = _read_header(path)
    except OSError as exc:
        return ValidationResult(
            is_valid=False,
            error_message=f"Permission or read error on '{path.name}': {exc}.",
        )

    if suffix in (".jpg", ".jpeg"):
        if not _matches_jpeg(header):
            return ValidationResult(
                is_valid=False,
                error_message=f"'{path.name}' does not look like a valid JPEG image.",
            )
        return ValidationResult(is_valid=True, file_type=FileType.IMAGE, file_size=file_size)

    if suffix == ".png":
        if not _matches_png(header):
            return ValidationResult(
                is_valid=False,
                error_message=f"'{path.name}' does not look like a valid PNG image.",
            )
        return ValidationResult(is_valid=True, file_type=FileType.IMAGE, file_size=file_size)

    if suffix == ".webp":
        if not _matches_webp(header):
            return ValidationResult(
                is_valid=False,
                error_message=f"'{path.name}' does not look like a valid WEBP image.",
            )
        return ValidationResult(is_valid=True, file_type=FileType.IMAGE, file_size=file_size)

    if suffix == ".pdf":
        if not _matches_pdf(header):
            return ValidationResult(
                is_valid=False,
                error_message=f"'{path.name}' does not look like a valid PDF document.",
            )
        return ValidationResult(is_valid=True, file_type=FileType.PDF, file_size=file_size)

    return ValidationResult(
        is_valid=False,
        error_message=f"Unsupported file type for '{path.name}'.",
    )
