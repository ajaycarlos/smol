"""Safe local filesystem operations and temporary file lifecycle management.

Calculates unique non-colliding file names, manages temporary files with automatic
cleanup on cancel/error/exit, and ensures originals are never overwritten automatically.
"""

import atexit
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
from typing import Optional, Set


class TempFileManager:
    """Thread-safe registry for temporary files with guaranteed cleanup."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._paths: Set[Path] = set()
        atexit.register(self.cleanup_all)

    def create_temp_file(
        self,
        suffix: str = ".tmp",
        prefix: str = "smol_",
        directory: Optional[Path] = None,
    ) -> Path:
        """Create a closed temporary file path and register it for cleanup."""
        target_dir: Optional[str] = None
        if directory is not None:
            directory.mkdir(parents=True, exist_ok=True)
            target_dir = str(directory)

        fd, raw_path = tempfile.mkstemp(prefix=prefix, suffix=suffix, dir=target_dir)
        os.close(fd)
        path = Path(raw_path)
        with self._lock:
            self._paths.add(path)
        return path

    def register(self, path: Path) -> Path:
        """Register an existing temporary path for cleanup."""
        with self._lock:
            self._paths.add(path)
        return path

    def remove(self, path: Optional[Path]) -> None:
        """Delete a single temporary file and unregister it."""
        if path is None:
            return
        try:
            if path.exists():
                path.unlink()
        except OSError:
            pass
        finally:
            with self._lock:
                self._paths.discard(path)

    def cleanup_all(self) -> None:
        """Delete all tracked temporary files."""
        with self._lock:
            targets = list(self._paths)
            self._paths.clear()
        for path in targets:
            try:
                if path.exists():
                    path.unlink()
            except OSError:
                pass


GLOBAL_TEMP_MANAGER = TempFileManager()


def format_size_suffix(mode: str = "target_size", target_bytes: Optional[int] = None) -> str:
    """Build a clean filename suffix for a chosen compression target or mode."""
    if str(mode).lower() == "smallest":
        return "_smallest"
    if target_bytes is None or target_bytes <= 0:
        return "_smol"

    mb = 1000 * 1000
    if target_bytes >= mb:
        if target_bytes % mb == 0:
            return f"_{target_bytes // mb}MB"
        val = target_bytes / float(mb)
        text = f"{val:.2f}".rstrip("0").rstrip(".")
        return f"_{text}MB"

    kb = max(1, int(round(target_bytes / 1000.0)))
    return f"_{kb}KB"


def format_actual_size_suffix(byte_count: int) -> str:
    """Build an honest ceiling-rounded size suffix for an actual output byte count."""
    size = max(1, int(byte_count))
    mb = 1000 * 1000
    if size >= mb:
        if size % mb == 0:
            return f"_{size // mb}MB"
        tenths = math.ceil(size / (mb / 10.0)) / 10.0
        text = f"{tenths:.1f}".rstrip("0").rstrip(".")
        return f"_{text}MB"

    kb = max(1, int(math.ceil(size / 1000.0)))
    return f"_{kb}KB"


def generate_output_path(
    source_path: Path,
    suffix: str = "_smol",
    target_dir: Optional[Path] = None,
    extension: Optional[str] = None,
    size_suffix: Optional[str] = None,
) -> Path:
    """Generate a safe, non-destructive destination file path.

    Guarantees that the returned path never equals source_path and never
    collides with any existing file on disk.
    """
    source_resolved = source_path.resolve()
    dest_dir = Path(target_dir) if target_dir else source_path.parent
    dest_dir.mkdir(parents=True, exist_ok=True)

    raw_suffix = size_suffix if size_suffix else suffix
    clean_suffix = (raw_suffix or "_smol").replace("/", "").replace("\\", "").strip()
    if not clean_suffix:
        clean_suffix = "_smol"
    if not clean_suffix.startswith("_") and not clean_suffix.startswith("-"):
        clean_suffix = "_" + clean_suffix

    ext = extension if extension is not None else source_path.suffix
    if ext and not ext.startswith("."):
        ext = "." + ext

    candidate = dest_dir / f"{source_path.stem}{clean_suffix}{ext}"
    counter = 1
    while candidate.exists() or candidate.resolve() == source_resolved:
        candidate = dest_dir / f"{source_path.stem}{clean_suffix}_{counter}{ext}"
        counter += 1
    return candidate


def atomic_commit_file(temp_path: Path, dest_path: Path) -> Path:
    """Move or replace temp_path into dest_path safely across filesystems."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(str(temp_path), str(dest_path))
    except OSError:
        # Cross-device fallback: copy to staging file in dest_dir then os.replace
        staging_fd, staging_name = tempfile.mkstemp(
            prefix=".smol_stage_",
            suffix=dest_path.suffix,
            dir=str(dest_path.parent),
        )
        os.close(staging_fd)
        staging_path = Path(staging_name)
        try:
            shutil.copyfile(str(temp_path), str(staging_path))
            os.replace(str(staging_path), str(dest_path))
        finally:
            if staging_path.exists():
                try:
                    staging_path.unlink()
                except OSError:
                    pass
            if temp_path.exists():
                try:
                    temp_path.unlink()
                except OSError:
                    pass
    return dest_path


def reveal_in_file_manager(path: Path) -> bool:
    """Open the containing folder (and highlight file where supported)."""
    target = path.resolve()
    folder = target if target.is_dir() else target.parent
    if not folder.exists():
        return False

    try:
        if sys.platform == "win32":
            if target.is_file():
                subprocess.Popen(["explorer", "/select,", str(target)])
            else:
                os.startfile(str(folder))  # type: ignore[attr-defined]
            return True
        if sys.platform == "darwin":
            if target.is_file():
                subprocess.Popen(["open", "-R", str(target)])
            else:
                subprocess.Popen(["open", str(folder)])
            return True
        subprocess.Popen(["xdg-open", str(folder)])
        return True
    except Exception:
        return False


def open_file_default(path: Path) -> bool:
    """Open a file with the system's default application."""
    if not path.exists():
        return False
    try:
        if sys.platform == "win32":
            os.startfile(str(path))  # type: ignore[attr-defined]
            return True
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
            return True
        subprocess.Popen(["xdg-open", str(path)])
        return True
    except Exception:
        return False
