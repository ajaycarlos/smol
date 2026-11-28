"""PDF compression engine wrapping Ghostscript.

Downsamples embedded images and optimizes font/content streams via Ghostscript
pdfwrite presets, stopping as soon as the target size is met without needlessly
degrading readability.
"""

from pathlib import Path
import subprocess
import sys
from typing import Callable, Dict, List, Optional, Tuple

from smol.core.models import (
    CompressionJob,
    CompressionMode,
    CompressionSettings,
    FileType,
    JobStatus,
    QualityPreference,
)
from smol.utils.binary_resolver import resolve_ghostscript_binary
from smol.utils.file_ops import GLOBAL_TEMP_MANAGER, TempFileManager, atomic_commit_file
from smol.utils.formatting import format_bytes


class PDFCompressor:
    """Performs local PDF compression via Ghostscript."""

    _PRESET_ARGS: Dict[str, List[str]] = {
        "printer": [
            "-dPDFSETTINGS=/printer",
            "-dDownsampleColorImages=true",
            "-dDownsampleGrayImages=true",
            "-dDownsampleMonoImages=true",
            "-dColorImageResolution=300",
            "-dGrayImageResolution=300",
            "-dMonoImageResolution=600",
        ],
        "ebook": [
            "-dPDFSETTINGS=/ebook",
            "-dPassThroughJPEGImages=false",
            "-dDownsampleColorImages=true",
            "-dDownsampleGrayImages=true",
            "-dDownsampleMonoImages=true",
            "-dColorImageDownsampleThreshold=1.0",
            "-dGrayImageDownsampleThreshold=1.0",
            "-dColorImageResolution=150",
            "-dGrayImageResolution=150",
            "-dMonoImageResolution=300",
        ],
        "medium": [
            "-dPDFSETTINGS=/ebook",
            "-dPassThroughJPEGImages=false",
            "-dDownsampleColorImages=true",
            "-dDownsampleGrayImages=true",
            "-dDownsampleMonoImages=true",
            "-dColorImageDownsampleType=/Bicubic",
            "-dGrayImageDownsampleType=/Bicubic",
            "-dColorImageDownsampleThreshold=1.0",
            "-dGrayImageDownsampleThreshold=1.0",
            "-dColorImageResolution=110",
            "-dGrayImageResolution=110",
            "-dMonoImageResolution=200",
            "-dJPEGQ=70",
        ],
        "screen": [
            "-dPDFSETTINGS=/screen",
            "-dPassThroughJPEGImages=false",
            "-dDownsampleColorImages=true",
            "-dDownsampleGrayImages=true",
            "-dDownsampleMonoImages=true",
            "-dColorImageDownsampleType=/Bicubic",
            "-dGrayImageDownsampleType=/Bicubic",
            "-dColorImageDownsampleThreshold=1.0",
            "-dGrayImageDownsampleThreshold=1.0",
            "-dColorImageResolution=72",
            "-dGrayImageResolution=72",
            "-dMonoImageResolution=150",
            "-dJPEGQ=60",
        ],
        "compact": [
            "-dPDFSETTINGS=/screen",
            "-dPassThroughJPEGImages=false",
            "-dDownsampleColorImages=true",
            "-dDownsampleGrayImages=true",
            "-dDownsampleMonoImages=true",
            "-dColorImageDownsampleType=/Bicubic",
            "-dGrayImageDownsampleType=/Bicubic",
            "-dColorImageDownsampleThreshold=1.0",
            "-dGrayImageDownsampleThreshold=1.0",
            "-dColorImageResolution=60",
            "-dGrayImageResolution=60",
            "-dMonoImageResolution=120",
            "-dJPEGQ=45",
        ],
        "tight": [
            "-dPDFSETTINGS=/screen",
            "-dPassThroughJPEGImages=false",
            "-dDownsampleColorImages=true",
            "-dDownsampleGrayImages=true",
            "-dDownsampleMonoImages=true",
            "-dColorImageDownsampleType=/Bicubic",
            "-dGrayImageDownsampleType=/Bicubic",
            "-dColorImageDownsampleThreshold=1.0",
            "-dGrayImageDownsampleThreshold=1.0",
            "-dColorImageResolution=50",
            "-dGrayImageResolution=50",
            "-dMonoImageResolution=100",
            "-dJPEGQ=32",
        ],
        "ultra_compact": [
            "-dPDFSETTINGS=/screen",
            "-dPassThroughJPEGImages=false",
            "-dDownsampleColorImages=true",
            "-dDownsampleGrayImages=true",
            "-dDownsampleMonoImages=true",
            "-dColorImageDownsampleType=/Bicubic",
            "-dGrayImageDownsampleType=/Bicubic",
            "-dColorImageDownsampleThreshold=1.0",
            "-dGrayImageDownsampleThreshold=1.0",
            "-dColorImageResolution=40",
            "-dGrayImageResolution=40",
            "-dMonoImageResolution=96",
            "-dJPEGQ=24",
        ],
        "micro": [
            "-dPDFSETTINGS=/screen",
            "-dPassThroughJPEGImages=false",
            "-dDownsampleColorImages=true",
            "-dDownsampleGrayImages=true",
            "-dDownsampleMonoImages=true",
            "-dColorImageDownsampleType=/Bicubic",
            "-dGrayImageDownsampleType=/Bicubic",
            "-dColorImageDownsampleThreshold=1.0",
            "-dGrayImageDownsampleThreshold=1.0",
            "-dColorImageResolution=32",
            "-dGrayImageResolution=32",
            "-dMonoImageResolution=72",
            "-dJPEGQ=20",
        ],
    }

    _PROFILES_BY_PREF: Dict[QualityPreference, List[str]] = {
        QualityPreference.HIGH_READABILITY: ["printer", "ebook", "medium"],
        QualityPreference.BALANCED: ["printer", "ebook", "medium", "screen", "compact"],
        QualityPreference.MAX_COMPACT: [
            "printer",
            "ebook",
            "medium",
            "screen",
            "compact",
            "tight",
            "ultra_compact",
        ],
    }

    _FALLBACK_PROFILES_BY_PREF: Dict[QualityPreference, List[str]] = {
        QualityPreference.HIGH_READABILITY: ["screen", "compact"],
        QualityPreference.BALANCED: ["tight", "ultra_compact"],
        QualityPreference.MAX_COMPACT: ["micro"],
    }

    _SMALLEST_PRESETS: Dict[QualityPreference, List[str]] = {
        QualityPreference.HIGH_READABILITY: ["ebook", "medium"],
        QualityPreference.BALANCED: ["ebook", "screen", "compact", "tight"],
        QualityPreference.MAX_COMPACT: ["screen", "compact", "tight", "ultra_compact"],
    }

    @staticmethod
    def _search_ceiling(target_bytes: int) -> int:
        if target_bytes <= 1000:
            return target_bytes
        margin = min(4000, max(64, int(target_bytes * 0.015)))
        return max(1000, target_bytes - margin)

    def __init__(
        self,
        gs_binary_path: Optional[Path] = None,
        temp_manager: Optional[TempFileManager] = None,
    ) -> None:
        self._explicit_gs_path = gs_binary_path
        self.temp_manager = temp_manager or GLOBAL_TEMP_MANAGER

    @property
    def gs_binary_path(self) -> Optional[Path]:
        if self._explicit_gs_path is not None:
            return self._explicit_gs_path
        return resolve_ghostscript_binary()

    def compress_job(
        self,
        job: CompressionJob,
        settings: CompressionSettings,
        progress_cb: Optional[Callable[[int], None]] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
    ) -> CompressionJob:
        """Compress a PDF job using Ghostscript multi-step presets."""
        source_path = job.source_path
        output_path = job.output_path
        if output_path is None:
            raise ValueError("CompressionJob.output_path must be set before compression.")

        original_size = job.original_size or source_path.stat().st_size
        job.original_size = original_size
        job.file_type = FileType.PDF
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

        gs_bin = self.gs_binary_path
        if not gs_bin or not gs_bin.exists():
            job.output_path = None
            job.status = JobStatus.ERROR
            job.error_message = (
                "Ghostscript was not found. Install Ghostscript or place the bundled "
                "binary in the application's binaries/ folder to compress PDFs."
            )
            job.summary_message = job.error_message
            return job

        presets = (
            list(self._PROFILES_BY_PREF[settings.quality_preference])
            if settings.mode == CompressionMode.TARGET_SIZE
            else list(self._SMALLEST_PRESETS[settings.quality_preference])
        )
        fallback_presets = (
            list(self._FALLBACK_PROFILES_BY_PREF[settings.quality_preference])
            if settings.mode == CompressionMode.TARGET_SIZE
            else []
        )
        search_ceiling = self._search_ceiling(settings.target_bytes)

        temp_candidates: List[Path] = []
        best_temp: Optional[Path] = None
        best_size: Optional[int] = None
        best_preset = ""
        best_under_temp: Optional[Path] = None
        best_under_size: Optional[int] = None
        best_under_preset = ""
        last_error: Optional[str] = None

        try:
            all_steps = presets + fallback_presets
            total_steps = max(1, len(all_steps))

            def run_preset_list(preset_list: List[str], offset: int) -> bool:
                nonlocal best_temp, best_size, best_preset
                nonlocal best_under_temp, best_under_size, best_under_preset
                nonlocal last_error

                for idx, preset_name in enumerate(preset_list):
                    if is_cancelled and is_cancelled():
                        job.output_path = None
                        job.status = JobStatus.CANCELLED
                        job.summary_message = "Compression cancelled."
                        return True

                    if progress_cb:
                        progress_cb(15 + int(((offset + idx) / float(total_steps)) * 75))

                    temp_path = self.temp_manager.create_temp_file(suffix=".pdf")
                    temp_candidates.append(temp_path)

                    ok, err = self._run_ghostscript(
                        gs_bin=gs_bin,
                        input_path=source_path,
                        output_path=temp_path,
                        preset_name=preset_name,
                        is_cancelled=is_cancelled,
                    )

                    if is_cancelled and is_cancelled():
                        job.output_path = None
                        job.status = JobStatus.CANCELLED
                        job.summary_message = "Compression cancelled."
                        return True

                    if not ok:
                        last_error = err
                        continue

                    if not temp_path.exists():
                        continue
                    cand_size = temp_path.stat().st_size
                    if cand_size <= 0:
                        continue

                    if best_size is None or cand_size < best_size:
                        best_temp = temp_path
                        best_size = cand_size
                        best_preset = preset_name

                    if settings.mode == CompressionMode.TARGET_SIZE:
                        if cand_size <= search_ceiling:
                            best_under_temp = temp_path
                            best_under_size = cand_size
                            best_under_preset = preset_name
                            return True
                        if cand_size <= settings.target_bytes and (
                            best_under_size is None or cand_size < best_under_size
                        ):
                            best_under_temp = temp_path
                            best_under_size = cand_size
                            best_under_preset = preset_name
                return False

            stopped = run_preset_list(presets, 0)
            if job.status == JobStatus.CANCELLED:
                return job

            if (
                settings.mode == CompressionMode.TARGET_SIZE
                and not stopped
                and best_under_temp is None
                and fallback_presets
            ):
                stopped = run_preset_list(fallback_presets, len(presets))
                if job.status == JobStatus.CANCELLED:
                    return job

            # Final safe-step fallback for BALANCED when output still exceeds target_bytes:
            # only commit the deeper step if it strictly meets target_bytes.
            if (
                settings.mode == CompressionMode.TARGET_SIZE
                and not stopped
                and best_under_temp is None
                and settings.quality_preference == QualityPreference.BALANCED
                and best_size is not None
                and best_size > settings.target_bytes
            ):
                prev_best = (best_temp, best_size, best_preset)
                run_preset_list(["micro"], len(presets) + len(fallback_presets))
                if job.status == JobStatus.CANCELLED:
                    return job
                if best_under_temp is None:
                    best_temp, best_size, best_preset = prev_best

            if best_under_temp is not None and best_under_size is not None:
                best_temp = best_under_temp
                best_size = best_under_size
                best_preset = best_under_preset

            if best_temp is not None and best_temp.exists():
                best_size = best_temp.stat().st_size

            if best_temp is None or best_size is None:
                job.output_path = None
                job.status = JobStatus.ERROR
                job.error_message = last_error or "Ghostscript did not produce a valid PDF output."
                job.summary_message = job.error_message
                return job

            # Size regression guard
            if best_size >= original_size:
                job.output_path = None
                job.compressed_size = original_size
                job.kept_smaller_original = True
                job.strategy_used = f"kept_original_after_{best_preset}"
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
                            f"kept original ({format_bytes(original_size)}) because Ghostscript could not "
                            "reduce size further without hurting readability."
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
                job.strategy_used = f"kept_original_after_{best_preset}"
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
                            f"kept original ({format_bytes(original_size)}) because Ghostscript could not "
                            "reduce size further without hurting readability."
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
            job.strategy_used = f"gs_{best_preset}"
            job.progress = 100

            if settings.mode == CompressionMode.TARGET_SIZE:
                job.target_met = actual_size <= settings.target_bytes
                if job.target_met:
                    job.status = JobStatus.SUCCESS
                    job.summary_message = (
                        f"Compressed {format_bytes(original_size)} → {format_bytes(actual_size)} "
                        f"via '{best_preset}' preset (within {format_bytes(settings.target_bytes)} target)."
                    )
                else:
                    job.status = JobStatus.WARNING
                    job.summary_message = (
                        f"Strict target of {format_bytes(settings.target_bytes)} was not reached: "
                        f"reduced {format_bytes(original_size)} → {format_bytes(actual_size)} "
                        f"via '{best_preset}', the smallest achievable without hurting readability."
                    )
            else:
                job.target_met = True
                job.status = JobStatus.SUCCESS
                job.summary_message = (
                    f"Compressed {format_bytes(original_size)} → {format_bytes(actual_size)} "
                    f"via '{best_preset}' preset."
                )

            if progress_cb:
                progress_cb(100)
            return job

        except Exception as exc:
            job.output_path = None
            job.status = JobStatus.ERROR
            job.error_message = f"PDF compression failed: {exc}"
            job.summary_message = job.error_message
            return job
        finally:
            for candidate in temp_candidates:
                self.temp_manager.remove(candidate)

    def compress(self, input_path: Path, output_path: Path, dpi: int = 150) -> bool:
        """Convenience method matching simple compress(input, output, dpi) signature."""
        pref = (
            QualityPreference.HIGH_READABILITY
            if dpi >= 250
            else QualityPreference.MAX_COMPACT
            if dpi <= 90
            else QualityPreference.BALANCED
        )
        settings = CompressionSettings(
            mode=CompressionMode.SMALLEST,
            quality_preference=pref,
        )
        job = CompressionJob(
            source_path=input_path,
            output_path=output_path,
            file_type=FileType.PDF,
            original_size=input_path.stat().st_size,
        )
        result = self.compress_job(job, settings)
        return result.status in (JobStatus.SUCCESS, JobStatus.SKIPPED, JobStatus.WARNING)

    def _run_ghostscript(
        self,
        gs_bin: Path,
        input_path: Path,
        output_path: Path,
        preset_name: str,
        is_cancelled: Optional[Callable[[], bool]] = None,
    ) -> Tuple[bool, Optional[str]]:
        cmd = [
            str(gs_bin),
            "-sDEVICE=pdfwrite",
            "-dCompatibilityLevel=1.4",
            "-dNOPAUSE",
            "-dQUIET",
            "-dBATCH",
            "-dDetectDuplicateImages=true",
            "-dCompressFonts=true",
            "-dSubsetFonts=true",
        ]
        cmd.extend(self._PRESET_ARGS[preset_name])
        cmd.extend([f"-sOutputFile={output_path}", str(input_path)])

        popen_kwargs: Dict[str, object] = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
        }
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

        try:
            proc = subprocess.Popen(cmd, **popen_kwargs)  # type: ignore[arg-type]
        except OSError as exc:
            return False, f"Failed to launch Ghostscript '{gs_bin}': {exc}"
        while True:
            if is_cancelled and is_cancelled():
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                return False, "Cancelled"
            try:
                _, stderr = proc.communicate(timeout=0.15)
                break
            except subprocess.TimeoutExpired:
                continue

        if proc.returncode != 0:
            detail = (stderr or "").strip()
            return False, f"Ghostscript exited with code {proc.returncode}: {detail}" if detail else f"Ghostscript exited with code {proc.returncode}"

        try:
            with output_path.open("rb") as handle:
                if b"%PDF-" not in handle.read(64):
                    return False, "Ghostscript produced an invalid PDF header."
        except OSError as exc:
            return False, f"Could not verify Ghostscript output: {exc}"

        return True, None
