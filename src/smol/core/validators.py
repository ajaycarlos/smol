"""File validators and magic-byte inspectors.

Ensures dropped items exist, are readable regular files, match supported
formats by both extension and file header, and fail with clear messages.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Optional
import zipfile

from PIL import features as _pil_features

from smol.core.models import FileType

SUPPORTED_IMAGE_EXTS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".tif",
    ".tiff",
    ".gif",
    ".avif",
}

SUPPORTED_PDF_EXTS = {".pdf"}
SUPPORTED_DOCUMENT_EXTS = {".docx", ".pptx", ".xlsx", ".odt", ".ods", ".odp", ".epub", ".svg"}
SUPPORTED_ARCHIVE_EXTS = {".zip"}
SUPPORTED_AUDIO_EXTS = {".mp3", ".m4a", ".ogg", ".opus"}
SUPPORTED_VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm"}
SUPPORTED_MEDIA_EXTS = SUPPORTED_AUDIO_EXTS | SUPPORTED_VIDEO_EXTS

SUPPORTED_EXTENSIONS = (
    SUPPORTED_IMAGE_EXTS
    | SUPPORTED_PDF_EXTS
    | SUPPORTED_DOCUMENT_EXTS
    | SUPPORTED_ARCHIVE_EXTS
    | SUPPORTED_AUDIO_EXTS
    | SUPPORTED_VIDEO_EXTS
)


def is_avif_codec_available() -> bool:
    """Return True when the active Pillow build can encode/decode AVIF."""
    return bool(_pil_features.check("avif"))


def build_file_dialog_filter() -> str:
    """Build the QFileDialog filter string directly from the format registry."""
    patterns = " ".join(f"*{ext}" for ext in sorted(SUPPORTED_EXTENSIONS))
    return f"Supported Files ({patterns});;All Files (*)"


@dataclass
class ValidationResult:
    """Result of validating an input path before compression."""

    is_valid: bool
    file_type: FileType = FileType.UNKNOWN
    file_size: int = 0
    error_message: Optional[str] = None


def _read_header(path: Path, size: int = 4096) -> bytes:
    with path.open("rb") as handle:
        return handle.read(size)


def _matches_jpeg(header: bytes) -> bool:
    return len(header) >= 3 and header[:3] == b"\xff\xd8\xff"


def _matches_png(header: bytes) -> bool:
    return len(header) >= 8 and header[:8] == b"\x89PNG\r\n\x1a\n"


def _matches_webp(header: bytes) -> bool:
    return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP"


def _matches_tiff(header: bytes) -> bool:
    return len(header) >= 4 and header[:4] in (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+")


def _matches_gif(header: bytes) -> bool:
    return len(header) >= 6 and header[:6] in (b"GIF87a", b"GIF89a")


def _matches_avif(header: bytes) -> bool:
    if len(header) < 12 or header[4:8] != b"ftyp":
        return False
    box_size = int.from_bytes(header[0:4], "big")
    scan_end = min(len(header), max(64, box_size if 16 <= box_size <= 256 else 64))
    brands = header[8:scan_end]
    return b"avif" in brands or b"avis" in brands or b"avio" in brands


def _matches_pdf(header: bytes) -> bool:
    return b"%PDF-" in header[:1024]


def _matches_zip_container(header: bytes) -> bool:
    return len(header) >= 4 and header[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")


def _matches_svg(header: bytes) -> bool:
    try:
        snippet = header.decode("utf-8", errors="ignore").lstrip("\ufeff \t\r\n").lower()
    except Exception:
        return False
    if not snippet.startswith(("<svg", "<?xml", "<!doctype", "<!--")):
        return False
    return "<svg" in snippet


def _matches_isobmff(header: bytes) -> bool:
    return len(header) >= 12 and header[4:8] == b"ftyp"


def _matches_mov(header: bytes) -> bool:
    return len(header) >= 8 and header[4:8] in (
        b"ftyp",
        b"moov",
        b"mdat",
        b"wide",
        b"free",
        b"skip",
        b"pnot",
    )


def _matches_ebml(header: bytes) -> bool:
    return len(header) >= 4 and header[:4] == b"\x1a\x45\xdf\xa3"


def _matches_mp3(header: bytes) -> bool:
    if len(header) >= 3 and header[:3] == b"ID3":
        return True
    if len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xE0) == 0xE0:
        return True
    return False


def _matches_ogg(header: bytes) -> bool:
    return len(header) >= 4 and header[:4] == b"OggS"


def _file_type_for_extension(suffix: str) -> FileType:
    if suffix in SUPPORTED_IMAGE_EXTS:
        return FileType.IMAGE
    if suffix in SUPPORTED_PDF_EXTS:
        return FileType.PDF
    if suffix in SUPPORTED_DOCUMENT_EXTS:
        return FileType.DOCUMENT
    if suffix in SUPPORTED_ARCHIVE_EXTS:
        return FileType.ARCHIVE
    if suffix in SUPPORTED_AUDIO_EXTS:
        return FileType.AUDIO
    if suffix in SUPPORTED_VIDEO_EXTS:
        return FileType.VIDEO
    return FileType.UNKNOWN


def _matches_magic(suffix: str, header: bytes) -> bool:
    if suffix in (".jpg", ".jpeg"):
        return _matches_jpeg(header)
    if suffix == ".png":
        return _matches_png(header)
    if suffix == ".webp":
        return _matches_webp(header)
    if suffix in (".tif", ".tiff"):
        return _matches_tiff(header)
    if suffix == ".gif":
        return _matches_gif(header)
    if suffix == ".avif":
        return _matches_avif(header)
    if suffix == ".pdf":
        return _matches_pdf(header)
    if suffix == ".svg":
        return _matches_svg(header)
    if suffix in (".docx", ".pptx", ".xlsx", ".odt", ".ods", ".odp", ".epub", ".zip"):
        return _matches_zip_container(header)
    if suffix in (".mp4", ".m4a"):
        return _matches_isobmff(header)
    if suffix == ".mov":
        return _matches_mov(header)
    if suffix in (".mkv", ".webm"):
        return _matches_ebml(header)
    if suffix == ".mp3":
        return _matches_mp3(header)
    if suffix in (".ogg", ".opus"):
        return _matches_ogg(header)
    return False


def identify_file_type(path: Path) -> FileType:
    """Determine the file category based on extension and magic bytes when readable."""
    path = Path(path).expanduser()
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        return FileType.UNKNOWN

    if path.exists():
        if not path.is_file():
            return FileType.UNKNOWN
        try:
            header = _read_header(path)
        except OSError:
            return FileType.UNKNOWN
        if _matches_magic(suffix, header):
            return _file_type_for_extension(suffix)
        return FileType.UNKNOWN

    if path.is_symlink():
        # Broken symlink cannot be read
        return FileType.UNKNOWN

    # Extension-only fallback for non-existent paths in pure helper checks
    return _file_type_for_extension(suffix)


def is_supported_drop_path(path: Path) -> bool:
    """Fast hover-time check returning True when path is a compressible supported file."""
    path = Path(path).expanduser()
    if path.is_symlink() and not path.exists():
        return False
    if path.exists():
        if not path.is_file():
            return False
        try:
            if path.stat().st_size <= 0:
                return False
        except OSError:
            return False
    return identify_file_type(path) != FileType.UNKNOWN


def validate_input_file(path: Path) -> ValidationResult:
    """Validate that path is a supported, non-empty, readable file."""
    path = Path(path).expanduser()
    if path.is_symlink() and not path.exists():
        return ValidationResult(
            is_valid=False,
            error_message=f"Broken symbolic link: '{path.name}' target was not found.",
        )
    if not path.exists():
        return ValidationResult(
            is_valid=False,
            error_message=f"File not found: '{path.name}'.",
        )

    if path.is_dir():
        return ValidationResult(
            is_valid=False,
            error_message=(
                f"'{path.name}' is a folder. Please drop supported image, PDF, "
                "document, media, or ZIP files."
            ),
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
                "SMOL supports images (JPG, PNG, WEBP, AVIF, GIF, TIFF), PDF, "
                "documents (DOCX, PPTX, XLSX, ODT, ODS, ODP, EPUB, SVG), "
                "ZIP archives, and audio/video (MP4, MOV, MKV, WEBM, MP3, M4A, OGG, OPUS)."
            ),
        )

    if suffix == ".avif" and not is_avif_codec_available():
        return ValidationResult(
            is_valid=False,
            file_type=FileType.IMAGE,
            error_message=(
                f"AVIF support is unavailable for '{path.name}': "
                "the installed Pillow build lacks AVIF codec support."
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

    if not _matches_magic(suffix, header):
        label = suffix.lstrip(".").upper()
        return ValidationResult(
            is_valid=False,
            file_type=_file_type_for_extension(suffix),
            error_message=f"'{path.name}' does not look like a valid {label} file.",
        )

    if suffix in (".docx", ".pptx", ".xlsx", ".odt", ".ods", ".odp", ".epub", ".zip"):
        if not zipfile.is_zipfile(str(path)):
            label = suffix.lstrip(".").upper()
            return ValidationResult(
                is_valid=False,
                file_type=_file_type_for_extension(suffix),
                error_message=f"'{path.name}' is not a valid {label} archive.",
            )

    return ValidationResult(
        is_valid=True,
        file_type=_file_type_for_extension(suffix),
        file_size=file_size,
    )
