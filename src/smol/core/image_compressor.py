"""Image compression engine utilizing Pillow.

Optimizes JPEG, PNG, and WEBP images rapidly using in-memory probing, binary
scale/quality search, palette optimization, and atomic temp-file commits,
respecting target size as a strict ceiling without needlessly destroying legibility.
"""

import io
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple
from PIL import Image, ImageOps, ImageSequence

from smol.core.models import (
    CompressionJob,
    CompressionMode,
    CompressionSettings,
    FileType,
    JobStatus,
    QualityPreference,
)
from smol.utils.file_ops import GLOBAL_TEMP_MANAGER, TempFileManager, atomic_commit_file
from smol.utils.formatting import format_bytes

_RESAMPLING = getattr(Image, "Resampling", Image)
_LANCZOS = _RESAMPLING.LANCZOS
_BILINEAR = _RESAMPLING.BILINEAR
_QUANTIZE = getattr(Image, "Quantize", Image)
_FASTOCTREE = getattr(_QUANTIZE, "FASTOCTREE", 2)
_MEDIANCUT = getattr(_QUANTIZE, "MEDIANCUT", 0)
_MAXCOVERAGE = getattr(_QUANTIZE, "MAXCOVERAGE", 1)
_DITHER = getattr(Image, "Dither", Image)
_DITHER_NONE = getattr(_DITHER, "NONE", 0)
_DITHER_FS = getattr(_DITHER, "FLOYDSTEINBERG", 3)


class CompressionCancelled(Exception):
    """Raised internally when a running compression job is cancelled."""


class ImageCompressor:
    """Performs fast, adaptive local image compression using Pillow."""

    _QUALITY_PROFILES: Dict[QualityPreference, Dict[str, object]] = {
        QualityPreference.HIGH_READABILITY: {
            "initial_q": 88,
            "min_q": 64,
            "hard_min_q": 28,
            "min_scale": 0.60,
            "hard_min_scale": 0.25,
            "min_dim": 220,
            "smallest_min_scale": 0.45,
            "smallest_qualities": (72, 54, 34),
            "smallest_min_dim": 220,
            "png_colors": 256,
        },
        QualityPreference.BALANCED: {
            "initial_q": 82,
            "min_q": 44,
            "hard_min_q": 14,
            "min_scale": 0.40,
            "hard_min_scale": 0.14,
            "min_dim": 160,
            "smallest_min_scale": 0.25,
            "smallest_qualities": (62, 38, 20),
            "smallest_min_dim": 160,
            "png_colors": 256,
        },
        QualityPreference.MAX_COMPACT: {
            "initial_q": 74,
            "min_q": 28,
            "hard_min_q": 12,
            "min_scale": 0.25,
            "hard_min_scale": 0.10,
            "min_dim": 120,
            "smallest_min_scale": 0.16,
            "smallest_qualities": (52, 30, 14),
            "smallest_min_dim": 120,
            "png_colors": 128,
        },
    }

    def __init__(self, temp_manager: Optional[TempFileManager] = None) -> None:
        self.temp_manager = temp_manager or GLOBAL_TEMP_MANAGER

    def compress_job(
        self,
        job: CompressionJob,
        settings: CompressionSettings,
        progress_cb: Optional[Callable[[int], None]] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
    ) -> CompressionJob:
        """Compress an image job according to settings, mutating and returning job."""
        source_path = job.source_path
        output_path = job.output_path
        if output_path is None:
            raise ValueError("CompressionJob.output_path must be set before compression.")

        original_size = job.original_size or source_path.stat().st_size
        job.original_size = original_size
        job.file_type = FileType.IMAGE
        job.target_bytes = (
            settings.target_bytes
            if settings.mode == CompressionMode.TARGET_SIZE
            else None
        )

        if self._cancelled(is_cancelled):
            job.status = JobStatus.CANCELLED
            job.summary_message = "Cancelled before starting."
            return job

        # Skip unnecessary re-encoding if already under target ceiling
        if (
            settings.mode == CompressionMode.TARGET_SIZE
            and original_size <= settings.target_bytes
        ):
            job.output_path = None
            job.compressed_size = original_size
            job.target_met = True
            job.skipped_already_smaller = True
            job.status = JobStatus.SKIPPED
            job.progress = 100
            job.strategy_used = "skipped_already_under_target"
            job.summary_message = (
                f"Original ({format_bytes(original_size)}) is already within the "
                f"{format_bytes(settings.target_bytes)} target — skipped re-encoding."
            )
            if progress_cb:
                progress_cb(100)
            return job

        if progress_cb:
            progress_cb(10)

        profile = self._QUALITY_PROFILES[settings.quality_preference]
        suffix = source_path.suffix.lower()
        fmt = self._pillow_format(suffix)

        temp_candidates: List[Path] = []
        best_temp: Optional[Path] = None
        best_size: Optional[int] = None
        best_strategy = ""

        try:
            gif_frames: List[Image.Image] = []
            gif_durations: List[int] = []
            gif_loop = 0
            with Image.open(str(source_path)) as opened:
                exif_bytes = (
                    opened.info.get("exif")
                    if settings.preserve_metadata
                    else None
                )
                icc_profile = (
                    opened.info.get("icc_profile")
                    if settings.preserve_metadata
                    else None
                )
                if fmt == "GIF" and getattr(opened, "n_frames", 1) > 1:
                    gif_loop = int(opened.info.get("loop", 0) or 0)
                    for frame in ImageSequence.Iterator(opened):
                        dur = int(frame.info.get("duration", opened.info.get("duration", 100)) or 100)
                        gif_durations.append(max(10, dur))
                        copied = frame.copy()
                        copied.load()
                        gif_frames.append(copied)
                    base_img = gif_frames[0]
                else:
                    base_img = ImageOps.exif_transpose(opened)
                    base_img.load()

            if fmt == "JPEG" and base_img.mode not in ("RGB", "L"):
                if base_img.mode in ("RGBA", "LA", "P"):
                    rgba = base_img.convert("RGBA")
                    bg = Image.new("RGB", rgba.size, (255, 255, 255))
                    bg.paste(rgba, mask=rgba.split()[3])
                    base_img = bg
                else:
                    base_img = base_img.convert("RGB")
            elif fmt == "AVIF" and base_img.mode not in ("RGB", "RGBA", "L"):
                base_img = base_img.convert("RGBA" if "A" in base_img.mode else "RGB")
            elif fmt == "TIFF" and base_img.mode not in ("RGB", "RGBA", "L", "P"):
                base_img = base_img.convert("RGBA" if "A" in base_img.mode else "RGB")
            elif fmt in ("PNG", "TIFF") and base_img.mode == "RGBA":
                # Drop redundant fully-opaque alpha channel to unlock tighter encoding
                alpha_extrema = base_img.getchannel("A").getextrema()
                if alpha_extrema == (255, 255):
                    base_img = base_img.convert("RGB")

            if fmt == "GIF":
                best_temp, best_size, best_strategy = self._compress_gif(
                    frames=gif_frames if gif_frames else [base_img],
                    durations=gif_durations,
                    loop=gif_loop,
                    suffix=suffix,
                    mode=settings.mode,
                    target_bytes=settings.target_bytes,
                    profile=profile,
                    preference=settings.quality_preference,
                    temp_candidates=temp_candidates,
                    progress_cb=progress_cb,
                    is_cancelled=is_cancelled,
                )
            elif settings.mode == CompressionMode.SMALLEST:
                best_temp, best_size, best_strategy = self._compress_smallest(
                    base_img=base_img,
                    fmt=fmt,
                    suffix=suffix,
                    profile=profile,
                    preference=settings.quality_preference,
                    preserve_metadata=settings.preserve_metadata,
                    exif_bytes=exif_bytes,
                    icc_profile=icc_profile,
                    temp_candidates=temp_candidates,
                    progress_cb=progress_cb,
                    is_cancelled=is_cancelled,
                )
            else:
                best_temp, best_size, best_strategy = self._compress_to_target(
                    base_img=base_img,
                    fmt=fmt,
                    suffix=suffix,
                    target_bytes=settings.target_bytes,
                    profile=profile,
                    preference=settings.quality_preference,
                    exif_bytes=exif_bytes,
                    icc_profile=icc_profile,
                    temp_candidates=temp_candidates,
                    progress_cb=progress_cb,
                    is_cancelled=is_cancelled,
                )

            if self._cancelled(is_cancelled):
                raise CompressionCancelled()

            if (
                settings.mode == CompressionMode.TARGET_SIZE
                and best_temp is not None
                and best_temp.exists()
            ):
                best_size = best_temp.stat().st_size
                if best_size > settings.target_bytes:
                    if fmt == "GIF":
                        best_temp, best_size, best_strategy = self._enforce_gif_target_ceiling(
                            frames=gif_frames if gif_frames else [base_img],
                            durations=gif_durations,
                            loop=gif_loop,
                            suffix=suffix,
                            target_bytes=settings.target_bytes,
                            profile=profile,
                            preference=settings.quality_preference,
                            temp_candidates=temp_candidates,
                            current_best_path=best_temp,
                            current_best_size=best_size,
                            current_best_strategy=best_strategy,
                            is_cancelled=is_cancelled,
                        )
                    else:
                        best_temp, best_size, best_strategy = self._enforce_target_ceiling(
                            base_img=base_img,
                            fmt=fmt,
                            suffix=suffix,
                            target_bytes=settings.target_bytes,
                            profile=profile,
                            preference=settings.quality_preference,
                            exif_bytes=exif_bytes,
                            temp_candidates=temp_candidates,
                            current_best_path=best_temp,
                            current_best_size=best_size,
                            current_best_strategy=best_strategy,
                            is_cancelled=is_cancelled,
                        )
                    best_size = best_temp.stat().st_size

            # Size regression guard: never output a larger file than the original
            if best_temp is None or best_size is None or best_size >= original_size:
                return self._keep_original_result(
                    job,
                    settings,
                    original_size,
                    best_strategy or "kept_original",
                    progress_cb,
                )

            # Commit winning temp output atomically to destination
            atomic_commit_file(best_temp, output_path)
            self.temp_manager.remove(best_temp)
            if best_temp in temp_candidates:
                temp_candidates.remove(best_temp)

            actual_size = output_path.stat().st_size if output_path.exists() else best_size
            if actual_size >= original_size:
                try:
                    if output_path.exists():
                        output_path.unlink()
                except OSError:
                    pass
                return self._keep_original_result(
                    job,
                    settings,
                    original_size,
                    best_strategy or "kept_original",
                    progress_cb,
                )

            job.output_path = output_path
            job.compressed_size = actual_size
            job.strategy_used = best_strategy
            job.progress = 100

            if settings.mode == CompressionMode.TARGET_SIZE:
                job.target_met = actual_size <= settings.target_bytes
                if job.target_met:
                    job.status = JobStatus.SUCCESS
                    job.summary_message = (
                        f"Compressed {format_bytes(original_size)} → {format_bytes(actual_size)} "
                        f"(within {format_bytes(settings.target_bytes)} target)."
                    )
                else:
                    job.status = JobStatus.WARNING
                    job.summary_message = (
                        f"Strict target of {format_bytes(settings.target_bytes)} was not reached: "
                        f"reduced {format_bytes(original_size)} → {format_bytes(actual_size)}, "
                        "the smallest achievable without hurting legibility "
                        "(image detail and minimum resolution floor reached)."
                    )
            else:
                job.target_met = True
                job.status = JobStatus.SUCCESS
                job.summary_message = (
                    f"Compressed {format_bytes(original_size)} → {format_bytes(actual_size)}."
                )

            if progress_cb:
                progress_cb(100)
            return job

        except CompressionCancelled:
            job.output_path = None
            job.status = JobStatus.CANCELLED
            job.summary_message = "Compression cancelled."
            return job
        except Exception as exc:
            job.output_path = None
            job.status = JobStatus.ERROR
            job.error_message = f"Image compression failed: {exc}"
            job.summary_message = job.error_message
            return job
        finally:
            for candidate in temp_candidates:
                self.temp_manager.remove(candidate)

    @staticmethod
    def _keep_original_result(
        job: CompressionJob,
        settings: CompressionSettings,
        original_size: int,
        strategy: str,
        progress_cb: Optional[Callable[[int], None]],
    ) -> CompressionJob:
        job.output_path = None
        job.compressed_size = original_size
        job.kept_smaller_original = True
        job.strategy_used = strategy
        if settings.mode == CompressionMode.TARGET_SIZE:
            job.target_met = original_size <= settings.target_bytes
            job.status = JobStatus.WARNING if not job.target_met else JobStatus.SKIPPED
            if job.target_met:
                job.summary_message = (
                    f"Kept original ({format_bytes(original_size)}): already within "
                    f"{format_bytes(settings.target_bytes)} target."
                )
            else:
                job.summary_message = (
                    f"Strict target of {format_bytes(settings.target_bytes)} was not reached: "
                    f"kept original ({format_bytes(original_size)}) because re-encoding could not "
                    "reduce size further without hurting legibility."
                )
        else:
            job.target_met = True
            job.status = JobStatus.SKIPPED
            job.summary_message = (
                f"Kept original ({format_bytes(original_size)}): already optimally compressed."
            )
        job.progress = 100
        if progress_cb:
            progress_cb(100)
        return job

    def compress(self, input_path: Path, output_path: Path, quality: int = 80) -> bool:
        """Convenience method matching simple compress(input, output, quality) signature."""
        settings = CompressionSettings(
            mode=CompressionMode.SMALLEST,
            quality_preference=QualityPreference.BALANCED,
        )
        job = CompressionJob(
            source_path=input_path,
            output_path=output_path,
            file_type=FileType.IMAGE,
            original_size=input_path.stat().st_size,
        )
        result = self.compress_job(job, settings)
        return result.status in (JobStatus.SUCCESS, JobStatus.SKIPPED, JobStatus.WARNING)

    @staticmethod
    def _cancelled(is_cancelled: Optional[Callable[[], bool]]) -> bool:
        return bool(is_cancelled and is_cancelled())

    @staticmethod
    def _pillow_format(suffix: str) -> str:
        if suffix in (".jpg", ".jpeg"):
            return "JPEG"
        if suffix == ".png":
            return "PNG"
        if suffix == ".webp":
            return "WEBP"
        if suffix == ".avif":
            return "AVIF"
        if suffix in (".tif", ".tiff"):
            return "TIFF"
        if suffix == ".gif":
            return "GIF"
        raise ValueError(f"Unsupported image extension: {suffix}")

    @staticmethod
    def _resize_for_scale(
        base_img: Image.Image,
        scale: float,
        fast: bool = False,
    ) -> Image.Image:
        if scale >= 0.999:
            return base_img
        new_w = max(16, int(round(base_img.width * scale)))
        new_h = max(16, int(round(base_img.height * scale)))
        if new_w >= base_img.width and new_h >= base_img.height:
            return base_img
        resample = _BILINEAR if fast else _LANCZOS
        return base_img.resize((new_w, new_h), resample)

    @staticmethod
    def _quantize_png(
        img: Image.Image,
        colors: int,
        dither: int = _DITHER_NONE,
    ) -> Image.Image:
        work_img = img
        if work_img.mode == "P":
            has_alpha = "transparency" in work_img.info
            work_img = work_img.convert("RGBA" if has_alpha else "RGB")
        elif work_img.mode not in ("RGBA", "RGB"):
            work_img = work_img.convert("RGBA")
        method = _FASTOCTREE if work_img.mode == "RGBA" else _MAXCOVERAGE
        try:
            return work_img.quantize(colors=colors, method=method, dither=dither)
        except Exception:
            fallback_method = _FASTOCTREE if work_img.mode == "RGBA" else _MEDIANCUT
            return work_img.quantize(colors=colors, method=fallback_method, dither=dither)

    @staticmethod
    def _encode_bytes(
        img: Image.Image,
        fmt: str,
        quality: int,
        quantize_colors: Optional[int],
        exif_bytes: Optional[bytes],
        icc_profile: Optional[bytes],
        fast_probe: bool = False,
        dither: int = _DITHER_NONE,
    ) -> bytes:
        buf = io.BytesIO()
        save_kwargs: Dict[str, object] = {}
        target_img = img

        if fmt == "JPEG":
            q_val = max(10, min(95, int(quality)))
            save_kwargs = {
                "format": "JPEG",
                "quality": q_val,
                "optimize": True,
                "progressive": not fast_probe,
                "subsampling": "4:2:0" if q_val <= 88 else "4:2:2",
            }
            if exif_bytes:
                save_kwargs["exif"] = exif_bytes
            if icc_profile:
                save_kwargs["icc_profile"] = icc_profile

        elif fmt == "WEBP":
            q_val = max(10, min(95, int(quality)))
            save_kwargs = {
                "format": "WEBP",
                "quality": q_val,
                "method": 2 if fast_probe else 6,
            }
            if exif_bytes:
                save_kwargs["exif"] = exif_bytes
            if icc_profile:
                save_kwargs["icc_profile"] = icc_profile

        elif fmt == "AVIF":
            q_val = max(10, min(95, int(quality)))
            save_kwargs = {
                "format": "AVIF",
                "quality": q_val,
                "speed": 7 if fast_probe else 4,
            }
            if exif_bytes:
                save_kwargs["exif"] = exif_bytes
            if icc_profile:
                save_kwargs["icc_profile"] = icc_profile

        elif fmt == "TIFF":
            q_val = max(10, min(95, int(quality)))
            if q_val < 86 and target_img.mode in ("RGB", "L"):
                save_kwargs = {
                    "format": "TIFF",
                    "compression": "jpeg",
                    "quality": q_val,
                }
            else:
                save_kwargs = {
                    "format": "TIFF",
                    "compression": "tiff_deflate",
                }
                if icc_profile:
                    save_kwargs["icc_profile"] = icc_profile

        elif fmt == "PNG":
            if quantize_colors is not None:
                target_img = ImageCompressor._quantize_png(
                    target_img, colors=quantize_colors, dither=dither
                )
            if fast_probe:
                save_kwargs = {
                    "format": "PNG",
                    "optimize": False,
                    "compress_level": 4,
                }
            else:
                save_kwargs = {
                    "format": "PNG",
                    "optimize": True,
                    "compress_level": 9,
                }

        target_img.save(buf, **save_kwargs)
        return buf.getvalue()

    def _write_temp_bytes(
        self,
        data: bytes,
        suffix: str,
        temp_candidates: list,
    ) -> Tuple[Path, int]:
        temp_path = self.temp_manager.create_temp_file(suffix=suffix)
        temp_candidates.append(temp_path)
        temp_path.write_bytes(data)
        return temp_path, len(data)

    def _encode_candidate(
        self,
        img: Image.Image,
        fmt: str,
        suffix: str,
        quality: int,
        quantize_colors: Optional[int],
        exif_bytes: Optional[bytes],
        icc_profile: Optional[bytes],
        temp_candidates: list,
    ) -> Tuple[Path, int]:
        data = self._encode_bytes(
            img=img,
            fmt=fmt,
            quality=quality,
            quantize_colors=quantize_colors,
            exif_bytes=exif_bytes,
            icc_profile=icc_profile,
            fast_probe=False,
        )
        return self._write_temp_bytes(data, suffix, temp_candidates)

    @staticmethod
    def _search_ceiling(target_bytes: int) -> int:
        """Apply a small safety margin below target_bytes during search/encoding."""
        if target_bytes <= 1000:
            return target_bytes
        margin = min(4000, max(64, int(target_bytes * 0.015)))
        return max(1000, target_bytes - margin)

    @staticmethod
    def _floor_scale(
        base_img: Image.Image,
        min_scale: float,
        min_dim: int,
    ) -> float:
        orig_min_dim = min(base_img.width, base_img.height)
        effective_min_dim = min(orig_min_dim, min_dim)
        dim_floor_scale = effective_min_dim / float(max(1, orig_min_dim))
        return min(1.0, max(min_scale, dim_floor_scale))

    @staticmethod
    def _build_scales(
        base_img: Image.Image,
        min_scale: float,
        min_dim: int,
        step_size: float = 0.12,
    ) -> List[float]:
        """Build descending scale factors down to min_scale while respecting min_dim."""
        floor_scale = ImageCompressor._floor_scale(base_img, min_scale, min_dim)

        scales = [1.0]
        step = round(1.0 - step_size, 2)
        while step >= floor_scale - 1e-6:
            if step < 1.0:
                scales.append(round(step, 2))
            step -= step_size
        if floor_scale < 1.0 and scales[-1] - floor_scale > 0.005:
            scales.append(round(floor_scale, 4))
        return scales

    def _polish_winner_bytes(
        self,
        working_img: Image.Image,
        fmt: str,
        quality: int,
        quantize_colors: Optional[int],
        exif_bytes: Optional[bytes],
        icc_profile: Optional[bytes],
        probe_bytes: bytes,
    ) -> bytes:
        """Run high-effort final encode (e.g. PNG level=9 or WEBP method=6) and keep smaller."""
        if fmt == "JPEG":
            if len(probe_bytes) > 0:
                polished = self._encode_bytes(
                    working_img, fmt, quality, None, exif_bytes, icc_profile, fast_probe=False
                )
                return polished if len(polished) <= len(probe_bytes) else probe_bytes
            return self._encode_bytes(
                working_img, fmt, quality, None, exif_bytes, icc_profile, fast_probe=False
            )

        if fmt in ("WEBP", "AVIF", "TIFF"):
            polished = self._encode_bytes(
                working_img, fmt, quality, None, exif_bytes, icc_profile, fast_probe=False
            )
            if fmt == "TIFF":
                # Also compare lossless tiff_deflate; keep whichever is smaller
                deflate_bytes = self._encode_bytes(
                    working_img, "TIFF", 92, None, exif_bytes, icc_profile, fast_probe=False
                )
                if len(deflate_bytes) <= len(polished):
                    polished = deflate_bytes
            return polished if not probe_bytes or len(polished) <= len(probe_bytes) else probe_bytes

        # PNG: polish at compress_level=9, optimize=True (and try FS dither if quantized >= 64)
        best = probe_bytes
        polished_none = self._encode_bytes(
            working_img,
            "PNG",
            90,
            quantize_colors,
            exif_bytes,
            icc_profile,
            fast_probe=False,
            dither=_DITHER_NONE,
        )
        if not best or len(polished_none) < len(best):
            best = polished_none
        if quantize_colors is not None and quantize_colors >= 64:
            polished_fs = self._encode_bytes(
                working_img,
                "PNG",
                90,
                quantize_colors,
                exif_bytes,
                icc_profile,
                fast_probe=False,
                dither=_DITHER_FS,
            )
            if len(polished_fs) < len(best):
                best = polished_fs
        return best

    def _enforce_target_ceiling(
        self,
        base_img: Image.Image,
        fmt: str,
        suffix: str,
        target_bytes: int,
        profile: Dict[str, object],
        preference: QualityPreference,
        exif_bytes: Optional[bytes],
        temp_candidates: list,
        current_best_path: Path,
        current_best_size: int,
        current_best_strategy: str,
        is_cancelled: Optional[Callable[[], bool]],
    ) -> Tuple[Path, int, str]:
        """Step down within safe readability bounds when disk output still exceeds target_bytes."""
        best_path = current_best_path
        best_size = current_best_size
        best_strategy = current_best_strategy

        min_dim = int(profile["min_dim"])  # type: ignore[arg-type]
        orig_min_dim = min(base_img.width, base_img.height)
        effective_min_dim = min(orig_min_dim, min_dim)
        dim_floor_scale = effective_min_dim / float(max(1, orig_min_dim))

        hard_min_scale = float(profile["hard_min_scale"])  # type: ignore[arg-type]
        candidate_scales: List[float] = []
        for s in (hard_min_scale, dim_floor_scale):
            if 0.0 < s <= 1.0 and all(abs(s - existing) > 0.002 for existing in candidate_scales):
                candidate_scales.append(s)
        candidate_scales.sort(reverse=True)

        if fmt in ("JPEG", "WEBP", "AVIF", "TIFF"):
            hard_min_q = int(profile["hard_min_q"])  # type: ignore[arg-type]
            if preference == QualityPreference.HIGH_READABILITY:
                q_steps = [hard_min_q]
            elif preference == QualityPreference.BALANCED:
                q_steps = [q for q in (hard_min_q, max(12, hard_min_q - 2)) if 12 <= q <= hard_min_q]
            else:
                q_steps = [q for q in (hard_min_q, 10) if 10 <= q <= hard_min_q]
            q_steps = sorted(set(q_steps), reverse=True)

            # Drop EXIF/ICC metadata during strict ceiling enforcement so huge headers cannot overflow target
            for scale in candidate_scales:
                working_img = self._resize_for_scale(base_img, scale, fast=False)
                for q in q_steps:
                    if self._cancelled(is_cancelled):
                        raise CompressionCancelled()
                    cand_bytes = self._encode_bytes(
                        working_img, fmt, q, None, None, None, fast_probe=False
                    )
                    strat = f"{fmt.lower()}_guard_s{round(scale, 4)}_q{q}"
                    if len(cand_bytes) < best_size:
                        best_path, best_size = self._write_temp_bytes(cand_bytes, suffix, temp_candidates)
                        best_strategy = strat
                    if len(cand_bytes) <= target_bytes:
                        if best_path is current_best_path or best_size > len(cand_bytes):
                            best_path, best_size = self._write_temp_bytes(cand_bytes, suffix, temp_candidates)
                            best_strategy = strat
                        return best_path, best_size, best_strategy

            if preference == QualityPreference.MAX_COMPACT:
                # Extra bounded downscale pass when hard_min_scale still exceeds target
                orig_min_dim = min(base_img.width, base_img.height)
                extra_floor = 16.0 / float(max(1, orig_min_dim))
                cur = min(candidate_scales) * 0.72 if candidate_scales else 0.5
                for _ in range(5):
                    s = max(extra_floor, cur)
                    if s >= (min(candidate_scales) if candidate_scales else 1.0) - 0.002:
                        cur *= 0.72
                        continue
                    working_img = self._resize_for_scale(base_img, s, fast=False)
                    if self._cancelled(is_cancelled):
                        raise CompressionCancelled()
                    cand_bytes = self._encode_bytes(
                        working_img, fmt, 10, None, None, None, fast_probe=False
                    )
                    strat = f"{fmt.lower()}_guard_s{round(s, 4)}_q10"
                    if len(cand_bytes) < best_size:
                        best_path, best_size = self._write_temp_bytes(cand_bytes, suffix, temp_candidates)
                        best_strategy = strat
                    if len(cand_bytes) <= target_bytes:
                        return best_path, best_size, best_strategy
                    if s <= extra_floor + 1e-4:
                        break
                    cur = s * 0.72
            return best_path, best_size, best_strategy

        quant_steps = [64, 32] if preference == QualityPreference.HIGH_READABILITY else [32, 16]
        for scale in candidate_scales:
            working_img = self._resize_for_scale(base_img, scale, fast=False)
            for colors in quant_steps:
                if self._cancelled(is_cancelled):
                    raise CompressionCancelled()
                cand_bytes = self._encode_bytes(
                    working_img, "PNG", 90, colors, None, None, fast_probe=False, dither=_DITHER_NONE
                )
                strat = f"png_guard_s{round(scale, 4)}_quant{colors}"
                if len(cand_bytes) < best_size:
                    best_path, best_size = self._write_temp_bytes(cand_bytes, suffix, temp_candidates)
                    best_strategy = strat
                if len(cand_bytes) <= target_bytes:
                    return best_path, best_size, best_strategy

        if preference == QualityPreference.MAX_COMPACT:
            orig_min_dim = min(base_img.width, base_img.height)
            extra_floor = 16.0 / float(max(1, orig_min_dim))
            cur = min(candidate_scales) * 0.72 if candidate_scales else 0.5
            for _ in range(5):
                s = max(extra_floor, cur)
                working_img = self._resize_for_scale(base_img, s, fast=False)
                for colors in (16, 8):
                    if self._cancelled(is_cancelled):
                        raise CompressionCancelled()
                    cand_bytes = self._encode_bytes(
                        working_img, "PNG", 90, colors, None, None, fast_probe=False, dither=_DITHER_NONE
                    )
                    strat = f"png_guard_s{round(s, 4)}_quant{colors}"
                    if len(cand_bytes) < best_size:
                        best_path, best_size = self._write_temp_bytes(cand_bytes, suffix, temp_candidates)
                        best_strategy = strat
                    if len(cand_bytes) <= target_bytes:
                        return best_path, best_size, best_strategy
                if s <= extra_floor + 1e-4:
                    break
                cur = s * 0.72

        return best_path, best_size, best_strategy

    def _enforce_gif_target_ceiling(
        self,
        frames: List[Image.Image],
        durations: List[int],
        loop: int,
        suffix: str,
        target_bytes: int,
        profile: Dict[str, object],
        preference: QualityPreference,
        temp_candidates: list,
        current_best_path: Path,
        current_best_size: int,
        current_best_strategy: str,
        is_cancelled: Optional[Callable[[], bool]],
    ) -> Tuple[Path, int, str]:
        """Bounded scale, palette, and frame-subsample fallback for GIF strict ceilings."""
        best_path = current_best_path
        best_size = current_best_size
        best_strategy = current_best_strategy
        if not frames:
            return best_path, best_size, best_strategy

        base = frames[0]
        orig_min_dim = min(base.width, base.height)
        hard_min_scale = float(profile["hard_min_scale"])  # type: ignore[arg-type]
        extra_floor = 16.0 / float(max(1, orig_min_dim))

        color_steps = (32, 16) if preference == QualityPreference.HIGH_READABILITY else (16, 8)
        scale_steps: List[float] = []
        s = min(hard_min_scale, 0.5)
        while s >= extra_floor:
            scale_steps.append(round(s, 4))
            if s <= extra_floor + 1e-4:
                break
            s *= 0.65
        if not scale_steps:
            scale_steps.append(round(extra_floor, 4))
        scale_steps = scale_steps[:4]

        # First try keeping all frames at smaller scales / tighter palettes
        for scale in scale_steps:
            for colors in color_steps:
                if self._cancelled(is_cancelled):
                    raise CompressionCancelled()
                cand = self._encode_gif_bytes(frames, durations, loop, scale, colors)
                strat = f"gif_guard_s{scale}_c{colors}"
                if len(cand) < best_size:
                    best_path, best_size = self._write_temp_bytes(cand, suffix, temp_candidates)
                    best_strategy = strat
                if len(cand) <= target_bytes:
                    return best_path, best_size, best_strategy

        # Bounded frame-subsampling fallback only for animated GIFs when still > target
        if len(frames) > 2 and preference == QualityPreference.MAX_COMPACT:
            for stride in (2, 3, 4):
                sub_frames = frames[::stride]
                if not sub_frames:
                    continue
                if durations and len(durations) == len(frames):
                    sub_durs = [
                        sum(durations[i:i + stride])
                        for i in range(0, len(durations), stride)
                    ]
                else:
                    sub_durs = [max(20, (durations[0] if durations else 100) * stride)] * len(sub_frames)
                for scale in (scale_steps[0], scale_steps[-1]):
                    for colors in (16, 8):
                        if self._cancelled(is_cancelled):
                            raise CompressionCancelled()
                        cand = self._encode_gif_bytes(sub_frames, sub_durs, loop, scale, colors)
                        strat = f"gif_guard_f{stride}_s{scale}_c{colors}"
                        if len(cand) < best_size:
                            best_path, best_size = self._write_temp_bytes(cand, suffix, temp_candidates)
                            best_strategy = strat
                        if len(cand) <= target_bytes:
                            return best_path, best_size, best_strategy

        return best_path, best_size, best_strategy

    def _compress_smallest(
        self,
        base_img: Image.Image,
        fmt: str,
        suffix: str,
        profile: Dict[str, object],
        preference: QualityPreference,
        preserve_metadata: bool,
        exif_bytes: Optional[bytes],
        icc_profile: Optional[bytes],
        temp_candidates: list,
        progress_cb: Optional[Callable[[int], None]],
        is_cancelled: Optional[Callable[[], bool]],
    ) -> Tuple[Optional[Path], Optional[int], str]:
        if self._cancelled(is_cancelled):
            raise CompressionCancelled()

        best_bytes: Optional[bytes] = None
        best_strategy = ""
        best_meta: Optional[Tuple[Image.Image, int, Optional[int], Optional[bytes]]] = None

        def record(
            data: bytes,
            strat: str,
            w_img: Image.Image,
            q: int,
            quant: Optional[int],
            use_icc: Optional[bytes],
        ) -> None:
            nonlocal best_bytes, best_strategy, best_meta
            if best_bytes is None or len(data) < len(best_bytes):
                best_bytes = data
                best_strategy = strat
                best_meta = (w_img, q, quant, use_icc)

        min_dim = int(profile["smallest_min_dim"])  # type: ignore[arg-type]
        min_scale = float(profile["smallest_min_scale"])  # type: ignore[arg-type]
        floor_scale = self._floor_scale(base_img, min_scale, min_dim)

        scales: List[float] = [1.0]
        if floor_scale < 0.96:
            mid_scale = round((1.0 + floor_scale) / 2.0, 3)
            if 0.0 < mid_scale < 0.96 and abs(mid_scale - floor_scale) > 0.04:
                scales.append(mid_scale)
            scales.append(round(floor_scale, 4))

        use_icc = icc_profile if (preserve_metadata and preference == QualityPreference.HIGH_READABILITY) else None

        if fmt in ("JPEG", "WEBP", "AVIF", "TIFF"):
            qualities = list(profile["smallest_qualities"])  # type: ignore[arg-type]
            high_q = int(qualities[0])
            mid_q = int(qualities[min(1, len(qualities) - 1)])
            low_q = int(qualities[-1])

            candidates: List[Tuple[float, int]] = [(1.0, high_q), (1.0, mid_q), (1.0, low_q)]
            for s in scales[1:]:
                candidates.append((s, low_q))

            total = max(1, len(candidates))
            for idx, (scale, q) in enumerate(candidates):
                if self._cancelled(is_cancelled):
                    raise CompressionCancelled()
                working_img = self._resize_for_scale(base_img, scale, fast=False)
                data = self._encode_bytes(
                    working_img, fmt, q, None, exif_bytes, use_icc, fast_probe=(fmt == "WEBP")
                )
                record(data, f"{fmt.lower()}_smallest_s{scale}_q{q}", working_img, q, None, use_icc)
                if progress_cb:
                    progress_cb(min(90, 20 + int(((idx + 1) / float(total)) * 68)))

            if best_bytes is None or best_meta is None:
                return None, None, ""
            w_img, q, quant, icc = best_meta
            polished = self._polish_winner_bytes(w_img, fmt, q, quant, exif_bytes, icc, best_bytes)
            path, size = self._write_temp_bytes(polished, suffix, temp_candidates)
            return path, size, best_strategy

        # PNG: fast probe across scales & quantization levels, then polish winner at level=9
        quant_options: List[Optional[int]] = (
            [None, 256, 128]
            if preference == QualityPreference.HIGH_READABILITY
            else [None, 128, 64, 32]
            if preference == QualityPreference.BALANCED
            else [None, 128, 64, 32, 16]
        )

        total_steps = max(1, len(scales) * len(quant_options))
        step_idx = 0
        for scale in scales:
            working_img = self._resize_for_scale(base_img, scale, fast=False)
            for colors in quant_options:
                if self._cancelled(is_cancelled):
                    raise CompressionCancelled()
                strat = (
                    f"png_s{scale}_lossless"
                    if colors is None
                    else f"png_s{scale}_quant{colors}"
                )
                data = self._encode_bytes(
                    working_img,
                    fmt,
                    90,
                    colors,
                    exif_bytes,
                    use_icc,
                    fast_probe=True,
                    dither=_DITHER_NONE,
                )
                record(data, strat, working_img, 90, colors, use_icc)
                step_idx += 1
                if progress_cb:
                    progress_cb(min(90, 20 + int((step_idx / float(total_steps)) * 68)))

        if best_bytes is None or best_meta is None:
            return None, None, ""
        w_img, q, quant, icc = best_meta
        polished = self._polish_winner_bytes(w_img, fmt, q, quant, exif_bytes, icc, best_bytes)
        path, size = self._write_temp_bytes(polished, suffix, temp_candidates)
        return path, size, best_strategy

    def _compress_to_target(
        self,
        base_img: Image.Image,
        fmt: str,
        suffix: str,
        target_bytes: int,
        profile: Dict[str, object],
        preference: QualityPreference,
        exif_bytes: Optional[bytes],
        icc_profile: Optional[bytes],
        temp_candidates: list,
        progress_cb: Optional[Callable[[int], None]],
        is_cancelled: Optional[Callable[[], bool]],
    ) -> Tuple[Optional[Path], Optional[int], str]:
        search_ceiling = self._search_ceiling(target_bytes)
        min_dim = int(profile["min_dim"])  # type: ignore[arg-type]

        if fmt == "PNG":
            return self._compress_png_to_target(
                base_img=base_img,
                suffix=suffix,
                target_bytes=target_bytes,
                search_ceiling=search_ceiling,
                profile=profile,
                preference=preference,
                exif_bytes=exif_bytes,
                icc_profile=icc_profile,
                temp_candidates=temp_candidates,
                progress_cb=progress_cb,
                is_cancelled=is_cancelled,
            )

        best_bytes: Optional[bytes] = None
        best_strategy = ""
        best_under_bytes: Optional[bytes] = None
        best_under_strategy = ""
        best_under_meta: Optional[Tuple[Image.Image, int, Optional[bytes]]] = None

        def record(
            data: bytes,
            strat: str,
            w_img: Image.Image,
            q: int,
            use_icc: Optional[bytes],
        ) -> None:
            nonlocal best_bytes, best_strategy
            nonlocal best_under_bytes, best_under_strategy, best_under_meta
            sz = len(data)
            if best_bytes is None or sz < len(best_bytes):
                best_bytes = data
                best_strategy = strat
            if sz <= target_bytes:
                if (
                    best_under_bytes is None
                    or (sz <= search_ceiling and len(best_under_bytes) > search_ceiling)
                    or (sz <= search_ceiling and sz > len(best_under_bytes))
                    or (len(best_under_bytes) > search_ceiling and sz < len(best_under_bytes))
                ):
                    best_under_bytes = data
                    best_under_strategy = strat
                    best_under_meta = (w_img, q, use_icc)

        def binary_search_quality(
            working_img: Image.Image,
            scale: float,
            q_floor: int,
            q_ceil: int,
            use_icc: Optional[bytes],
        ) -> Optional[Tuple[bytes, str, Image.Image, int, Optional[bytes]]]:
            min_data = self._encode_bytes(
                working_img, fmt, q_floor, None, exif_bytes, use_icc, fast_probe=(fmt == "WEBP")
            )
            record(min_data, f"{fmt.lower()}_s{round(scale, 4)}_q{q_floor}", working_img, q_floor, use_icc)
            min_sz = len(min_data)

            if min_sz <= search_ceiling:
                low, high = q_floor, q_ceil
                win_data, win_q = min_data, q_floor
                while low <= high:
                    if self._cancelled(is_cancelled):
                        raise CompressionCancelled()
                    mid = (low + high) // 2
                    if mid == q_floor:
                        low = mid + 1
                        continue
                    probe_data = self._encode_bytes(
                        working_img, fmt, mid, None, exif_bytes, use_icc, fast_probe=(fmt == "WEBP")
                    )
                    record(probe_data, f"{fmt.lower()}_s{round(scale, 4)}_q{mid}", working_img, mid, use_icc)
                    if len(probe_data) <= search_ceiling:
                        win_data, win_q = probe_data, mid
                        low = mid + 1
                    else:
                        high = mid - 1
                return win_data, f"{fmt.lower()}_s{round(scale, 4)}_q{win_q}", working_img, win_q, use_icc

            if min_sz <= target_bytes and q_floor > int(profile["hard_min_q"]):  # type: ignore[arg-type]
                hard_min_q = int(profile["hard_min_q"])  # type: ignore[arg-type]
                for step_down in (5, 10):
                    nudge_q = max(hard_min_q, q_floor - step_down)
                    if nudge_q == q_floor:
                        break
                    nudge_data = self._encode_bytes(
                        working_img, fmt, nudge_q, None, exif_bytes, use_icc, fast_probe=(fmt == "WEBP")
                    )
                    record(nudge_data, f"{fmt.lower()}_s{round(scale, 4)}_q{nudge_q}", working_img, nudge_q, use_icc)
                    if len(nudge_data) <= search_ceiling:
                        return nudge_data, f"{fmt.lower()}_s{round(scale, 4)}_q{nudge_q}", working_img, nudge_q, use_icc
                    if nudge_q == hard_min_q:
                        break
            return None

        init_q = int(profile["initial_q"])  # type: ignore[arg-type]
        min_q = int(profile["min_q"])  # type: ignore[arg-type]
        hard_min_q = int(profile["hard_min_q"])  # type: ignore[arg-type]
        phase1_floor = self._floor_scale(base_img, float(profile["min_scale"]), min_dim)  # type: ignore[arg-type]
        hard_floor = self._floor_scale(base_img, float(profile["hard_min_scale"]), min_dim)  # type: ignore[arg-type]
        dim_floor = self._floor_scale(base_img, 0.05, min_dim)

        def finish_hit(hit: Tuple[bytes, str, Image.Image, int, Optional[bytes]]) -> Tuple[Path, int, str]:
            data, strat, w_img, q, icc = hit
            polished = self._polish_winner_bytes(w_img, fmt, q, None, exif_bytes, icc, data)
            chosen = polished if len(polished) <= target_bytes else data
            chosen_strat = strat
            # If high-effort final encoding created significant headroom under target,
            # try stepping quality back up (bounded) so we converge closer to target_bytes.
            if (
                fmt in ("JPEG", "WEBP", "AVIF")
                and len(chosen) < int(target_bytes * 0.88)
                and q < 95
            ):
                lo_q, hi_q = q + 1, 95
                while lo_q <= hi_q:
                    if self._cancelled(is_cancelled):
                        raise CompressionCancelled()
                    mid_q = (lo_q + hi_q) // 2
                    up_bytes = self._encode_bytes(
                        w_img, fmt, mid_q, None, exif_bytes, icc, fast_probe=False
                    )
                    if len(up_bytes) <= target_bytes:
                        if len(up_bytes) > len(chosen):
                            chosen = up_bytes
                            scale_tag = strat.split("_q")[0]
                            chosen_strat = f"{scale_tag}_q{mid_q}"
                        lo_q = mid_q + 1
                    else:
                        hi_q = mid_q - 1
            return self._write_temp_bytes(chosen, suffix, temp_candidates) + (chosen_strat,)

        def search_band(
            low_scale: float,
            high_scale: float,
            q_floor: int,
            q_ceil: int,
            use_icc: Optional[bytes],
            prog_base: int,
            prog_span: int,
        ) -> Optional[Tuple[bytes, str, Image.Image, int, Optional[bytes]]]:
            if self._cancelled(is_cancelled):
                raise CompressionCancelled()

            # Try high_scale first (usually 1.0 in phase 1)
            high_img = self._resize_for_scale(base_img, high_scale, fast=False)
            hit_high = binary_search_quality(high_img, high_scale, q_floor, q_ceil, use_icc)
            if hit_high is not None:
                return hit_high

            if low_scale >= high_scale - 0.01:
                return None

            # Check floor of this band; if floor can't fit, skip binary search in this band
            low_img = self._resize_for_scale(base_img, low_scale, fast=False)
            low_min_data = self._encode_bytes(
                low_img, fmt, q_floor, None, exif_bytes, use_icc, fast_probe=(fmt == "WEBP")
            )
            record(low_min_data, f"{fmt.lower()}_s{round(low_scale, 4)}_q{q_floor}", low_img, q_floor, use_icc)
            if len(low_min_data) > target_bytes:
                if progress_cb:
                    progress_cb(min(92, prog_base + prog_span))
                return None

            # Binary search largest scale in [low_scale, high_scale] that fits under target
            lo, hi = low_scale, high_scale
            best_s = low_scale
            for step in range(5):
                if self._cancelled(is_cancelled):
                    raise CompressionCancelled()
                if hi - lo <= 0.03:
                    break
                mid_s = (lo + hi) / 2.0
                mid_img = self._resize_for_scale(base_img, mid_s, fast=True)
                mid_data = self._encode_bytes(
                    mid_img, fmt, q_floor, None, exif_bytes, use_icc, fast_probe=True
                )
                record(mid_data, f"{fmt.lower()}_s{round(mid_s, 4)}_q{q_floor}", mid_img, q_floor, use_icc)
                if len(mid_data) <= search_ceiling:
                    best_s = mid_s
                    lo = mid_s
                else:
                    hi = mid_s
                if progress_cb:
                    progress_cb(min(92, prog_base + int(((step + 1) / 5.0) * prog_span)))

            final_img = self._resize_for_scale(base_img, best_s, fast=False)
            hit_best = binary_search_quality(final_img, best_s, q_floor, q_ceil, use_icc)
            if hit_best is not None:
                return hit_best
            return None

        # Phase 1: Preferred readability bounds
        hit = search_band(phase1_floor, 1.0, min_q, init_q, icc_profile, 15, 50)
        if hit is not None:
            return finish_hit(hit)
        if best_under_bytes is not None and best_under_meta is not None:
            w_img, q, icc = best_under_meta
            return finish_hit((best_under_bytes, best_under_strategy, w_img, q, icc))

        # Phase 2a: Full/preferred scales at hard_min_q (dropping ICC metadata)
        hit = search_band(phase1_floor, 1.0, hard_min_q, min_q, None, 65, 12)
        if hit is not None:
            return finish_hit(hit)
        if best_under_bytes is not None and best_under_meta is not None:
            w_img, q, icc = best_under_meta
            return finish_hit((best_under_bytes, best_under_strategy, w_img, q, icc))

        # Phase 2b: Deeper scale down to hard_floor / dim_floor
        deepest_floor = min(hard_floor, dim_floor)
        if deepest_floor < phase1_floor - 0.01:
            hit = search_band(deepest_floor, phase1_floor, hard_min_q, min_q, None, 77, 15)
            if hit is not None:
                return finish_hit(hit)
            if best_under_bytes is not None and best_under_meta is not None:
                w_img, q, icc = best_under_meta
                return finish_hit((best_under_bytes, best_under_strategy, w_img, q, icc))

        if best_bytes is None:
            return None, None, ""
        p, s = self._write_temp_bytes(best_bytes, suffix, temp_candidates)
        return p, s, best_strategy

    def _compress_png_to_target(
        self,
        base_img: Image.Image,
        suffix: str,
        target_bytes: int,
        search_ceiling: int,
        profile: Dict[str, object],
        preference: QualityPreference,
        exif_bytes: Optional[bytes],
        icc_profile: Optional[bytes],
        temp_candidates: list,
        progress_cb: Optional[Callable[[int], None]],
        is_cancelled: Optional[Callable[[], bool]],
    ) -> Tuple[Optional[Path], Optional[int], str]:
        best_bytes: Optional[bytes] = None
        best_strategy = ""
        best_meta: Optional[Tuple[Image.Image, Optional[int], Optional[bytes]]] = None

        best_under_bytes: Optional[bytes] = None
        best_under_strategy = ""
        best_under_meta: Optional[Tuple[Image.Image, Optional[int], Optional[bytes]]] = None

        def record(
            data: bytes,
            strat: str,
            w_img: Image.Image,
            quant: Optional[int],
            use_icc: Optional[bytes],
        ) -> None:
            nonlocal best_bytes, best_strategy, best_meta
            nonlocal best_under_bytes, best_under_strategy, best_under_meta
            sz = len(data)
            if best_bytes is None or sz < len(best_bytes):
                best_bytes = data
                best_strategy = strat
                best_meta = (w_img, quant, use_icc)
            if sz <= target_bytes:
                if (
                    best_under_bytes is None
                    or (sz <= search_ceiling and len(best_under_bytes) > search_ceiling)
                    or (sz <= search_ceiling and sz > len(best_under_bytes))
                    or (len(best_under_bytes) > search_ceiling and sz < len(best_under_bytes))
                ):
                    best_under_bytes = data
                    best_under_strategy = strat
                    best_under_meta = (w_img, quant, use_icc)

        min_dim = int(profile["min_dim"])  # type: ignore[arg-type]
        phase1_floor = self._floor_scale(base_img, float(profile["min_scale"]), min_dim)  # type: ignore[arg-type]
        deep_floor = self._floor_scale(base_img, 0.05, min_dim)

        phase1_quant: List[Optional[int]] = (
            [None, 256]
            if preference == QualityPreference.HIGH_READABILITY
            else [None, int(profile["png_colors"]), 128, 64]  # type: ignore[arg-type]
        )
        deep_quant: List[Optional[int]] = (
            [128, 64, 32]
            if preference == QualityPreference.HIGH_READABILITY
            else [64, 32, 16]
        )

        def probe_scale(
            scale: float,
            quants: List[Optional[int]],
            use_icc: Optional[bytes],
        ) -> Optional[Tuple[bytes, str, Image.Image, Optional[int], Optional[bytes]]]:
            if self._cancelled(is_cancelled):
                raise CompressionCancelled()
            w_img = self._resize_for_scale(base_img, scale, fast=False)
            # Fast gate: test deepest quant first; if it still exceeds target_bytes,
            # verify at compress_level=9 before rejecting (level-4 can be 15-35% larger).
            if len(quants) > 1:
                deep_q = quants[-1]
                deep_strat = (
                    f"png_s{round(scale, 4)}_lossless"
                    if deep_q is None
                    else f"png_s{round(scale, 4)}_quant{deep_q}"
                )
                deep_data = self._encode_bytes(
                    w_img, "PNG", 90, deep_q, exif_bytes, use_icc, fast_probe=True, dither=_DITHER_NONE
                )
                record(deep_data, deep_strat, w_img, deep_q, use_icc)
                if len(deep_data) > target_bytes:
                    confirm_mult = 2.0 if scale >= 0.99 else 1.45
                    if len(deep_data) <= int(target_bytes * confirm_mult):
                        deep_data_l9 = self._encode_bytes(
                            w_img, "PNG", 90, deep_q, exif_bytes, use_icc, fast_probe=False, dither=_DITHER_NONE
                        )
                        record(deep_data_l9, deep_strat, w_img, deep_q, use_icc)
                        if len(deep_data_l9) <= target_bytes:
                            deep_data = deep_data_l9
                        else:
                            return None
                    else:
                        return None
                if len(deep_data) <= search_ceiling:
                    # Try lighter quants (higher quality) from best to worst while keeping under ceiling
                    for colors in quants[:-1]:
                        if self._cancelled(is_cancelled):
                            raise CompressionCancelled()
                        strat = (
                            f"png_s{round(scale, 4)}_lossless"
                            if colors is None
                            else f"png_s{round(scale, 4)}_quant{colors}"
                        )
                        data = self._encode_bytes(
                            w_img, "PNG", 90, colors, exif_bytes, use_icc, fast_probe=True, dither=_DITHER_NONE
                        )
                        record(data, strat, w_img, colors, use_icc)
                        if len(data) <= search_ceiling:
                            return data, strat, w_img, colors, use_icc
                    return deep_data, deep_strat, w_img, deep_q, use_icc
                return deep_data, deep_strat, w_img, deep_q, use_icc

            for colors in quants:
                if self._cancelled(is_cancelled):
                    raise CompressionCancelled()
                strat = (
                    f"png_s{round(scale, 4)}_lossless"
                    if colors is None
                    else f"png_s{round(scale, 4)}_quant{colors}"
                )
                data = self._encode_bytes(
                    w_img,
                    "PNG",
                    90,
                    colors,
                    exif_bytes,
                    use_icc,
                    fast_probe=True,
                    dither=_DITHER_NONE,
                )
                record(data, strat, w_img, colors, use_icc)
                if len(data) <= search_ceiling:
                    return data, strat, w_img, colors, use_icc
            return None

        def polish_and_commit(
            data: bytes,
            strat: str,
            w_img: Image.Image,
            quant: Optional[int],
            use_icc: Optional[bytes],
        ) -> Tuple[Path, int, str]:
            polished = self._polish_winner_bytes(w_img, "PNG", 90, quant, exif_bytes, use_icc, data)
            chosen = polished if len(polished) <= target_bytes or len(polished) < len(data) else data
            chosen_strat = strat
            # If level-9 polishing opened significant headroom, try higher color counts at level-9
            if quant is not None and len(chosen) < int(target_bytes * 0.85):
                upgrade_quants: List[Optional[int]] = [q for q in (None, 256, 128, 64, 32) if q is None or q > quant]
                for up_q in upgrade_quants:
                    if self._cancelled(is_cancelled):
                        raise CompressionCancelled()
                    up_data = self._encode_bytes(
                        w_img, "PNG", 90, up_q, exif_bytes, use_icc, fast_probe=False, dither=_DITHER_NONE
                    )
                    if len(up_data) <= target_bytes:
                        chosen = up_data
                        scale_tag = strat.rsplit("_", 1)[0]
                        chosen_strat = f"{scale_tag}_lossless" if up_q is None else f"{scale_tag}_quant{up_q}"
                        break
            p, s = self._write_temp_bytes(chosen, suffix, temp_candidates)
            return p, s, chosen_strat

        def search_png_band(
            low_scale: float,
            high_scale: float,
            quants: List[Optional[int]],
            use_icc: Optional[bytes],
            prog_base: int,
            prog_span: int,
        ) -> Optional[Tuple[bytes, str, Image.Image, Optional[int], Optional[bytes]]]:
            hit_high = probe_scale(high_scale, quants, use_icc)
            if hit_high is not None:
                return hit_high
            if low_scale >= high_scale - 0.01:
                return None

            # Quick check at band floor using deepest quant
            floor_img = self._resize_for_scale(base_img, low_scale, fast=False)
            deepest_q = quants[-1]
            floor_data = self._encode_bytes(
                floor_img, "PNG", 90, deepest_q, exif_bytes, use_icc, fast_probe=True, dither=_DITHER_NONE
            )
            record(
                floor_data,
                f"png_s{round(low_scale, 4)}_quant{deepest_q}" if deepest_q else f"png_s{round(low_scale, 4)}_lossless",
                floor_img,
                deepest_q,
                use_icc,
            )
            if len(floor_data) > target_bytes:
                if progress_cb:
                    progress_cb(min(92, prog_base + prog_span))
                return None

            lo, hi = low_scale, high_scale
            best_s = low_scale
            for step in range(5):
                if self._cancelled(is_cancelled):
                    raise CompressionCancelled()
                if hi - lo <= 0.03:
                    break
                mid_s = (lo + hi) / 2.0
                mid_img = self._resize_for_scale(base_img, mid_s, fast=True)
                mid_data = self._encode_bytes(
                    mid_img, "PNG", 90, deepest_q, exif_bytes, use_icc, fast_probe=True, dither=_DITHER_NONE
                )
                record(
                    mid_data,
                    f"png_s{round(mid_s, 4)}_quant{deepest_q}" if deepest_q else f"png_s{round(mid_s, 4)}_lossless",
                    mid_img,
                    deepest_q,
                    use_icc,
                )
                if len(mid_data) <= search_ceiling:
                    best_s = mid_s
                    lo = mid_s
                else:
                    hi = mid_s
                if progress_cb:
                    progress_cb(min(92, prog_base + int(((step + 1) / 5.0) * prog_span)))

            return probe_scale(best_s, quants, use_icc)

        # Phase 1: Preferred readability scales & quants
        hit = search_png_band(phase1_floor, 1.0, phase1_quant, icc_profile, 15, 45)
        if hit is not None:
            return polish_and_commit(*hit)
        if best_under_bytes is not None and best_under_meta is not None:
            return polish_and_commit(best_under_bytes, best_under_strategy, *best_under_meta)

        # Phase 2a: Deep quant on preferred band
        hit = search_png_band(phase1_floor, 1.0, deep_quant, None, 60, 15)
        if hit is not None:
            return polish_and_commit(*hit)
        if best_under_bytes is not None and best_under_meta is not None:
            return polish_and_commit(best_under_bytes, best_under_strategy, *best_under_meta)

        # Phase 2b: Deeper scale down to min_dim floor
        if deep_floor < phase1_floor - 0.01:
            hit = search_png_band(deep_floor, phase1_floor, deep_quant, None, 75, 17)
            if hit is not None:
                return polish_and_commit(*hit)
            if best_under_bytes is not None and best_under_meta is not None:
                return polish_and_commit(best_under_bytes, best_under_strategy, *best_under_meta)

        if best_bytes is not None and best_meta is not None:
            return polish_and_commit(best_bytes, best_strategy, *best_meta)
        return None, None, ""

    @staticmethod
    def _encode_gif_bytes(
        frames: List[Image.Image],
        durations: List[int],
        loop: int,
        scale: float,
        colors: Optional[int],
    ) -> bytes:
        prepared: List[Image.Image] = []
        for frame in frames:
            scaled = ImageCompressor._resize_for_scale(frame, scale, fast=False)
            if colors is not None:
                has_alpha = (
                    scaled.mode in ("RGBA", "LA")
                    and scaled.convert("RGBA").getchannel("A").getextrema()[0] < 255
                ) or (scaled.mode == "P" and "transparency" in scaled.info)
                if has_alpha:
                    rgba = scaled.convert("RGBA") if scaled.mode != "RGBA" else scaled
                    q_frame = rgba.quantize(colors=colors, method=_FASTOCTREE, dither=_DITHER_NONE)
                else:
                    rgb = scaled.convert("RGB") if scaled.mode != "RGB" else scaled
                    try:
                        q_frame = rgb.quantize(colors=colors, method=_MAXCOVERAGE, dither=_DITHER_NONE)
                    except Exception:
                        q_frame = rgb.quantize(colors=colors, method=_MEDIANCUT, dither=_DITHER_NONE)
                prepared.append(q_frame)
            elif scaled.mode != "P":
                prepared.append(scaled.convert("P", palette=Image.ADAPTIVE, colors=256))
            else:
                prepared.append(scaled)

        buf = io.BytesIO()
        first = prepared[0]
        if len(prepared) > 1:
            save_kw: Dict[str, object] = {
                "format": "GIF",
                "save_all": True,
                "append_images": prepared[1:],
                "loop": loop,
                "optimize": True,
                "disposal": 2,
            }
            if durations and len(durations) == len(prepared):
                save_kw["duration"] = durations
            elif durations:
                save_kw["duration"] = durations[0]
            first.save(buf, **save_kw)
        else:
            first.save(buf, format="GIF", optimize=True)
        return buf.getvalue()

    def _compress_gif(
        self,
        frames: List[Image.Image],
        durations: List[int],
        loop: int,
        suffix: str,
        mode: CompressionMode,
        target_bytes: int,
        profile: Dict[str, object],
        preference: QualityPreference,
        temp_candidates: list,
        progress_cb: Optional[Callable[[int], None]],
        is_cancelled: Optional[Callable[[], bool]],
    ) -> Tuple[Optional[Path], Optional[int], str]:
        if not frames:
            return None, None, ""

        base_frame = frames[0]
        min_dim = int(profile["min_dim"])  # type: ignore[arg-type]
        min_scale = float(
            profile["smallest_min_scale"]
            if mode == CompressionMode.SMALLEST
            else profile["min_scale"]
        )  # type: ignore[arg-type]
        hard_min_scale = float(profile["hard_min_scale"])  # type: ignore[arg-type]

        phase1_floor = self._floor_scale(base_frame, min_scale, min_dim)
        hard_floor = self._floor_scale(base_frame, hard_min_scale, min_dim)

        scales: List[float] = [1.0]
        if mode == CompressionMode.TARGET_SIZE:
            scales = self._build_scales(base_frame, phase1_floor, min_dim, step_size=0.14)
            if hard_floor < phase1_floor - 0.02:
                extra = self._build_scales(base_frame, hard_floor, min_dim, step_size=0.16)
                for s in extra:
                    if s < scales[-1] - 0.01:
                        scales.append(s)
        else:
            if phase1_floor < 0.96:
                scales.append(round((1.0 + phase1_floor) / 2.0, 3))
                scales.append(round(phase1_floor, 4))

        color_steps: List[Optional[int]] = (
            [256, 128, 64]
            if preference == QualityPreference.HIGH_READABILITY
            else [256, 128, 64, 32]
            if preference == QualityPreference.BALANCED
            else [128, 64, 32, 16]
        )

        best_bytes: Optional[bytes] = None
        best_strategy = ""
        best_under_bytes: Optional[bytes] = None
        best_under_strategy = ""

        total = max(1, len(scales) * len(color_steps))
        step_idx = 0
        for scale in scales:
            scale_hit = False
            for colors in color_steps:
                if self._cancelled(is_cancelled):
                    raise CompressionCancelled()
                data = self._encode_gif_bytes(frames, durations, loop, scale, colors)
                strat = f"gif_s{scale}_c{colors or 256}"
                if best_bytes is None or len(data) < len(best_bytes):
                    best_bytes = data
                    best_strategy = strat
                if mode == CompressionMode.TARGET_SIZE and len(data) <= target_bytes:
                    if best_under_bytes is None or len(data) > len(best_under_bytes):
                        best_under_bytes = data
                        best_under_strategy = strat
                    scale_hit = True
                    # Since color_steps is descending, the first hit at this scale is highest quality
                    p, s = self._write_temp_bytes(data, suffix, temp_candidates)
                    return p, s, strat
                step_idx += 1
                if progress_cb:
                    progress_cb(min(92, 15 + int((step_idx / float(total)) * 75)))
            if scale_hit:
                break

        chosen = best_under_bytes if best_under_bytes is not None else best_bytes
        chosen_strat = best_under_strategy if best_under_bytes is not None else best_strategy
        if chosen is None:
            return None, None, ""
        p, s = self._write_temp_bytes(chosen, suffix, temp_candidates)
        return p, s, chosen_strat
