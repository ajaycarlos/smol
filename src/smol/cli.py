"""Headless CLI interface for SMOL file compression.

Supports batch compression, target size ceilings, smallest mode, safe replace,
clipboard compression, and machine-readable JSON output.
"""

import argparse
from copy import deepcopy
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from smol import __version__
from smol.config.defaults import DEFAULT_CONFIG, KB_BYTES, MB_BYTES
from smol.core.models import (
    CompressionJob,
    CompressionMode,
    DropTargetOverride,
    JobStatus,
    QualityPreference,
)
from smol.core.pipeline import CompressionPipeline
from smol.utils.file_ops import GLOBAL_TEMP_MANAGER
from smol.utils.formatting import format_bytes, format_percent
from smol.utils.trash import GLOBAL_TRASH_UNDO_MANAGER

_SIZE_PATTERN = re.compile(r"^(\d+(?:\.\d+)?)\s*([a-zA-Z]*)$")


def parse_size_argument(val: str) -> int:
    """Parse human-readable size string (e.g. '200KB', '1.5MB', '500K', '102400') into bytes.

    Raises:
        argparse.ArgumentTypeError: If the string cannot be parsed into a positive byte count.
    """
    clean = val.strip()
    match = _SIZE_PATTERN.match(clean)
    if not match:
        raise argparse.ArgumentTypeError(
            f"Invalid size '{val}'. Expected format like '200KB', '1.5MB', '500K', or '1048576'."
        )
    num_str, unit_str = match.groups()
    try:
        num = float(num_str)
    except ValueError:
        raise argparse.ArgumentTypeError(f"Invalid numeric size value: {num_str}")

    unit = unit_str.upper()
    if unit in ("", "B", "BYTES"):
        multiplier = 1
    elif unit in ("K", "KB", "KIB"):
        multiplier = KB_BYTES
    elif unit in ("M", "MB", "MIB"):
        multiplier = MB_BYTES
    elif unit in ("G", "GB", "GIB"):
        multiplier = 1024 * MB_BYTES
    else:
        raise argparse.ArgumentTypeError(f"Unknown size unit '{unit_str}'. Supported: B, KB, MB, GB.")

    bytes_val = int(round(num * multiplier))
    if bytes_val <= 0:
        raise argparse.ArgumentTypeError(f"Size must be greater than zero, got {bytes_val} bytes.")
    return bytes_val


def build_parser() -> argparse.ArgumentParser:
    """Construct command-line argument parser for SMOL headless operations."""
    parser = argparse.ArgumentParser(
        prog="smol",
        description="SMOL — High-efficiency offline file compressor for images, PDFs, media, and docs.",
    )
    parser.add_argument(
        "files",
        nargs="*",
        help="One or more file paths or directories to compress.",
    )
    parser.add_argument(
        "-t",
        "--target",
        dest="target_size",
        type=parse_size_argument,
        default=None,
        help="Target size ceiling (e.g., '200KB', '1.5MB', '500K').",
    )
    parser.add_argument(
        "-s",
        "--smallest",
        action="store_true",
        default=False,
        help="Compress to the smallest possible size (max compact mode).",
    )
    parser.add_argument(
        "-q",
        "--quality",
        dest="quality",
        choices=["high", "high_readability", "balanced", "compact", "max_compact"],
        default="balanced",
        help="Quality preference trade-off (default: balanced).",
    )
    parser.add_argument(
        "-o",
        "--output-dir",
        dest="output_dir",
        type=str,
        default=None,
        help="Directory to save compressed output files.",
    )
    parser.add_argument(
        "--replace",
        action="store_true",
        default=False,
        help="Safely replace original files (moves original to trash with undo support).",
    )
    parser.add_argument(
        "--clipboard",
        action="store_true",
        default=False,
        help="Grab and compress the image currently on the system clipboard.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="Output results in JSON format for scripting and tooling.",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        default=False,
        help="Force headless CLI mode without starting the desktop GUI.",
    )
    parser.add_argument(
        "--gui",
        action="store_true",
        default=False,
        help="Launch the desktop GUI.",
    )
    parser.add_argument(
        "-v",
        "--version",
        action="version",
        version=f"SMOL {__version__}",
    )
    return parser


def is_cli_command(argv: Optional[Sequence[str]] = None) -> bool:
    """Determine whether the invocation should run headlessly or launch GUI.

    Returns True if explicit CLI flags (--headless, --target, -t, --smallest, -s,
    --clipboard, --json, --replace, -v, --version, -h, --help) are present.
    """
    if argv is None:
        # Check if running under a test runner (unittest or pytest)
        if any("unittest" in str(a) or "pytest" in str(a) for a in sys.argv):
            return False
        args_list = list(sys.argv[1:])
    else:
        args_list = list(argv)

    if not args_list:
        return False

    if "--gui" in args_list:
        return False

    explicit_triggers = {
        "-t",
        "--target",
        "-s",
        "--smallest",
        "--clipboard",
        "--json",
        "--replace",
        "--headless",
        "-v",
        "--version",
        "-h",
        "--help",
        "-q",
        "--quality",
        "-o",
        "--output-dir",
    }
    for arg in args_list:
        if arg in explicit_triggers:
            return True
        if (
            arg.startswith("-t=")
            or arg.startswith("--target=")
            or arg.startswith("-o=")
            or arg.startswith("--output-dir=")
            or arg.startswith("-q=")
            or arg.startswith("--quality=")
        ):
            return True

    return False


def _collect_target_files(file_args: List[str]) -> List[Path]:
    """Resolve file paths and recursively expand directories while ignoring hidden files."""
    collected: List[Path] = []
    seen = set()

    for item in file_args:
        path = Path(item).expanduser()
        if not path.exists():
            # Preserve explicit missing/broken-symlink arguments so pipeline emits exact error
            key = str(path)
            if key not in seen:
                seen.add(key)
                collected.append(path)
            continue
        if path.is_file():
            res = path.resolve()
            if res not in seen:
                seen.add(res)
                collected.append(path)
        elif path.is_dir():
            for root, _, filenames in os.walk(str(path)):
                for fname in sorted(filenames):
                    if fname.startswith("."):
                        continue
                    p = Path(root) / fname
                    res = p.resolve()
                    if res not in seen:
                        seen.add(res)
                        collected.append(p)
    return collected


def _grab_clipboard_image() -> Optional[Path]:
    """Capture clipboard image to a temporary PNG file."""
    # Try PIL ImageGrab first (works across platforms when supported)
    try:
        from PIL import ImageGrab
        im = ImageGrab.grabclipboard()
        if im is not None:
            temp_path = GLOBAL_TEMP_MANAGER.create_temp_file(prefix="cli_clipboard_", suffix=".png")
            im.save(str(temp_path), "PNG")
            return temp_path
    except Exception:
        pass

    # Fallback to PyQt5 QGuiApplication / QClipboard
    try:
        from PyQt5.QtWidgets import QApplication
        app = QApplication.instance()
        created_app = False
        if app is None:
            app = QApplication(sys.argv[:1])
            created_app = True
        clipboard = app.clipboard()
        qimg = clipboard.image()
        if not qimg.isNull():
            temp_path = GLOBAL_TEMP_MANAGER.create_temp_file(prefix="cli_clipboard_", suffix=".png")
            if qimg.save(str(temp_path), "PNG"):
                return temp_path
    except Exception:
        pass

    return None


def execute_cli(argv: Optional[Sequence[str]] = None) -> int:
    """Execute SMOL compression headlessly from command-line arguments.

    Returns:
        0 on success (or partial success where at least one file was compressed),
        1 on invalid arguments or total failure.
    """
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 1

    input_paths: List[Path] = []
    if args.files:
        input_paths = _collect_target_files(args.files)

    if args.clipboard:
        clip_path = _grab_clipboard_image()
        if clip_path is not None:
            input_paths.append(clip_path)
        else:
            if args.json:
                print(json.dumps({"error": "No image found on clipboard", "success": False}))
            else:
                sys.stderr.write("Error: No image found on the system clipboard.\n")
            if not input_paths:
                return 1

    if not input_paths:
        if args.json:
            print(json.dumps({"error": "No valid files specified to compress", "success": False}))
        else:
            sys.stderr.write("SMOL: No input files specified. Run 'smol --help' for usage.\n")
        return 1

    mode = CompressionMode.SMALLEST if args.smallest else CompressionMode.TARGET_SIZE
    target_bytes = args.target_size

    # Resolve quality preference
    quality_map = {
        "high": QualityPreference.HIGH_READABILITY,
        "high_readability": QualityPreference.HIGH_READABILITY,
        "balanced": QualityPreference.BALANCED,
        "compact": QualityPreference.MAX_COMPACT,
        "max_compact": QualityPreference.MAX_COMPACT,
    }
    quality_pref = quality_map.get(args.quality, QualityPreference.BALANCED)

    # Base configuration overrides
    config = deepcopy(DEFAULT_CONFIG)
    for section_key in ("image", "pdf", "document", "media"):
        if isinstance(config.get(section_key), dict):
            config[section_key]["quality_preference"] = quality_pref.value
    if args.output_dir:
        out_dir = Path(args.output_dir).expanduser()
        out_dir.mkdir(parents=True, exist_ok=True)
        config["output_directory"] = str(out_dir)

    pipeline = CompressionPipeline(config=config)

    jobs: List[CompressionJob] = []
    for p in input_paths:
        override = DropTargetOverride(
            mode=mode,
            target_bytes=target_bytes,
            replace_original=args.replace,
        )
        job = CompressionJob(
            source_path=p,
            target_override=override,
        )
        jobs.append(job)

    results_data: List[Dict[str, Any]] = []
    success_count = 0
    fail_count = 0
    total_orig = 0
    total_comp = 0
    overall_start = time.monotonic()

    for job in jobs:
        start_t = time.monotonic()
        processed = pipeline.process_single(job)
        elapsed_sec = max(0.001, time.monotonic() - start_t)

        # Handle safe replace if requested
        if args.replace and processed.status in (JobStatus.SUCCESS, JobStatus.WARNING):
            if processed.output_path and processed.output_path.exists() and processed.source_path.exists():
                trashed, info = GLOBAL_TRASH_UNDO_MANAGER.safe_trash_file(processed.source_path)
                if trashed:
                    try:
                        import shutil
                        shutil.move(str(processed.output_path), str(processed.source_path))
                        GLOBAL_TRASH_UNDO_MANAGER.record_replacement(
                            processed.source_path, trashed, info
                        )
                        processed.output_path = processed.source_path
                        processed.metadata["replaced_original"] = True
                    except Exception as exc:
                        processed.summary_message += f" (Replace failed: {exc})"

        is_ok = processed.status in (JobStatus.SUCCESS, JobStatus.WARNING, JobStatus.SKIPPED)
        if is_ok:
            success_count += 1
            total_orig += processed.original_size
            total_comp += processed.compressed_size or processed.original_size
        else:
            fail_count += 1

        rec = {
            "source": str(processed.source_path),
            "output": str(processed.output_path) if processed.output_path else None,
            "status": processed.status.value,
            "original_size": processed.original_size,
            "compressed_size": processed.compressed_size,
            "saved_bytes": processed.saved_bytes,
            "reduction_percent": round(processed.reduction_percent, 2),
            "target_met": processed.target_met,
            "elapsed_seconds": round(elapsed_sec, 3),
            "message": processed.summary_message or processed.error_message or "",
        }
        results_data.append(rec)

        if not args.json:
            if processed.status in (JobStatus.SUCCESS, JobStatus.WARNING):
                orig_fmt = format_bytes(processed.original_size)
                comp_fmt = format_bytes(processed.compressed_size)
                pct_fmt = format_percent(processed.reduction_percent)
                out_name = processed.output_path.name if processed.output_path else ""
                print(
                    f"[OK] {processed.source_path.name}: {orig_fmt} -> {comp_fmt} "
                    f"(-{pct_fmt}) in {elapsed_sec:.2f}s => {out_name}"
                )
            elif processed.status == JobStatus.SKIPPED:
                print(f"[SKIPPED] {processed.source_path.name}: {processed.summary_message}")
            else:
                err_msg = processed.error_message or processed.summary_message or "Compression failed"
                print(f"[ERROR] {processed.source_path.name}: {err_msg}")

    overall_elapsed = max(0.001, time.monotonic() - overall_start)
    total_saved = max(0, total_orig - total_comp)
    total_pct = (total_saved / float(total_orig) * 100.0) if total_orig > 0 else 0.0

    if args.json:
        payload = {
            "version": __version__,
            "success": success_count > 0,
            "total_files": len(jobs),
            "succeeded": success_count,
            "failed": fail_count,
            "total_original_bytes": total_orig,
            "total_compressed_bytes": total_comp,
            "total_saved_bytes": total_saved,
            "total_reduction_percent": round(total_pct, 2),
            "elapsed_seconds": round(overall_elapsed, 3),
            "results": results_data,
        }
        print(json.dumps(payload, indent=2))
    else:
        print(
            f"\nFinished: {success_count} file(s) compressed, {fail_count} failed "
            f"| Saved {format_bytes(total_saved)} ({format_percent(total_pct)} reduction) "
            f"in {overall_elapsed:.2f}s."
        )

    return 0 if success_count > 0 else 1
