"""Container, Office document, SVG, and ZIP archive compression engine.

Handles:
- Office & E-Book ZIP containers (.docx, .pptx, .xlsx, .odt, .ods, .odp, .epub)
  by optimizing embedded raster images with Pillow and repacking at Deflate level 9.
- SVG vector graphics (.svg) via safe lossless XML comment/metadata/whitespace stripping.
- ZIP archives (.zip) via lossless Deflate level 9 repacking.
"""

import io
from pathlib import Path
import re
from typing import Callable, Dict, List, Optional, Tuple
import xml.etree.ElementTree as ET
import zipfile

from smol.core.image_compressor import ImageCompressor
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

_EMBEDDED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".gif", ".avif"}
_MIMETYPE_FIRST_EXTS = {".odt", ".ods", ".odp", ".epub"}

_SVG_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_SVG_METADATA_RE = re.compile(r"<(?:[a-zA-Z0-9_-]+:)?metadata\b[^>]*>.*?</(?:[a-zA-Z0-9_-]+:)?metadata>", re.DOTALL | re.IGNORECASE)
_SVG_NAMEDVIEW_RE = re.compile(r"<sodipodi:namedview\b[^>]*?(?:/>|>.*?</sodipodi:namedview>)", re.DOTALL | re.IGNORECASE)
_SVG_EDITOR_ATTR_RE = re.compile(r"""\s+(?:inkscape|sodipodi|xmlns:inkscape|xmlns:sodipodi):?[a-zA-Z0-9_-]*=(?:"[^"]*"|'[^']*')""")
_SVG_INTERTAG_WS_RE = re.compile(r">\s+<")
_SVG_MULTI_WS_RE = re.compile(r"[ \t\r\n]+")


class ContainerCompressor:
    """Compresses Office/E-Book containers, SVG files, and ZIP archives locally."""

    def __init__(
        self,
        image_compressor: Optional[ImageCompressor] = None,
        temp_manager: Optional[TempFileManager] = None,
    ) -> None:
        self.temp_manager = temp_manager or GLOBAL_TEMP_MANAGER
        self.image_compressor = image_compressor or ImageCompressor(temp_manager=self.temp_manager)

    def compress_job(
        self,
        job: CompressionJob,
        settings: CompressionSettings,
        progress_cb: Optional[Callable[[int], None]] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
    ) -> CompressionJob:
        """Compress a DOCUMENT (.docx/.pptx/.xlsx/.odt/.ods/.odp/.epub/.svg) or ARCHIVE (.zip)."""
        source_path = job.source_path
        output_path = job.output_path
        if output_path is None:
            raise ValueError("CompressionJob.output_path must be set before compression.")

        suffix = source_path.suffix.lower()
        original_size = job.original_size or source_path.stat().st_size
        job.original_size = original_size
        job.file_type = FileType.ARCHIVE if suffix == ".zip" else FileType.DOCUMENT
        job.target_bytes = (
            settings.target_bytes
            if settings.mode == CompressionMode.TARGET_SIZE
            else None
        )

        if is_cancelled and is_cancelled():
            job.status = JobStatus.CANCELLED
            job.summary_message = "Cancelled before starting."
            return job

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

        if suffix == ".svg":
            return self._compress_svg_job(job, settings, progress_cb, is_cancelled)
        if suffix == ".zip":
            return self._compress_zip_job(job, settings, progress_cb, is_cancelled)
        return self._compress_office_container_job(job, settings, progress_cb, is_cancelled)

    def _compress_svg_job(
        self,
        job: CompressionJob,
        settings: CompressionSettings,
        progress_cb: Optional[Callable[[int], None]],
        is_cancelled: Optional[Callable[[], bool]],
    ) -> CompressionJob:
        temp_path: Optional[Path] = None
        try:
            raw_text = job.source_path.read_text(encoding="utf-8", errors="strict")
            cleaned = _SVG_COMMENT_RE.sub("", raw_text)
            cleaned = _SVG_METADATA_RE.sub("", cleaned)
            cleaned = _SVG_NAMEDVIEW_RE.sub("", cleaned)
            cleaned = _SVG_EDITOR_ATTR_RE.sub("", cleaned)
            cleaned = _SVG_INTERTAG_WS_RE.sub("><", cleaned)
            cleaned = _SVG_MULTI_WS_RE.sub(" ", cleaned).strip()

            # Verify valid SVG XML before committing
            root = ET.fromstring(cleaned)
            if not root.tag.lower().endswith("svg"):
                raise ValueError("Cleaned SVG root element is not <svg>.")

            out_bytes = cleaned.encode("utf-8")
            if is_cancelled and is_cancelled():
                job.status = JobStatus.CANCELLED
                job.summary_message = "Compression cancelled."
                return job

            if len(out_bytes) >= job.original_size:
                return self._keep_original_result(job, settings, "svg_already_compact", progress_cb)

            temp_path = self.temp_manager.create_temp_file(suffix=".svg")
            temp_path.write_bytes(out_bytes)
            atomic_commit_file(temp_path, job.output_path)  # type: ignore[arg-type]
            self.temp_manager.remove(temp_path)
            temp_path = None

            actual_size = job.output_path.stat().st_size  # type: ignore[union-attr]
            return self._finalize_success(
                job,
                settings,
                actual_size,
                strategy="svg_xml_minify",
                detail="lossless XML optimization",
                progress_cb=progress_cb,
            )
        except Exception as exc:
            job.output_path = None
            job.status = JobStatus.ERROR
            job.error_message = f"SVG compression failed: {exc}"
            job.summary_message = job.error_message
            return job
        finally:
            if temp_path is not None:
                self.temp_manager.remove(temp_path)

    def _compress_zip_job(
        self,
        job: CompressionJob,
        settings: CompressionSettings,
        progress_cb: Optional[Callable[[int], None]],
        is_cancelled: Optional[Callable[[], bool]],
    ) -> CompressionJob:
        temp_path: Optional[Path] = None
        try:
            temp_path = self.temp_manager.create_temp_file(suffix=".zip")
            with zipfile.ZipFile(str(job.source_path), "r") as zin:
                infos = zin.infolist()
                total = max(1, len(infos))
                with zipfile.ZipFile(
                    str(temp_path),
                    "w",
                    compression=zipfile.ZIP_DEFLATED,
                    compresslevel=9,
                ) as zout:
                    zout.comment = zin.comment
                    for idx, info in enumerate(infos):
                        if is_cancelled and is_cancelled():
                            job.output_path = None
                            job.status = JobStatus.CANCELLED
                            job.summary_message = "Compression cancelled."
                            return job
                        data = zin.read(info.filename)
                        new_info = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                        new_info.external_attr = info.external_attr
                        new_info.create_system = info.create_system
                        new_info.comment = info.comment
                        if info.is_dir():
                            new_info.compress_type = zipfile.ZIP_STORED
                            zout.writestr(new_info, b"")
                        else:
                            new_info.compress_type = zipfile.ZIP_DEFLATED
                            zout.writestr(new_info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
                        if progress_cb:
                            progress_cb(min(92, 15 + int(((idx + 1) / float(total)) * 75)))

            out_size = temp_path.stat().st_size
            if out_size >= job.original_size:
                return self._keep_original_result(job, settings, "zip_already_optimal", progress_cb)

            atomic_commit_file(temp_path, job.output_path)  # type: ignore[arg-type]
            self.temp_manager.remove(temp_path)
            temp_path = None

            actual_size = job.output_path.stat().st_size  # type: ignore[union-attr]
            return self._finalize_success(
                job,
                settings,
                actual_size,
                strategy="zip_deflate_9",
                detail="lossless Deflate-9 repack",
                progress_cb=progress_cb,
            )
        except Exception as exc:
            job.output_path = None
            job.status = JobStatus.ERROR
            job.error_message = f"ZIP compression failed: {exc}"
            job.summary_message = job.error_message
            return job
        finally:
            if temp_path is not None:
                self.temp_manager.remove(temp_path)

    def _compress_office_container_job(
        self,
        job: CompressionJob,
        settings: CompressionSettings,
        progress_cb: Optional[Callable[[int], None]],
        is_cancelled: Optional[Callable[[], bool]],
    ) -> CompressionJob:
        suffix = job.source_path.suffix.lower()
        temp_candidates: List[Path] = []
        try:
            with zipfile.ZipFile(str(job.source_path), "r") as zin:
                infos = zin.infolist()
                entries: List[Tuple[zipfile.ZipInfo, bytes]] = [
                    (info, b"" if info.is_dir() else zin.read(info.filename))
                    for info in infos
                ]
                archive_comment = zin.comment

            image_indices = [
                idx
                for idx, (info, data) in enumerate(entries)
                if not info.is_dir()
                and Path(info.filename).suffix.lower() in _EMBEDDED_IMAGE_EXTS
                and len(data) > 512
            ]

            def build_archive(
                image_payloads: Dict[int, bytes],
            ) -> Path:
                out_tmp = self.temp_manager.create_temp_file(suffix=suffix)
                temp_candidates.append(out_tmp)
                with zipfile.ZipFile(
                    str(out_tmp),
                    "w",
                    compression=zipfile.ZIP_DEFLATED,
                    compresslevel=9,
                ) as zout:
                    zout.comment = archive_comment
                    # ODF / EPUB require 'mimetype' first and uncompressed
                    ordered = list(enumerate(entries))
                    if suffix in _MIMETYPE_FIRST_EXTS:
                        ordered.sort(key=lambda pair: 0 if pair[1][0].filename == "mimetype" else 1)
                    for idx, (info, raw_data) in ordered:
                        payload = image_payloads.get(idx, raw_data)
                        new_info = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                        new_info.external_attr = info.external_attr
                        new_info.create_system = info.create_system
                        new_info.comment = info.comment
                        if info.is_dir():
                            new_info.compress_type = zipfile.ZIP_STORED
                            zout.writestr(new_info, b"")
                        elif suffix in _MIMETYPE_FIRST_EXTS and info.filename == "mimetype":
                            new_info.compress_type = zipfile.ZIP_STORED
                            zout.writestr(new_info, payload, compress_type=zipfile.ZIP_STORED)
                        else:
                            new_info.compress_type = zipfile.ZIP_DEFLATED
                            zout.writestr(
                                new_info,
                                payload,
                                compress_type=zipfile.ZIP_DEFLATED,
                                compresslevel=9,
                            )
                return out_tmp

            def compress_embedded_images(
                per_image_budget_factor: float,
                total_img_budget: Optional[int],
                pref_override: Optional[QualityPreference] = None,
                weights: Optional[Dict[int, int]] = None,
            ) -> Dict[int, bytes]:
                compressed_map: Dict[int, bytes] = {}
                if not image_indices:
                    return compressed_map
                if weights is not None:
                    total_weight = sum(max(1, weights.get(i, len(entries[i][1]))) for i in image_indices)
                else:
                    total_weight = sum(len(entries[i][1]) for i in image_indices)
                for step_i, idx in enumerate(image_indices):
                    if is_cancelled and is_cancelled():
                        raise InterruptedError("cancelled")
                    info, raw_data = entries[idx]
                    img_ext = Path(info.filename).suffix.lower()
                    src_tmp = self.temp_manager.create_temp_file(suffix=img_ext)
                    dst_tmp = self.temp_manager.create_temp_file(suffix=img_ext)
                    temp_candidates.extend([src_tmp, dst_tmp])
                    try:
                        src_tmp.write_bytes(raw_data)

                        if total_img_budget is not None and total_weight > 0:
                            w = max(1, weights.get(idx, len(raw_data))) if weights is not None else len(raw_data)
                            share = w / float(total_weight)
                            img_target = max(1000, int(round(total_img_budget * share * per_image_budget_factor)))
                            img_mode = CompressionMode.TARGET_SIZE
                        else:
                            img_target = max(1000, int(round(len(raw_data) * 0.5)))
                            img_mode = CompressionMode.SMALLEST

                        img_settings = CompressionSettings(
                            mode=img_mode,
                            target_bytes=img_target,
                            quality_preference=pref_override or settings.quality_preference,
                            preserve_metadata=False,
                        )
                        sub_job = CompressionJob(
                            source_path=src_tmp,
                            output_path=dst_tmp,
                            file_type=FileType.IMAGE,
                            original_size=len(raw_data),
                        )
                        res = self.image_compressor.compress_job(sub_job, img_settings, is_cancelled=is_cancelled)
                        if (
                            res.output_path is not None
                            and res.output_path.exists()
                            and res.compressed_size > 0
                            and res.compressed_size < len(raw_data)
                        ):
                            compressed_map[idx] = res.output_path.read_bytes()
                        else:
                            compressed_map[idx] = raw_data
                    finally:
                        self.temp_manager.remove(src_tmp)
                        self.temp_manager.remove(dst_tmp)
                        if src_tmp in temp_candidates:
                            temp_candidates.remove(src_tmp)
                        if dst_tmp in temp_candidates:
                            temp_candidates.remove(dst_tmp)

                    if progress_cb:
                        progress_cb(min(85, 15 + int(((step_i + 1) / float(len(image_indices))) * 65)))
                return compressed_map

            # Measure non-image baseline inside deflate-9 archive
            baseline_non_img = build_archive({idx: b"" for idx in image_indices}).stat().st_size

            best_tmp: Optional[Path] = None
            best_size: Optional[int] = None
            strategy = "container_deflate_9"

            if settings.mode == CompressionMode.TARGET_SIZE and image_indices:
                raw_img_budget = settings.target_bytes - baseline_non_img
                if raw_img_budget <= 0:
                    # Even empty-image container exceeds target; pack smallest valid images for reporting
                    img_map = compress_embedded_images(0.5, 1000, pref_override=QualityPreference.MAX_COMPACT)
                    cand = build_archive(img_map)
                    best_tmp, best_size = cand, cand.stat().st_size
                    strategy = "container_media_compact"
                else:
                    cur_budget = raw_img_budget
                    prev_map: Optional[Dict[int, bytes]] = None
                    for pass_idx in range(4):
                        pref = (
                            settings.quality_preference
                            if pass_idx == 0
                            else QualityPreference.MAX_COMPACT
                        )
                        weights = {i: len(b) for i, b in prev_map.items()} if prev_map is not None else None
                        factor = 1.0 if pass_idx == 0 else 0.94
                        img_map = compress_embedded_images(factor, cur_budget, pref_override=pref, weights=weights)
                        cand = build_archive(img_map)
                        cand_sz = cand.stat().st_size
                        if best_size is None or cand_sz < best_size:
                            best_tmp, best_size = cand, cand_sz
                            strategy = "container_media_target" if pass_idx == 0 else "container_media_compact"
                        if cand_sz <= settings.target_bytes:
                            break
                        prev_map = img_map
                        cur_img_total = sum(len(b) for b in img_map.values())
                        overshoot = cand_sz - settings.target_bytes
                        margin = max(256, int(settings.target_bytes * 0.02))
                        next_budget = max(512, cur_img_total - overshoot - margin)
                        if next_budget >= cur_budget:
                            next_budget = max(512, int(cur_budget * 0.72))
                        if next_budget >= cur_budget:
                            break
                        cur_budget = next_budget
            else:
                img_map = compress_embedded_images(1.0, None) if image_indices else {}
                cand = build_archive(img_map)
                best_tmp, best_size = cand, cand.stat().st_size
                strategy = "container_media_smallest" if image_indices else "container_deflate_9"

            if is_cancelled and is_cancelled():
                job.output_path = None
                job.status = JobStatus.CANCELLED
                job.summary_message = "Compression cancelled."
                return job

            if best_tmp is None or best_size is None or best_size >= job.original_size:
                return self._keep_original_result(job, settings, strategy, progress_cb)

            atomic_commit_file(best_tmp, job.output_path)  # type: ignore[arg-type]
            self.temp_manager.remove(best_tmp)
            if best_tmp in temp_candidates:
                temp_candidates.remove(best_tmp)

            actual_size = job.output_path.stat().st_size  # type: ignore[union-attr]
            detail = (
                f"optimized {len(image_indices)} embedded image(s) + Deflate-9"
                if image_indices
                else "Deflate-9 archive repack"
            )
            return self._finalize_success(
                job,
                settings,
                actual_size,
                strategy=strategy,
                detail=detail,
                progress_cb=progress_cb,
            )
        except InterruptedError:
            job.output_path = None
            job.status = JobStatus.CANCELLED
            job.summary_message = "Compression cancelled."
            return job
        except Exception as exc:
            job.output_path = None
            job.status = JobStatus.ERROR
            job.error_message = f"Document compression failed: {exc}"
            job.summary_message = job.error_message
            return job
        finally:
            for tmp in temp_candidates:
                self.temp_manager.remove(tmp)

    @staticmethod
    def _keep_original_result(
        job: CompressionJob,
        settings: CompressionSettings,
        strategy: str,
        progress_cb: Optional[Callable[[int], None]],
    ) -> CompressionJob:
        job.output_path = None
        job.compressed_size = job.original_size
        job.kept_smaller_original = True
        job.strategy_used = strategy
        if settings.mode == CompressionMode.TARGET_SIZE:
            job.target_met = job.original_size <= settings.target_bytes
            job.status = JobStatus.WARNING if not job.target_met else JobStatus.SKIPPED
            if job.target_met:
                job.summary_message = (
                    f"Kept original ({format_bytes(job.original_size)}): already within "
                    f"{format_bytes(settings.target_bytes)} target."
                )
            else:
                job.summary_message = (
                    f"Strict target of {format_bytes(settings.target_bytes)} was not reached: "
                    f"kept original ({format_bytes(job.original_size)}) because file could not "
                    "be reduced further losslessly."
                )
        else:
            job.target_met = True
            job.status = JobStatus.SKIPPED
            job.summary_message = (
                f"Kept original ({format_bytes(job.original_size)}): already optimally compressed."
            )
        job.progress = 100
        if progress_cb:
            progress_cb(100)
        return job

    @staticmethod
    def _finalize_success(
        job: CompressionJob,
        settings: CompressionSettings,
        actual_size: int,
        strategy: str,
        detail: str,
        progress_cb: Optional[Callable[[int], None]],
    ) -> CompressionJob:
        job.compressed_size = actual_size
        job.strategy_used = strategy
        job.progress = 100
        if settings.mode == CompressionMode.TARGET_SIZE:
            job.target_met = actual_size <= settings.target_bytes
            if job.target_met:
                job.status = JobStatus.SUCCESS
                job.summary_message = (
                    f"Compressed {format_bytes(job.original_size)} → {format_bytes(actual_size)} "
                    f"({detail}, within {format_bytes(settings.target_bytes)} target)."
                )
            else:
                job.status = JobStatus.WARNING
                job.summary_message = (
                    f"Strict target of {format_bytes(settings.target_bytes)} was not reached: "
                    f"reduced {format_bytes(job.original_size)} → {format_bytes(actual_size)} ({detail})."
                )
        else:
            job.target_met = True
            job.status = JobStatus.SUCCESS
            job.summary_message = (
                f"Compressed {format_bytes(job.original_size)} → {format_bytes(actual_size)} ({detail})."
            )
        if progress_cb:
            progress_cb(100)
        return job
