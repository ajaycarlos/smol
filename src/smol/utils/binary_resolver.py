"""External binary detection and locator.

Discovers bundled or system Ghostscript executables across Windows and Linux.
"""

import glob
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import List, Optional, Tuple


def _get_bundle_roots() -> List[Path]:
    """Return candidate root directories where bundled binaries may live."""
    roots: List[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.append(Path(meipass))

    # Source tree layout: src/smol/utils/binary_resolver.py -> repo root is 4 parents up
    repo_root = Path(__file__).resolve().parents[3]
    roots.append(repo_root)
    roots.append(Path.cwd())
    return roots


def _is_usable_executable(candidate: Path) -> bool:
    """Return True if candidate exists, is a file, and is executable."""
    if not candidate.is_file():
        return False
    if sys.platform == "win32":
        return candidate.suffix.lower() in (".exe", ".bat", ".cmd")
    return os.access(str(candidate), os.X_OK)


def resolve_ghostscript_binary(extra_search_dirs: Optional[List[Path]] = None) -> Optional[Path]:
    """Locate Ghostscript binary: bundled binaries first, then system PATH / standard installs."""
    if sys.platform == "win32":
        exe_names = ["gswin64c.exe", "gswin32c.exe", "gs.exe"]
        os_subdir = "windows"
    else:
        exe_names = ["gs"]
        os_subdir = "linux"

    search_dirs: List[Path] = []
    if extra_search_dirs:
        search_dirs.extend(extra_search_dirs)

    for root in _get_bundle_roots():
        search_dirs.append(root / "binaries" / os_subdir)
        search_dirs.append(root / "binaries" / os_subdir / "bin")
        search_dirs.append(root / "binaries")

    # 1. Bundled binary check first
    for directory in search_dirs:
        if not directory.exists():
            continue
        for name in exe_names:
            candidate = directory / name
            if _is_usable_executable(candidate):
                return candidate

    # 2. System PATH check
    for name in exe_names:
        found = shutil.which(name)
        if found:
            candidate = Path(found)
            if _is_usable_executable(candidate):
                return candidate

    # 3. Standard Windows Ghostscript installation paths
    if sys.platform == "win32":
        program_dirs = [
            os.environ.get("ProgramFiles", r"C:\Program Files"),
            os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        ]
        for base in program_dirs:
            if not base:
                continue
            pattern = os.path.join(base, "gs", "gs*", "bin", "gswin64c.exe")
            matches = sorted(glob.glob(pattern), reverse=True)
            for match in matches:
                candidate = Path(match)
                if _is_usable_executable(candidate):
                    return candidate

    return None


def resolve_ffmpeg_binary(extra_search_dirs: Optional[List[Path]] = None) -> Optional[Path]:
    """Locate ffmpeg binary: bundled binaries first, then system PATH."""
    if sys.platform == "win32":
        exe_names = ["ffmpeg.exe"]
        os_subdir = "windows"
    else:
        exe_names = ["ffmpeg"]
        os_subdir = "linux"

    search_dirs: List[Path] = []
    if extra_search_dirs:
        search_dirs.extend(extra_search_dirs)

    for root in _get_bundle_roots():
        search_dirs.append(root / "binaries" / os_subdir)
        search_dirs.append(root / "binaries" / os_subdir / "bin")
        search_dirs.append(root / "binaries")

    for directory in search_dirs:
        if not directory.exists():
            continue
        for name in exe_names:
            candidate = directory / name
            if _is_usable_executable(candidate):
                return candidate

    for name in exe_names:
        found = shutil.which(name)
        if found:
            candidate = Path(found)
            if _is_usable_executable(candidate):
                return candidate

    return None


def resolve_ffprobe_binary(ffmpeg_path: Optional[Path] = None) -> Optional[Path]:
    """Locate ffprobe alongside ffmpeg or on system PATH."""
    name = "ffprobe.exe" if sys.platform == "win32" else "ffprobe"
    if ffmpeg_path is not None:
        sibling = ffmpeg_path.parent / name
        if _is_usable_executable(sibling):
            return sibling
    found = shutil.which(name)
    if found:
        candidate = Path(found)
        if _is_usable_executable(candidate):
            return candidate
    return None


def get_ffmpeg_info(ffmpeg_path: Optional[Path] = None) -> Tuple[Optional[Path], Optional[str]]:
    """Return (resolved_path, version_string) for ffmpeg if available."""
    binary = ffmpeg_path or resolve_ffmpeg_binary()
    if not binary:
        return None, None

    kwargs = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "timeout": 5,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

    try:
        proc = subprocess.run([str(binary), "-version"], **kwargs)
        if proc.returncode == 0:
            first = (proc.stdout or "").strip().splitlines()[0].strip()
            parts = first.split()
            version = parts[2] if len(parts) >= 3 and parts[0].lower() == "ffmpeg" else first
            return binary, version or "available"
    except Exception:
        pass
    return binary, None


def get_ghostscript_info(gs_path: Optional[Path] = None) -> Tuple[Optional[Path], Optional[str]]:
    """Return (resolved_path, version_string) for Ghostscript if available."""
    binary = gs_path or resolve_ghostscript_binary()
    if not binary:
        return None, None

    kwargs = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "timeout": 5,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

    try:
        proc = subprocess.run([str(binary), "--version"], **kwargs)
        if proc.returncode == 0:
            version = (proc.stdout or "").strip().splitlines()[0].strip()
            return binary, version or "available"
    except Exception:
        pass
    return binary, None
