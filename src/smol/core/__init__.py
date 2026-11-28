"""Core compression engine package for SMOL."""

from smol.core.image_compressor import ImageCompressor
from smol.core.models import (
    CompressionJob,
    CompressionMode,
    CompressionSettings,
    DropTargetOverride,
    FileType,
    JobStatus,
    QualityPreference,
)
from smol.core.pdf_compressor import PDFCompressor
from smol.core.pipeline import CompressionPipeline
from smol.core.validators import (
    SUPPORTED_EXTENSIONS,
    SUPPORTED_IMAGE_EXTS,
    SUPPORTED_PDF_EXTS,
    ValidationResult,
    identify_file_type,
    validate_input_file,
)

__all__ = [
    "CompressionJob",
    "CompressionMode",
    "CompressionPipeline",
    "CompressionSettings",
    "DropTargetOverride",
    "FileType",
    "ImageCompressor",
    "JobStatus",
    "PDFCompressor",
    "QualityPreference",
    "SUPPORTED_EXTENSIONS",
    "SUPPORTED_IMAGE_EXTS",
    "SUPPORTED_PDF_EXTS",
    "ValidationResult",
    "identify_file_type",
    "validate_input_file",
]
