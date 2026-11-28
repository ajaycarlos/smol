"""Image compression engine utilizing Pillow.

Optimizes JPEG, PNG, and WEBP images safely using temporary files, searches
quality levels before scaling dimensions with LANCZOS, respects target size as a
ceiling without blindly destroying legibility, and never overwrites originals.
"""

from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple
from PIL import Image, ImageOps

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

_LANCZOS = getattr(Image, "Resampling", Image).LANCZOS
_FASTOCTREE = getattr(getattr(Image, "Quantize", Image), "FASTOCTREE", 2)


class CompressionCancelled(Exception):
    """Raised internally when a running compression job is cancelled."""


class ImageCompressor:
    """Performs safe, adaptive local image compression using Pillow."""

    _QUALITY_PROFILES: Dict[QualityPreference, Dict[str, object]] = {
        QualityPreference.HIGH_READABILITY: {
            "initial_q": 88,
            "min_q": 66,
            "hard_min_q": 28,
            "min_scale": 0.65,
            "hard_min_scale": 0.25,
            "min_dim": 220,
            "smallest_scales": (1.0, 0.85, 0.70),
            "smallest_qualities": (76, 66, 58),
            "smallest_min_dim": 480,
            "png_colors": 256,
        },
        QualityPreference.BALANCED: {
            "initial_q": 80,
            "min_q": 45,
            "hard_min_q": 22,
            "min_scale": 0.45,
            "hard_min_scale": 0.20,
            "min_dim": 180,
            "smallest_scales": (1.0, 0.75, 0.55, 0.42),
            "smallest_qualities": (68, 52, 38),
            "smallest_min_dim": 320,
            "png_colors": 256,
        },
        QualityPreference.MAX_COMPACT: {
            "initial_q": 72,
            "min_q": 28,
            "hard_min_q": 18,
            "min_scale": 0.28,
            "hard_min_scale": 0.16,
            "min_dim": 140,
            "smallest_scales": (1.0, 0.65, 0.45, 0.28),
            "smallest_qualities": (56, 40, 28),
            "smallest_min_dim": 220,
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

        temp_candidates = []
        best_temp: Optional[Path] = None
        best_size: Optional[int] = None
        best_strategy = ""

        try:
            with Image.open(str(source_path)) as opened:
                exif_bytes = (
                    opened.info.get("exif")
                    if settings.preserve_metadata
                    else None
                )
                icc_profile = opened.info.get("icc_profile")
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

            if settings.mode == CompressionMode.SMALLEST:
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
                job.output_path = None
                job.compressed_size = original_size
                job.kept_smaller_original = True
                job.strategy_used = best_strategy or "kept_original"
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
                job.output_path = None
                job.compressed_size = original_size
                job.kept_smaller_original = True
                job.strategy_used = best_strategy or "kept_original"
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
        raise ValueError(f"Unsupported image extension: {suffix}")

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
        temp_path = self.temp_manager.create_temp_file(suffix=suffix)
        temp_candidates.append(temp_path)

        save_kwargs: Dict[str, object] = {}
        target_img = img

        if fmt == "JPEG":
            save_kwargs = {
                "format": "JPEG",
                "quality": max(10, min(95, int(quality))),
                "optimize": True,
                "progressive": True,
            }
            if exif_bytes:
                save_kwargs["exif"] = exif_bytes
            if icc_profile:
                save_kwargs["icc_profile"] = icc_profile

        elif fmt == "WEBP":
            save_kwargs = {
                "format": "WEBP",
                "quality": max(10, min(95, int(quality))),
                "method": 6,
            }
            if exif_bytes:
                save_kwargs["exif"] = exif_bytes
            if icc_profile:
                save_kwargs["icc_profile"] = icc_profile

        elif fmt == "PNG":
            if quantize_colors is not None:
                work_img = target_img
                if work_img.mode == "P":
                    has_alpha = "transparency" in work_img.info
                    work_img = work_img.convert("RGBA" if has_alpha else "RGB")
                elif work_img.mode not in ("RGBA", "RGB"):
                    work_img = work_img.convert("RGBA")
                method = _FASTOCTREE if work_img.mode == "RGBA" else 0
                target_img = work_img.quantize(colors=quantize_colors, method=method)
            save_kwargs = {
                "format": "PNG",
                "optimize": True,
                "compress_level": 9,
            }

        target_img.save(str(temp_path), **save_kwargs)
        size = temp_path.stat().st_size
        return temp_path, size

    @staticmethod
    def _search_ceiling(target_bytes: int) -> int:
        """Apply a small safety margin below target_bytes during search/encoding."""
        if target_bytes <= 1000:
            return target_bytes
        margin = min(4000, max(64, int(target_bytes * 0.015)))
        return max(1000, target_bytes - margin)

    @staticmethod
    def _build_scales(
        base_img: Image.Image,
        min_scale: float,
        min_dim: int,
        step_size: float = 0.12,
    ) -> List[float]:
        """Build descending scale factors down to min_scale while respecting min_dim."""
        orig_min_dim = min(base_img.width, base_img.height)
        effective_min_dim = min(orig_min_dim, min_dim)
        dim_floor_scale = effective_min_dim / float(max(1, orig_min_dim))
        floor_scale = max(min_scale, dim_floor_scale)

        scales = [1.0]
        step = round(1.0 - step_size, 2)
        while step >= floor_scale - 1e-6:
            if step < 1.0:
                scales.append(round(step, 2))
            step -= step_size
        if floor_scale < 1.0 and scales[-1] - floor_scale > 0.005:
            scales.append(round(floor_scale, 4))
        return scales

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

        if fmt in ("JPEG", "WEBP"):
            hard_min_q = int(profile["hard_min_q"])  # type: ignore[arg-type]
            if preference == QualityPreference.HIGH_READABILITY:
                q_steps = [hard_min_q]
            elif preference == QualityPreference.BALANCED:
                q_steps = [q for q in (hard_min_q, hard_min_q - 2, hard_min_q - 4, 16) if 16 <= q <= hard_min_q]
            else:
                q_steps = [q for q in (hard_min_q, hard_min_q - 2, 14) if 14 <= q <= hard_min_q]
            q_steps = sorted(set(q_steps), reverse=True)

            for scale in candidate_scales:
                if scale == 1.0:
                    working_img = base_img
                else:
                    new_w = max(16, int(round(base_img.width * scale)))
                    new_h = max(16, int(round(base_img.height * scale)))
                    working_img = base_img.resize((new_w, new_h), _LANCZOS)

                for q in q_steps:
                    if self._cancelled(is_cancelled):
                        raise CompressionCancelled()
                    cand_p, cand_s = self._encode_candidate(
                        working_img, fmt, suffix, q, None, exif_bytes, None, temp_candidates
                    )
                    strat = f"{fmt.lower()}_guard_s{round(scale, 4)}_q{q}"
                    if cand_s < best_size:
                        best_path, best_size, best_strategy = cand_p, cand_s, strat
                    if cand_s <= target_bytes:
                        return cand_p, cand_s, strat
            return best_path, best_size, best_strategy

        quant_steps = [64, 32] if preference == QualityPreference.HIGH_READABILITY else [32, 16]
        for scale in candidate_scales:
            if scale == 1.0:
                working_img = base_img
            else:
                new_w = max(16, int(round(base_img.width * scale)))
                new_h = max(16, int(round(base_img.height * scale)))
                working_img = base_img.resize((new_w, new_h), _LANCZOS)

            for colors in quant_steps:
                if self._cancelled(is_cancelled):
                    raise CompressionCancelled()
                cand_p, cand_s = self._encode_candidate(
                    working_img, "PNG", suffix, 90, colors, exif_bytes, None, temp_candidates
                )
                strat = f"png_guard_s{round(scale, 4)}_quant{colors}"
                if cand_s < best_size:
                    best_path, best_size, best_strategy = cand_p, cand_s, strat
                if cand_s <= target_bytes:
                    return cand_p, cand_s, strat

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

        best_path: Optional[Path] = None
        best_size: Optional[int] = None
        best_strategy = ""

        def record(p: Path, s: int, strat: str) -> None:
            nonlocal best_path, best_size, best_strategy
            if best_size is None or s < best_size:
                best_path, best_size, best_strategy = p, s, strat

        raw_scales = list(profile["smallest_scales"])  # type: ignore[arg-type]
        min_dim = int(profile["smallest_min_dim"])  # type: ignore[arg-type]
        orig_min_dim = min(base_img.width, base_img.height)
        effective_min_dim = min(orig_min_dim, min_dim)

        scales: List[float] = []
        for s in raw_scales:
            if s == 1.0 or int(round(orig_min_dim * float(s))) >= effective_min_dim:
                scales.append(float(s))
        if not scales:
            scales = [1.0]
        elif orig_min_dim > effective_min_dim:
            floor_s = round(effective_min_dim / float(orig_min_dim), 2)
            if floor_s < scales[-1] and floor_s >= float(raw_scales[-1]):
                scales.append(floor_s)

        if fmt in ("JPEG", "WEBP"):
            qualities = list(profile["smallest_qualities"])  # type: ignore[arg-type]
            lowest_q = int(qualities[-1])
            mid_q = int(qualities[min(1, len(qualities) - 1)])

            # Probe full-res quality sweep and progressively smaller readable scales
            candidates: List[Tuple[float, int, Optional[bytes]]] = [
                (1.0, int(qualities[0]), icc_profile),
                (1.0, mid_q, icc_profile),
                (1.0, lowest_q, None if not preserve_metadata else icc_profile),
            ]
            for s in scales[1:]:
                use_icc = None if (not preserve_metadata and preference != QualityPreference.HIGH_READABILITY) else icc_profile
                candidates.append((s, lowest_q, use_icc))

            total = max(1, len(candidates))
            for idx, (scale, q, use_icc) in enumerate(candidates):
                if self._cancelled(is_cancelled):
                    raise CompressionCancelled()
                if scale == 1.0:
                    working_img = base_img
                else:
                    new_w = max(16, int(round(base_img.width * scale)))
                    new_h = max(16, int(round(base_img.height * scale)))
                    working_img = base_img.resize((new_w, new_h), _LANCZOS)

                path, size = self._encode_candidate(
                    working_img, fmt, suffix, q, None, exif_bytes, use_icc, temp_candidates
                )
                record(path, size, f"{fmt.lower()}_smallest_s{scale}_q{q}")
                if progress_cb:
                    progress_cb(min(92, 20 + int(((idx + 1) / float(total)) * 70)))

            return best_path, best_size, best_strategy

        # PNG: compare lossless optimization vs palette quantization across readable scales
        quant_options: List[Optional[int]] = (
            [None, 256, 128]
            if preference == QualityPreference.HIGH_READABILITY
            else [None, 256, 128, 64]
            if preference == QualityPreference.BALANCED
            else [None, 128, 64, 32]
        )

        total_steps = max(1, len(scales) * len(quant_options))
        step_idx = 0
        for scale in scales:
            if scale == 1.0:
                working_img = base_img
            else:
                new_w = max(16, int(round(base_img.width * scale)))
                new_h = max(16, int(round(base_img.height * scale)))
                working_img = base_img.resize((new_w, new_h), _LANCZOS)

            for colors in quant_options:
                if self._cancelled(is_cancelled):
                    raise CompressionCancelled()
                strat = (
                    f"png_s{scale}_lossless"
                    if colors is None
                    else f"png_s{scale}_quant{colors}"
                )
                p, s = self._encode_candidate(
                    working_img, fmt, suffix, 90, colors, exif_bytes, icc_profile, temp_candidates
                )
                record(p, s, strat)
                step_idx += 1
                if progress_cb:
                    progress_cb(min(92, 20 + int((step_idx / float(total_steps)) * 70)))

        return best_path, best_size, best_strategy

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

        phase1_scales = self._build_scales(
            base_img,
            min_scale=float(profile["min_scale"]),  # type: ignore[arg-type]
            min_dim=min_dim,
            step_size=0.12,
        )
        phase2_scales_all = self._build_scales(
            base_img,
            min_scale=float(profile["hard_min_scale"]),  # type: ignore[arg-type]
            min_dim=min_dim,
            step_size=0.10,
        )
        phase2_extra_scales = [
            s for s in phase2_scales_all if all(abs(s - p1) > 0.015 for p1 in phase1_scales)
        ]
        # On high-resolution images, allow stepping down to the min_dim readability floor
        # when hard_min_scale is still above min_dim.
        phase2_floor_scales_all = self._build_scales(
            base_img,
            min_scale=0.05,
            min_dim=min_dim,
            step_size=0.06,
        )
        phase2_deep_scales = [
            s
            for s in phase2_floor_scales_all
            if s < (phase2_scales_all[-1] - 0.015)
        ]

        if fmt == "PNG":
            return self._compress_png_to_target(
                base_img=base_img,
                suffix=suffix,
                target_bytes=target_bytes,
                search_ceiling=search_ceiling,
                phase1_scales=phase1_scales,
                phase2_scales=phase2_scales_all + phase2_deep_scales,
                profile=profile,
                preference=preference,
                exif_bytes=exif_bytes,
                icc_profile=icc_profile,
                temp_candidates=temp_candidates,
                progress_cb=progress_cb,
                is_cancelled=is_cancelled,
            )

        best_path: Optional[Path] = None
        best_size: Optional[int] = None
        best_strategy = ""
        best_under_path: Optional[Path] = None
        best_under_size: Optional[int] = None
        best_under_strategy = ""

        def record(p: Path, s: int, strat: str) -> None:
            nonlocal best_path, best_size, best_strategy
            nonlocal best_under_path, best_under_size, best_under_strategy
            if best_size is None or s < best_size:
                best_path, best_size, best_strategy = p, s, strat
            if s <= target_bytes:
                if (
                    best_under_size is None
                    or (s <= search_ceiling and best_under_size > search_ceiling)
                    or (s <= search_ceiling and s > best_under_size)
                    or (best_under_size > search_ceiling and s < best_under_size)
                ):
                    best_under_path, best_under_size, best_under_strategy = p, s, strat

        init_q = int(profile["initial_q"])  # type: ignore[arg-type]
        min_q = int(profile["min_q"])  # type: ignore[arg-type]
        hard_min_q = int(profile["hard_min_q"])  # type: ignore[arg-type]

        def search_scales(
            scales: List[float],
            q_floor: int,
            q_ceil: int,
            use_icc: Optional[bytes],
            progress_base: int,
            progress_span: int,
        ) -> Optional[Tuple[Path, int, str]]:
            for idx, scale in enumerate(scales):
                if self._cancelled(is_cancelled):
                    raise CompressionCancelled()

                if scale == 1.0:
                    working_img = base_img
                else:
                    new_w = max(16, int(round(base_img.width * scale)))
                    new_h = max(16, int(round(base_img.height * scale)))
                    working_img = base_img.resize((new_w, new_h), _LANCZOS)

                min_path, min_size = self._encode_candidate(
                    working_img, fmt, suffix, q_floor, None, exif_bytes, use_icc, temp_candidates
                )
                record(min_path, min_size, f"{fmt.lower()}_s{scale}_q{q_floor}")

                if progress_cb:
                    progress_cb(min(92, progress_base + int(((idx + 1) / float(max(1, len(scales)))) * progress_span)))

                if min_size <= search_ceiling:
                    low, high = q_floor, q_ceil
                    winner_path, winner_size, winner_q = min_path, min_size, q_floor
                    while low <= high:
                        if self._cancelled(is_cancelled):
                            raise CompressionCancelled()
                        mid = (low + high) // 2
                        if mid == q_floor:
                            low = mid + 1
                            continue
                        probe_path, probe_size = self._encode_candidate(
                            working_img, fmt, suffix, mid, None, exif_bytes, use_icc, temp_candidates
                        )
                        record(probe_path, probe_size, f"{fmt.lower()}_s{scale}_q{mid}")
                        if probe_size <= search_ceiling:
                            winner_path, winner_size, winner_q = probe_path, probe_size, mid
                            low = mid + 1
                        else:
                            high = mid - 1
                    return winner_path, winner_size, f"{fmt.lower()}_s{scale}_q{winner_q}"

                # Near-ceiling band: strictly <= target_bytes, try nudging quality slightly down
                # to gain the safety margin without unnecessary resizing
                if min_size <= target_bytes and q_floor > hard_min_q:
                    for step_down in (5, 10):
                        nudge_q = max(hard_min_q, q_floor - step_down)
                        if nudge_q == q_floor:
                            break
                        nudge_p, nudge_s = self._encode_candidate(
                            working_img, fmt, suffix, nudge_q, None, exif_bytes, use_icc, temp_candidates
                        )
                        record(nudge_p, nudge_s, f"{fmt.lower()}_s{scale}_q{nudge_q}")
                        if nudge_s <= search_ceiling:
                            return nudge_p, nudge_s, f"{fmt.lower()}_s{scale}_q{nudge_q}"
                        if nudge_q == hard_min_q:
                            break
            return None

        # Phase 1: Preferred readability bounds
        hit = search_scales(phase1_scales, min_q, init_q, icc_profile, 15, 50)
        if hit is not None:
            return hit
        if best_under_path is not None and best_under_size is not None:
            return best_under_path, best_under_size, best_under_strategy

        # Phase 2: Strict-ceiling fallback pushing deeper within safe legibility bounds
        # First retry original/preferred scales at hard_min_q (dropping heavy ICC if needed)
        hit = search_scales(phase1_scales, hard_min_q, min_q, None, 65, 12)
        if hit is not None:
            return hit
        if best_under_path is not None and best_under_size is not None:
            return best_under_path, best_under_size, best_under_strategy

        if phase2_extra_scales:
            hit = search_scales(phase2_extra_scales, hard_min_q, min_q, None, 77, 10)
            if hit is not None:
                return hit
            if best_under_path is not None and best_under_size is not None:
                return best_under_path, best_under_size, best_under_strategy

        if phase2_deep_scales:
            hit = search_scales(phase2_deep_scales, hard_min_q, min_q, None, 87, 5)
            if hit is not None:
                return hit
            if best_under_path is not None and best_under_size is not None:
                return best_under_path, best_under_size, best_under_strategy

        return best_path, best_size, best_strategy

    def _compress_png_to_target(
        self,
        base_img: Image.Image,
        suffix: str,
        target_bytes: int,
        search_ceiling: int,
        phase1_scales: List[float],
        phase2_scales: List[float],
        profile: Dict[str, object],
        preference: QualityPreference,
        exif_bytes: Optional[bytes],
        icc_profile: Optional[bytes],
        temp_candidates: list,
        progress_cb: Optional[Callable[[int], None]],
        is_cancelled: Optional[Callable[[], bool]],
    ) -> Tuple[Optional[Path], Optional[int], str]:
        best_path: Optional[Path] = None
        best_size: Optional[int] = None
        best_strategy = ""
        best_under_path: Optional[Path] = None
        best_under_size: Optional[int] = None
        best_under_strategy = ""

        def record(p: Path, s: int, strat: str) -> None:
            nonlocal best_path, best_size, best_strategy
            nonlocal best_under_path, best_under_size, best_under_strategy
            if best_size is None or s < best_size:
                best_path, best_size, best_strategy = p, s, strat
            if s <= target_bytes:
                if (
                    best_under_size is None
                    or (s <= search_ceiling and best_under_size > search_ceiling)
                    or (s <= search_ceiling and s > best_under_size)
                    or (best_under_size > search_ceiling and s < best_under_size)
                ):
                    best_under_path, best_under_size, best_under_strategy = p, s, strat

        phase1_quant: List[Optional[int]] = (
            [None, 256]
            if preference == QualityPreference.HIGH_READABILITY
            else [None, int(profile["png_colors"]), 128, 64]  # type: ignore[arg-type]
        )
        phase2_quant: List[Optional[int]] = [128, 64, 32]

        def run_pass(
            scales: List[float],
            quants: List[Optional[int]],
            use_icc: Optional[bytes],
            progress_base: int,
            progress_span: int,
        ) -> Optional[Tuple[Path, int, str]]:
            for idx, scale in enumerate(scales):
                if self._cancelled(is_cancelled):
                    raise CompressionCancelled()

                if scale == 1.0:
                    working_img = base_img
                else:
                    new_w = max(16, int(round(base_img.width * scale)))
                    new_h = max(16, int(round(base_img.height * scale)))
                    working_img = base_img.resize((new_w, new_h), _LANCZOS)

                for colors in quants:
                    if self._cancelled(is_cancelled):
                        raise CompressionCancelled()
                    strat = (
                        f"png_s{scale}_lossless"
                        if colors is None
                        else f"png_s{scale}_quant{colors}"
                    )
                    p, s = self._encode_candidate(
                        working_img, "PNG", suffix, 90, colors, exif_bytes, use_icc, temp_candidates
                    )
                    record(p, s, strat)
                    if s <= search_ceiling:
                        return p, s, strat

                if progress_cb:
                    progress_cb(min(92, progress_base + int(((idx + 1) / float(max(1, len(scales)))) * progress_span)))
            return None

        hit = run_pass(phase1_scales, phase1_quant, icc_profile, 15, 50)
        if hit is not None:
            return hit
        if best_under_path is not None and best_under_size is not None:
            return best_under_path, best_under_size, best_under_strategy

        # Avoid re-running scale/quant pairs already tried in phase1
        phase2_extra_only = [
            s for s in phase2_scales if all(abs(s - p1) > 0.015 for p1 in phase1_scales)
        ]
        phase1_deep_quant: List[Optional[int]] = (
            [128, 64, 32] if preference == QualityPreference.HIGH_READABILITY else [32]
        )
        hit = run_pass(phase1_scales, phase1_deep_quant, None, 65, 12)
        if hit is not None:
            return hit
        if best_under_path is not None and best_under_size is not None:
            return best_under_path, best_under_size, best_under_strategy

        if phase2_extra_only:
            hit = run_pass(phase2_extra_only, phase2_quant, None, 77, 15)
            if hit is not None:
                return hit
            if best_under_path is not None and best_under_size is not None:
                return best_under_path, best_under_size, best_under_strategy

        return best_path, best_size, best_strategy
