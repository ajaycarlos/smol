"""Local audio and video compression engine wrapping FFmpeg.

Supports practical audio (.mp3, .m4a, .ogg, .opus) and video (.mp4, .mov,
.mkv, .webm) formats locally with duration-aware bitrate targeting, CRF quality
profiles, cancellation support, and strict non-regression guards.
"""

import json
from pathlib import Path
import re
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
from smol.utils.binary_resolver import (
    get_clean_subprocess_env,
    get_ffmpeg_info,
    resolve_ffmpeg_binary,
    resolve_ffprobe_binary,
)
from smol.utils.file_ops import GLOBAL_TEMP_MANAGER, TempFileManager, atomic_commit_file
from smol.utils.formatting import format_bytes

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")


class MediaCompressor:
    """Compresses local audio and video files via FFmpeg."""

    _VIDEO_CRF_H264: Dict[QualityPreference, int] = {
        QualityPreference.HIGH_READABILITY: 24,
        QualityPreference.BALANCED: 28,
        QualityPreference.MAX_COMPACT: 32,
    }
    _VIDEO_CRF_VP9: Dict[QualityPreference, int] = {
        QualityPreference.HIGH_READABILITY: 30,
        QualityPreference.BALANCED: 34,
        QualityPreference.MAX_COMPACT: 38,
    }
    _VIDEO_MAX_HEIGHT: Dict[QualityPreference, Optional[int]] = {
        QualityPreference.HIGH_READABILITY: None,
        QualityPreference.BALANCED: 720,
        QualityPreference.MAX_COMPACT: 540,
    }
    _AUDIO_BITRATE_KBPS: Dict[QualityPreference, int] = {
        QualityPreference.HIGH_READABILITY: 128,
        QualityPreference.BALANCED: 96,
        QualityPreference.MAX_COMPACT: 64,
    }

    def __init__(
        self,
        ffmpeg_binary_path: Optional[Path] = None,
        temp_manager: Optional[TempFileManager] = None,
    ) -> None:
        self._explicit_ffmpeg_path = ffmpeg_binary_path
        self.temp_manager = temp_manager or GLOBAL_TEMP_MANAGER

    @property
    def ffmpeg_binary_path(self) -> Optional[Path]:
        if self._explicit_ffmpeg_path is not None:
            return self._explicit_ffmpeg_path
        return resolve_ffmpeg_binary()

    def compress_job(
        self,
        job: CompressionJob,
        settings: CompressionSettings,
        progress_cb: Optional[Callable[[int], None]] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
    ) -> CompressionJob:
        """Compress an AUDIO or VIDEO CompressionJob via FFmpeg."""
        source_path = job.source_path
        output_path = job.output_path
        if output_path is None:
            raise ValueError("CompressionJob.output_path must be set before compression.")

        suffix = source_path.suffix.lower()
        is_video = suffix in (".mp4", ".mov", ".mkv", ".webm")
        job.file_type = FileType.VIDEO if is_video else FileType.AUDIO
        original_size = job.original_size or source_path.stat().st_size
        job.original_size = original_size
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

        ffmpeg_bin = self.ffmpeg_binary_path
        if not ffmpeg_bin or not ffmpeg_bin.exists():
            job.output_path = None
            job.status = JobStatus.ERROR
            job.error_message = (
                "FFmpeg was not found. Install FFmpeg or place the bundled binary "
                "in the application's binaries/ folder to compress audio/video files."
            )
            job.summary_message = job.error_message
            return job

        if self._explicit_ffmpeg_path is None:
            working_ff, _ = get_ffmpeg_info(ffmpeg_bin)
            if working_ff is None:
                working_ff, _ = get_ffmpeg_info()
            if working_ff is not None:
                ffmpeg_bin = working_ff

        if progress_cb:
            progress_cb(10)

        duration_sec, has_audio, height = self._probe_media(ffmpeg_bin, source_path)
        temp_candidates: List[Path] = []

        try:
            if is_video:
                best_temp, best_size, best_strat, last_err = self._compress_video(
                    ffmpeg_bin=ffmpeg_bin,
                    source_path=source_path,
                    suffix=suffix,
                    settings=settings,
                    duration_sec=duration_sec,
                    has_audio=has_audio,
                    height=height,
                    temp_candidates=temp_candidates,
                    progress_cb=progress_cb,
                    is_cancelled=is_cancelled,
                )
            else:
                best_temp, best_size, best_strat, last_err = self._compress_audio(
                    ffmpeg_bin=ffmpeg_bin,
                    source_path=source_path,
                    suffix=suffix,
                    settings=settings,
                    duration_sec=duration_sec,
                    temp_candidates=temp_candidates,
                    progress_cb=progress_cb,
                    is_cancelled=is_cancelled,
                )

            if is_cancelled and is_cancelled():
                job.output_path = None
                job.status = JobStatus.CANCELLED
                job.summary_message = "Compression cancelled."
                return job

            if best_temp is None or best_size is None:
                job.output_path = None
                job.status = JobStatus.ERROR
                job.error_message = last_err or "FFmpeg did not produce a valid output."
                job.summary_message = job.error_message
                return job

            if best_size >= original_size:
                return self._keep_original_result(job, settings, original_size, best_strat, progress_cb)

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
                return self._keep_original_result(job, settings, original_size, best_strat, progress_cb)

            job.output_path = output_path
            job.compressed_size = actual_size
            job.strategy_used = best_strat
            job.progress = 100

            if settings.mode == CompressionMode.TARGET_SIZE:
                job.target_met = actual_size <= settings.target_bytes
                if job.target_met:
                    job.status = JobStatus.SUCCESS
                    job.summary_message = (
                        f"Compressed {format_bytes(original_size)} → {format_bytes(actual_size)} "
                        f"via '{best_strat}' (within {format_bytes(settings.target_bytes)} target)."
                    )
                else:
                    job.status = JobStatus.WARNING
                    job.summary_message = (
                        f"Strict target of {format_bytes(settings.target_bytes)} was not reached: "
                        f"reduced {format_bytes(original_size)} → {format_bytes(actual_size)} "
                        f"via '{best_strat}'."
                    )
            else:
                job.target_met = True
                job.status = JobStatus.SUCCESS
                job.summary_message = (
                    f"Compressed {format_bytes(original_size)} → {format_bytes(actual_size)} "
                    f"via '{best_strat}'."
                )

            if progress_cb:
                progress_cb(100)
            return job
        except Exception as exc:
            job.output_path = None
            job.status = JobStatus.ERROR
            job.error_message = f"Media compression failed: {exc}"
            job.summary_message = job.error_message
            return job
        finally:
            for tmp in temp_candidates:
                self.temp_manager.remove(tmp)

    def _compress_video(
        self,
        ffmpeg_bin: Path,
        source_path: Path,
        suffix: str,
        settings: CompressionSettings,
        duration_sec: float,
        has_audio: bool,
        height: Optional[int],
        temp_candidates: List[Path],
        progress_cb: Optional[Callable[[int], None]],
        is_cancelled: Optional[Callable[[], bool]],
    ) -> Tuple[Optional[Path], Optional[int], str, Optional[str]]:
        is_webm = suffix == ".webm"
        v_codec = "libvpx-vp9" if is_webm else "libx264"
        a_codec = "libopus" if is_webm else "aac"

        best_temp: Optional[Path] = None
        best_size: Optional[int] = None
        best_strat = ""
        last_err: Optional[str] = None

        def build_video_args(
            crf: Optional[int],
            v_kbps: Optional[int],
            a_kbps: int,
            max_h: Optional[int],
        ) -> List[str]:
            args = ["-map_metadata", "0"]
            vf_filters: List[str] = []
            if max_h is not None and (height is None or height > max_h):
                vf_filters.append(f"scale=-2:'min(ih,{max_h})'")
            else:
                # Ensure even dimensions for YUV420p
                vf_filters.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
            args.extend(["-vf", ",".join(vf_filters)])

            if is_webm:
                args.extend(["-c:v", v_codec, "-deadline", "realtime", "-cpu-used", "4"])
                if v_kbps is not None:
                    args.extend(["-b:v", f"{v_kbps}k", "-maxrate", f"{int(v_kbps * 1.15)}k", "-bufsize", f"{v_kbps * 2}k"])
                else:
                    args.extend(["-crf", str(crf or 34), "-b:v", "0"])
            else:
                args.extend(["-c:v", v_codec, "-preset", "veryfast", "-pix_fmt", "yuv420p"])
                if v_kbps is not None:
                    args.extend(["-b:v", f"{v_kbps}k", "-maxrate", f"{int(v_kbps * 1.15)}k", "-bufsize", f"{v_kbps * 2}k"])
                else:
                    args.extend(["-crf", str(crf or 28)])
                if suffix in (".mp4", ".mov"):
                    args.extend(["-movflags", "+faststart"])

            if has_audio:
                args.extend(["-c:a", a_codec, "-b:a", f"{a_kbps}k"])
            else:
                args.append("-an")
            return args

        attempts: List[Tuple[str, List[str]]] = []
        if settings.mode == CompressionMode.TARGET_SIZE:
            dur = max(0.5, duration_sec)
            total_kbps = max(48, int((settings.target_bytes * 8 * 0.86) / dur / 1000.0))
            a_kbps = min(96, max(32, total_kbps // 5)) if has_audio else 0
            v_kbps = max(40, total_kbps - a_kbps)
            max_h = self._VIDEO_MAX_HEIGHT[settings.quality_preference]
            attempts.append((
                f"ffmpeg_{v_codec}_{v_kbps}k",
                build_video_args(None, v_kbps, max(32, a_kbps), max_h),
            ))
            tight_v = max(28, int(v_kbps * 0.68))
            tight_a = max(24, int(a_kbps * 0.75)) if has_audio else 0
            tight_h = min(max_h or 480, 480)
            attempts.append((
                f"ffmpeg_{v_codec}_{tight_v}k_compact",
                build_video_args(None, tight_v, max(24, tight_a), tight_h),
            ))
        else:
            crf = (
                self._VIDEO_CRF_VP9[settings.quality_preference]
                if is_webm
                else self._VIDEO_CRF_H264[settings.quality_preference]
            )
            max_h = self._VIDEO_MAX_HEIGHT[settings.quality_preference]
            a_kbps = 80 if is_webm else 96
            attempts.append((
                f"ffmpeg_{v_codec}_crf{crf}",
                build_video_args(crf, None, a_kbps, max_h),
            ))

        for idx, (strat, args) in enumerate(attempts):
            if is_cancelled and is_cancelled():
                return None, None, "", "Cancelled"
            if progress_cb:
                progress_cb(20 + int((idx / float(max(1, len(attempts)))) * 65))

            tmp = self.temp_manager.create_temp_file(suffix=suffix)
            temp_candidates.append(tmp)
            ok, err = self._run_ffmpeg(ffmpeg_bin, source_path, tmp, args, is_cancelled)
            if not ok:
                last_err = err
                continue
            if not tmp.exists():
                continue
            sz = tmp.stat().st_size
            if sz <= 0:
                continue
            if best_size is None or sz < best_size:
                best_temp, best_size, best_strat = tmp, sz, strat
            if settings.mode == CompressionMode.TARGET_SIZE and sz <= settings.target_bytes:
                break

        return best_temp, best_size, best_strat, last_err

    def _compress_audio(
        self,
        ffmpeg_bin: Path,
        source_path: Path,
        suffix: str,
        settings: CompressionSettings,
        duration_sec: float,
        temp_candidates: List[Path],
        progress_cb: Optional[Callable[[int], None]],
        is_cancelled: Optional[Callable[[], bool]],
    ) -> Tuple[Optional[Path], Optional[int], str, Optional[str]]:
        codec_map = {
            ".mp3": "libmp3lame",
            ".m4a": "aac",
            ".ogg": "libvorbis",
            ".opus": "libopus",
        }
        a_codec = codec_map.get(suffix, "libmp3lame")

        best_temp: Optional[Path] = None
        best_size: Optional[int] = None
        best_strat = ""
        last_err: Optional[str] = None

        attempts: List[Tuple[str, List[str]]] = []
        if settings.mode == CompressionMode.TARGET_SIZE:
            dur = max(0.5, duration_sec)
            kbps = max(24, min(192, int((settings.target_bytes * 8 * 0.88) / dur / 1000.0)))
            args1 = ["-vn", "-map_metadata", "0", "-c:a", a_codec, "-b:a", f"{kbps}k"]
            if kbps <= 48:
                args1.extend(["-ac", "1"])
            attempts.append((f"ffmpeg_{a_codec}_{kbps}k", args1))

            tight_kbps = max(16, int(kbps * 0.72))
            args2 = ["-vn", "-map_metadata", "0", "-c:a", a_codec, "-b:a", f"{tight_kbps}k", "-ac", "1"]
            attempts.append((f"ffmpeg_{a_codec}_{tight_kbps}k_mono", args2))
        else:
            kbps = self._AUDIO_BITRATE_KBPS[settings.quality_preference]
            if suffix == ".opus":
                kbps = max(48, kbps - 32)
            args = ["-vn", "-map_metadata", "0", "-c:a", a_codec, "-b:a", f"{kbps}k"]
            attempts.append((f"ffmpeg_{a_codec}_{kbps}k", args))

        for idx, (strat, args) in enumerate(attempts):
            if is_cancelled and is_cancelled():
                return None, None, "", "Cancelled"
            if progress_cb:
                progress_cb(20 + int((idx / float(max(1, len(attempts)))) * 65))

            tmp = self.temp_manager.create_temp_file(suffix=suffix)
            temp_candidates.append(tmp)
            ok, err = self._run_ffmpeg(ffmpeg_bin, source_path, tmp, args, is_cancelled)
            if not ok:
                last_err = err
                continue
            if not tmp.exists():
                continue
            sz = tmp.stat().st_size
            if sz <= 0:
                continue
            if best_size is None or sz < best_size:
                best_temp, best_size, best_strat = tmp, sz, strat
            if settings.mode == CompressionMode.TARGET_SIZE and sz <= settings.target_bytes:
                break

        return best_temp, best_size, best_strat, last_err

    @staticmethod
    def _probe_media(
        ffmpeg_bin: Path,
        source_path: Path,
    ) -> Tuple[float, bool, Optional[int]]:
        """Return (duration_seconds, has_audio_stream, video_height)."""
        ffprobe_bin = resolve_ffprobe_binary(ffmpeg_bin)
        kwargs: Dict[str, object] = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "timeout": 8,
            "env": get_clean_subprocess_env(ffprobe_bin or ffmpeg_bin),
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

        if ffprobe_bin is not None:
            try:
                proc = subprocess.run(
                    [
                        str(ffprobe_bin),
                        "-v",
                        "error",
                        "-show_entries",
                        "format=duration:stream=codec_type,height",
                        "-of",
                        "json",
                        str(source_path),
                    ],
                    **kwargs,  # type: ignore[arg-type]
                )
                if proc.returncode == 0 and proc.stdout:
                    data = json.loads(proc.stdout)
                    dur = float((data.get("format") or {}).get("duration") or 1.0)
                    streams = data.get("streams") or []
                    has_audio = any(s.get("codec_type") == "audio" for s in streams)
                    heights = [
                        int(s["height"])
                        for s in streams
                        if s.get("codec_type") == "video" and s.get("height")
                    ]
                    return max(0.5, dur), has_audio, (heights[0] if heights else None)
            except Exception:
                pass

        # Fallback: parse duration from ffmpeg -i stderr
        try:
            proc = subprocess.run(
                [str(ffmpeg_bin), "-hide_banner", "-i", str(source_path)],
                **kwargs,  # type: ignore[arg-type]
            )
            txt = proc.stderr or ""
            m = _DURATION_RE.search(txt)
            dur = 5.0
            if m:
                dur = float(m.group(1)) * 3600.0 + float(m.group(2)) * 60.0 + float(m.group(3))
            has_audio = "Audio:" in txt
            return max(0.5, dur), has_audio, None
        except Exception:
            return 5.0, True, None

    @staticmethod
    def _run_ffmpeg(
        ffmpeg_bin: Path,
        input_path: Path,
        output_path: Path,
        extra_args: List[str],
        is_cancelled: Optional[Callable[[], bool]] = None,
    ) -> Tuple[bool, Optional[str]]:
        cmd = [
            str(ffmpeg_bin),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(input_path),
            *extra_args,
            str(output_path),
        ]
        popen_kwargs: Dict[str, object] = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "env": get_clean_subprocess_env(ffmpeg_bin),
        }
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

        try:
            proc = subprocess.Popen(cmd, **popen_kwargs)  # type: ignore[arg-type]
        except OSError as exc:
            return False, f"Failed to launch FFmpeg '{ffmpeg_bin}': {exc}"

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
            return (
                False,
                f"FFmpeg exited with code {proc.returncode}: {detail}"
                if detail
                else f"FFmpeg exited with code {proc.returncode}",
            )
        return True, None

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
        job.strategy_used = f"kept_original_after_{strategy}"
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
                    f"kept original ({format_bytes(original_size)}) because FFmpeg output was larger."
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
