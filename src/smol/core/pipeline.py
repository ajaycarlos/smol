"""Compression pipeline executor.

Validates incoming files, routes them to ImageCompressor or PDFCompressor,
tracks timing and progress, and isolates per-file errors.
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import os
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Set

from smol.config.defaults import DEFAULT_CONFIG
from smol.core.container_compressor import ContainerCompressor
from smol.core.image_compressor import ImageCompressor
from smol.core.media_compressor import MediaCompressor
from smol.core.models import (
    CompressionJob,
    CompressionMode,
    CompressionSettings,
    FileType,
    JobStatus,
)
from smol.core.pdf_compressor import PDFCompressor
from smol.core.validators import validate_input_file
from smol.utils.file_ops import (
    GLOBAL_TEMP_MANAGER,
    TempFileManager,
    format_actual_size_suffix,
    format_size_suffix,
    generate_output_path,
)
from smol.utils.formatting import format_bytes


class CompressionPipeline:
    """Dispatches validated files to image or PDF compression engines."""

    def __init__(
        self,
        config: Optional[Dict[str, Any]] = None,
        gs_binary_path: Optional[Path] = None,
        ffmpeg_binary_path: Optional[Path] = None,
        temp_manager: Optional[TempFileManager] = None,
    ) -> None:
        self.config = config or DEFAULT_CONFIG
        self.temp_manager = temp_manager or GLOBAL_TEMP_MANAGER
        self._path_lock = threading.Lock()
        self._reserved_output_paths: Set[str] = set()
        self.image_compressor = ImageCompressor(temp_manager=self.temp_manager)
        self.pdf_compressor = PDFCompressor(
            gs_binary_path=gs_binary_path,
            temp_manager=self.temp_manager,
        )
        self.container_compressor = ContainerCompressor(
            image_compressor=self.image_compressor,
            temp_manager=self.temp_manager,
        )
        self.media_compressor = MediaCompressor(
            ffmpeg_binary_path=ffmpeg_binary_path,
            temp_manager=self.temp_manager,
        )

    def update_config(self, config: Dict[str, Any]) -> None:
        """Update pipeline configuration for future jobs."""
        self.config = config

    def process_single(
        self,
        job: CompressionJob,
        progress_cb: Optional[Callable[[int], None]] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
    ) -> CompressionJob:
        """Validate and compress a single CompressionJob."""
        started = time.monotonic()
        job.status = JobStatus.RUNNING
        job.progress = 2
        if progress_cb:
            progress_cb(2)

        reserved_key: Optional[str] = None
        try:
            if is_cancelled and is_cancelled():
                job.status = JobStatus.CANCELLED
                job.summary_message = "Compression cancelled."
                return job

            validation = validate_input_file(job.source_path)
            if not validation.is_valid:
                job.file_type = validation.file_type
                job.status = JobStatus.ERROR
                job.error_message = validation.error_message
                job.summary_message = validation.error_message or "Unsupported or invalid file."
                return job

            job.file_type = validation.file_type
            job.original_size = validation.file_size
            settings = CompressionSettings.from_config(self.config, validation.file_type)

            if job.target_override is not None:
                settings.mode = job.target_override.mode
                if job.target_override.target_bytes is not None:
                    settings.target_bytes = max(1000, int(job.target_override.target_bytes))

            if job.output_path is None:
                if job.target_override is not None and job.target_override.size_suffix:
                    size_suffix = job.target_override.size_suffix
                else:
                    size_suffix = format_size_suffix(settings.mode.value, settings.target_bytes)
                    if settings.output_suffix and settings.output_suffix != "_smol":
                        size_suffix = f"{settings.output_suffix}{size_suffix}"

                with self._path_lock:
                    candidate = generate_output_path(
                        job.source_path,
                        suffix=settings.output_suffix,
                        target_dir=settings.output_directory,
                        size_suffix=size_suffix,
                    )
                    # Avoid concurrent worker threads claiming the exact same output path
                    source_resolved = job.source_path.resolve()
                    cand_key = str(candidate.resolve())
                    counter = 1
                    while (
                        cand_key in self._reserved_output_paths
                        or candidate.exists()
                        or candidate.resolve() == source_resolved
                    ):
                        stem = job.source_path.stem
                        ext = job.source_path.suffix
                        clean_sfx = (size_suffix or settings.output_suffix or "_smol").strip()
                        if not clean_sfx.startswith("_") and not clean_sfx.startswith("-"):
                            clean_sfx = "_" + clean_sfx
                        candidate = candidate.parent / f"{stem}{clean_sfx}_{counter}{ext}"
                        cand_key = str(candidate.resolve())
                        counter += 1
                    self._reserved_output_paths.add(cand_key)
                    reserved_key = cand_key
                    job.output_path = candidate
                    job.metadata["auto_output_path"] = True
                    job.metadata["requested_size_suffix"] = size_suffix
                    job.metadata["output_suffix_prefix"] = settings.output_suffix
            elif job.output_path.resolve() == job.source_path.resolve():
                job.output_path = None
                job.status = JobStatus.ERROR
                job.error_message = "Refusing to overwrite the original source file."
                job.summary_message = job.error_message
                return job

            if validation.file_type == FileType.IMAGE:
                result = self.image_compressor.compress_job(
                    job=job,
                    settings=settings,
                    progress_cb=progress_cb,
                    is_cancelled=is_cancelled,
                )
                return self._enforce_post_conditions(result, settings)

            if validation.file_type == FileType.PDF:
                result = self.pdf_compressor.compress_job(
                    job=job,
                    settings=settings,
                    progress_cb=progress_cb,
                    is_cancelled=is_cancelled,
                )
                return self._enforce_post_conditions(result, settings)

            if validation.file_type in (FileType.DOCUMENT, FileType.ARCHIVE):
                result = self.container_compressor.compress_job(
                    job=job,
                    settings=settings,
                    progress_cb=progress_cb,
                    is_cancelled=is_cancelled,
                )
                return self._enforce_post_conditions(result, settings)

            if validation.file_type in (FileType.AUDIO, FileType.VIDEO):
                result = self.media_compressor.compress_job(
                    job=job,
                    settings=settings,
                    progress_cb=progress_cb,
                    is_cancelled=is_cancelled,
                )
                return self._enforce_post_conditions(result, settings)

            job.status = JobStatus.ERROR
            job.error_message = f"Unsupported file type for '{job.source_path.name}'."
            job.summary_message = job.error_message
            return job

        except Exception as exc:
            job.output_path = None
            job.status = JobStatus.ERROR
            job.error_message = f"Unexpected error compressing '{job.source_path.name}': {exc}"
            job.summary_message = job.error_message
            return job
        finally:
            if reserved_key is not None:
                with self._path_lock:
                    self._reserved_output_paths.discard(reserved_key)
            job.elapsed_ms = int((time.monotonic() - started) * 1000)

    def _retarget_oversized_output_path(
        self,
        job: CompressionJob,
        actual_size: int,
    ) -> Optional[Path]:
        """Rename an auto-named output so it never keeps a misleading target suffix (e.g. _50KB)."""
        if job.output_path is None or not job.output_path.exists():
            return job.output_path
        if not job.metadata.get("auto_output_path"):
            return job.output_path

        requested_suffix = str(job.metadata.get("requested_size_suffix") or "")
        actual_suffix = format_actual_size_suffix(actual_size)
        prefix = str(job.metadata.get("output_suffix_prefix") or "_smol")
        if prefix and prefix != "_smol":
            actual_suffix = f"{prefix}{actual_suffix}"
        if actual_suffix == requested_suffix:
            actual_suffix = f"{actual_suffix}_min"

        old_path = job.output_path
        source_resolved = job.source_path.resolve()
        with self._path_lock:
            candidate = generate_output_path(
                job.source_path,
                suffix=prefix,
                target_dir=old_path.parent,
                extension=old_path.suffix,
                size_suffix=actual_suffix,
            )
            cand_key = str(candidate.resolve())
            counter = 1
            while (
                cand_key in self._reserved_output_paths
                or candidate.exists()
                or candidate.resolve() == source_resolved
            ):
                candidate = old_path.parent / f"{job.source_path.stem}{actual_suffix}_{counter}{old_path.suffix}"
                cand_key = str(candidate.resolve())
                counter += 1
            self._reserved_output_paths.add(cand_key)
            try:
                os.replace(str(old_path), str(candidate))
                self._reserved_output_paths.discard(str(old_path.resolve()))
                return candidate
            except OSError:
                return old_path
            finally:
                self._reserved_output_paths.discard(cand_key)

    def _enforce_post_conditions(
        self,
        job: CompressionJob,
        settings: CompressionSettings,
    ) -> CompressionJob:
        """Verify universal disk-size, non-regression, and target ceiling invariants."""
        if job.status in (JobStatus.CANCELLED, JobStatus.ERROR):
            return job

        has_target = settings.mode == CompressionMode.TARGET_SIZE
        target_bytes = settings.target_bytes if has_target else None
        job.target_bytes = target_bytes

        if job.output_path is not None and job.output_path.exists():
            if job.output_path.resolve() == job.source_path.resolve():
                job.output_path = None
                job.status = JobStatus.ERROR
                job.error_message = "Refusing to overwrite the original source file."
                job.summary_message = job.error_message
                return job

            disk_size = job.output_path.stat().st_size
            if job.original_size > 0 and disk_size >= job.original_size:
                try:
                    job.output_path.unlink()
                except OSError:
                    pass
                job.output_path = None
                job.compressed_size = job.original_size
                job.kept_smaller_original = True
                if has_target and target_bytes is not None:
                    job.target_met = job.original_size <= target_bytes
                    job.status = JobStatus.SKIPPED if job.target_met else JobStatus.WARNING
                    if not job.target_met:
                        job.summary_message = (
                            f"Strict target of {format_bytes(target_bytes)} was not reached: "
                            f"kept original ({format_bytes(job.original_size)}) because output could not "
                            "be reduced further without hurting readability."
                        )
                else:
                    job.target_met = True
                    job.status = JobStatus.SKIPPED
                return job

            job.compressed_size = disk_size
            if has_target and target_bytes is not None:
                job.target_met = disk_size <= target_bytes
                if job.target_met:
                    if job.status == JobStatus.WARNING:
                        job.status = JobStatus.SUCCESS
                else:
                    job.status = JobStatus.WARNING
                    renamed = self._retarget_oversized_output_path(job, disk_size)
                    if renamed is not None and renamed != job.output_path:
                        job.output_path = renamed
                        job.summary_message = (
                            f"Strict target of {format_bytes(target_bytes)} was not reached: "
                            f"reduced {format_bytes(job.original_size)} → {format_bytes(disk_size)} "
                            f"(saved as '{renamed.name}' instead of misleading target suffix)."
                        )
                    elif "was not reached" not in (job.summary_message or "").lower():
                        job.summary_message = (
                            f"Strict target of {format_bytes(target_bytes)} was not reached: "
                            f"reduced {format_bytes(job.original_size)} → {format_bytes(disk_size)}, "
                            "the smallest achievable without hurting readability."
                        )
            else:
                job.target_met = True
        elif has_target and target_bytes is not None:
            effective_size = job.compressed_size or job.original_size
            job.target_met = effective_size <= target_bytes
            if not job.target_met:
                if job.status in (JobStatus.SUCCESS, JobStatus.SKIPPED):
                    job.status = JobStatus.WARNING
                if "was not reached" not in (job.summary_message or "").lower():
                    job.summary_message = (
                        f"Strict target of {format_bytes(target_bytes)} was not reached: "
                        f"output ({format_bytes(effective_size)}) remains above target."
                    )

        return job

    def process_jobs(
        self,
        jobs: List[CompressionJob],
        max_workers: int = 1,
        on_job_progress: Optional[Callable[[int, int], None]] = None,
        on_job_finished: Optional[Callable[[int, CompressionJob], None]] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
    ) -> List[CompressionJob]:
        """Execute compression on a batch of jobs sequentially or concurrently."""
        if not jobs:
            return jobs

        workers = max(1, min(int(max_workers), len(jobs)))
        if workers == 1:
            for idx, job in enumerate(jobs):
                if is_cancelled and is_cancelled():
                    job.status = JobStatus.CANCELLED
                    job.summary_message = "Compression cancelled."
                    if on_job_finished:
                        on_job_finished(idx, job)
                    continue
                self.process_single(
                    job,
                    progress_cb=(
                        (lambda pct, i=idx: on_job_progress(i, pct))
                        if on_job_progress
                        else None
                    ),
                    is_cancelled=is_cancelled,
                )
                if on_job_finished:
                    on_job_finished(idx, job)
            return jobs

        with ThreadPoolExecutor(max_workers=workers) as pool:
            future_map = {}
            for idx, job in enumerate(jobs):
                fut = pool.submit(
                    self.process_single,
                    job,
                    (
                        (lambda pct, i=idx: on_job_progress(i, pct))
                        if on_job_progress
                        else None
                    ),
                    is_cancelled,
                )
                future_map[fut] = idx

            for fut in as_completed(future_map):
                idx = future_map[fut]
                try:
                    done_job = fut.result()
                except Exception as exc:
                    done_job = jobs[idx]
                    done_job.status = JobStatus.ERROR
                    done_job.error_message = str(exc)
                    done_job.summary_message = str(exc)
                if on_job_finished:
                    on_job_finished(idx, done_job)

        return jobs
