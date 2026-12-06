"""External binary detection and locator.

Discovers bundled or system Ghostscript executables across Windows and Linux.
"""

import glob
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Dict, List, Optional, Tuple


def _bundle_runtime_dirs() -> List[Path]:
    """Return PyInstaller bundle directories whose libs should not leak to system tools."""
    dirs: List[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        dirs.append(Path(meipass))
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        dirs.append(exe_dir)
        dirs.append(exe_dir / "_internal")
    return dirs


def _is_path_inside_dirs(candidate: Optional[Path], dirs: List[Path]) -> bool:
    if candidate is None or not dirs:
        return False
    try:
        resolved = candidate.resolve()
    except OSError:
        resolved = candidate
    for base in dirs:
        try:
            base_res = base.resolve()
        except OSError:
            base_res = base
        if resolved == base_res or base_res in resolved.parents:
            return True
    return False


def get_clean_subprocess_env(target_binary: Optional[Path] = None) -> Dict[str, str]:
    """Return an environment safe for spawning system binaries from a frozen bundle.

    PyInstaller on Linux sets ``LD_LIBRARY_PATH`` (and Qt/GL env vars) to point
    inside ``_internal`` / ``_MEIPASS``, which causes system binaries such as
    ``/usr/bin/gs``, ``/usr/bin/ffmpeg``, and ``xdg-open`` to load the bundled
    ``libstdc++.so.6`` instead of the host system's library (triggering errors
    like ``GLIBCXX_3.4.32 not found``).
    """
    env = dict(os.environ)
    if sys.platform == "win32":
        return env

    bundle_dirs = _bundle_runtime_dirs()
    is_bundled_tool = target_binary is not None and _is_path_inside_dirs(target_binary, bundle_dirs)
    if is_bundled_tool:
        return env

    def _strip_bundle_paths(raw_value: str) -> str:
        kept: List[str] = []
        for entry in raw_value.split(os.pathsep):
            if not entry:
                continue
            p = Path(entry)
            if _is_path_inside_dirs(p, bundle_dirs):
                continue
            if entry.rstrip("/").endswith("/_internal"):
                continue
            kept.append(entry)
        return os.pathsep.join(kept)

    if "LD_LIBRARY_PATH_ORIG" in env:
        orig = env["LD_LIBRARY_PATH_ORIG"]
        if orig:
            env["LD_LIBRARY_PATH"] = orig
        else:
            env.pop("LD_LIBRARY_PATH", None)
    elif "LD_LIBRARY_PATH" in env:
        cleaned_ld = _strip_bundle_paths(env["LD_LIBRARY_PATH"])
        if cleaned_ld:
            env["LD_LIBRARY_PATH"] = cleaned_ld
        else:
            env.pop("LD_LIBRARY_PATH", None)

    for var_name in (
        "LD_PRELOAD",
        "QT_PLUGIN_PATH",
        "QT_QPA_PLATFORM_PLUGIN_PATH",
        "QML2_IMPORT_PATH",
        "GTK_PATH",
        "GDK_PIXBUF_MODULE_FILE",
        "PYTHONHOME",
        "PYTHONPATH",
    ):
        orig_key = f"{var_name}_ORIG"
        if orig_key in env:
            if env[orig_key]:
                env[var_name] = env[orig_key]
            else:
                env.pop(var_name, None)
        elif var_name in env and (bundle_dirs or "/_internal" in env[var_name]):
            if var_name == "PYTHONHOME" and _is_path_inside_dirs(Path(env[var_name]), bundle_dirs):
                env.pop(var_name, None)
            elif var_name == "GDK_PIXBUF_MODULE_FILE" and (
                _is_path_inside_dirs(Path(env[var_name]), bundle_dirs)
                or "/_internal" in env[var_name]
            ):
                env.pop(var_name, None)
            else:
                cleaned = _strip_bundle_paths(env[var_name])
                if cleaned:
                    env[var_name] = cleaned
                else:
                    env.pop(var_name, None)

    return env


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


def _is_64bit_python() -> bool:
    """Return True when the current Python interpreter is 64-bit."""
    return sys.maxsize > 2**32


def _is_64bit_windows_os() -> bool:
    """Return True when running on 64-bit Windows (native or WOW64)."""
    if sys.platform != "win32":
        return False
    if _is_64bit_python():
        return True
    arch = os.environ.get("PROCESSOR_ARCHITECTURE", "").strip().upper()
    wow64_arch = os.environ.get("PROCESSOR_ARCHITEW6432", "").strip().upper()
    return arch in ("AMD64", "ARM64") or wow64_arch in ("AMD64", "ARM64")


def _windows_arch_subdir() -> str:
    """Return the preferred Windows bundled binaries architecture subdir ('x64' or 'x86')."""
    return "x64" if _is_64bit_python() else "x86"


def _windows_program_files_dirs() -> List[str]:
    """Return unique Windows Program Files base paths including WOW64 ProgramW6432."""
    raw = [
        os.environ.get("ProgramFiles", r"C:\Program Files"),
        os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        os.environ.get("ProgramW6432", ""),
    ]
    dirs: List[str] = []
    seen = set()
    for entry in raw:
        cleaned = (entry or "").strip()
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            dirs.append(cleaned)
    return dirs


def _iter_ghostscript_candidates(extra_search_dirs: Optional[List[Path]] = None) -> List[Path]:
    """Return ordered unique Ghostscript candidate paths (bundled, PATH, standard dirs)."""
    if sys.platform == "win32":
        if not _is_64bit_windows_os():
            exe_names = ["gswin32c.exe", "gs.exe"]
        elif not _is_64bit_python():
            exe_names = ["gswin32c.exe", "gswin64c.exe", "gs.exe"]
        else:
            exe_names = ["gswin64c.exe", "gswin32c.exe", "gs.exe"]
        os_subdir = "windows"
    else:
        exe_names = ["gs"]
        os_subdir = "linux"

    search_dirs: List[Path] = []
    if extra_search_dirs:
        search_dirs.extend(extra_search_dirs)

    win_arch = _windows_arch_subdir() if sys.platform == "win32" else None
    for root in _get_bundle_roots():
        if win_arch is not None:
            search_dirs.append(root / "binaries" / os_subdir / win_arch)
            search_dirs.append(root / "binaries" / os_subdir / win_arch / "bin")
        search_dirs.append(root / "binaries" / os_subdir)
        search_dirs.append(root / "binaries" / os_subdir / "bin")
        search_dirs.append(root / "binaries")

    candidates: List[Path] = []
    seen = set()

    def _add(p: Path) -> None:
        key = str(p)
        if key not in seen and _is_usable_executable(p):
            seen.add(key)
            candidates.append(p)

    # 1. Bundled binary check first
    for directory in search_dirs:
        if not directory.exists():
            continue
        for name in exe_names:
            _add(directory / name)

    # 2. System PATH check
    for name in exe_names:
        found = shutil.which(name)
        if found:
            _add(Path(found))

    # 3. Standard Windows Ghostscript installation paths (32-bit & 64-bit)
    if sys.platform == "win32":
        for base in _windows_program_files_dirs():
            for name in exe_names:
                pattern = os.path.join(base, "gs", "gs*", "bin", name)
                matches = sorted(glob.glob(pattern), reverse=True)
                for match in matches:
                    _add(Path(match))

    return candidates


def resolve_ghostscript_binary(extra_search_dirs: Optional[List[Path]] = None) -> Optional[Path]:
    """Locate Ghostscript binary: bundled binaries first, then system PATH / standard installs."""
    candidates = _iter_ghostscript_candidates(extra_search_dirs=extra_search_dirs)
    return candidates[0] if candidates else None


def _iter_ffmpeg_candidates(extra_search_dirs: Optional[List[Path]] = None) -> List[Path]:
    """Return ordered unique FFmpeg candidate paths (bundled first, then system PATH)."""
    if sys.platform == "win32":
        exe_names = ["ffmpeg.exe"]
        os_subdir = "windows"
    else:
        exe_names = ["ffmpeg"]
        os_subdir = "linux"

    search_dirs: List[Path] = []
    if extra_search_dirs:
        search_dirs.extend(extra_search_dirs)

    win_arch = _windows_arch_subdir() if sys.platform == "win32" else None
    for root in _get_bundle_roots():
        if win_arch is not None:
            search_dirs.append(root / "binaries" / os_subdir / win_arch)
            search_dirs.append(root / "binaries" / os_subdir / win_arch / "bin")
        search_dirs.append(root / "binaries" / os_subdir)
        search_dirs.append(root / "binaries" / os_subdir / "bin")
        search_dirs.append(root / "binaries")

    candidates: List[Path] = []
    seen = set()

    def _add(p: Path) -> None:
        key = str(p)
        if key not in seen and _is_usable_executable(p):
            seen.add(key)
            candidates.append(p)

    for directory in search_dirs:
        if not directory.exists():
            continue
        for name in exe_names:
            _add(directory / name)

    for name in exe_names:
        found = shutil.which(name)
        if found:
            _add(Path(found))

    return candidates


def resolve_ffmpeg_binary(extra_search_dirs: Optional[List[Path]] = None) -> Optional[Path]:
    """Locate ffmpeg binary: bundled binaries first, then system PATH."""
    candidates = _iter_ffmpeg_candidates(extra_search_dirs=extra_search_dirs)
    return candidates[0] if candidates else None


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
    """Return (resolved_path, version_string) for a working ffmpeg binary."""
    candidates = [ffmpeg_path] if ffmpeg_path is not None else _iter_ffmpeg_candidates()
    for binary in candidates:
        if binary is None or not _is_usable_executable(binary):
            continue
        kwargs: Dict[str, object] = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "timeout": 5,
            "env": get_clean_subprocess_env(binary),
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

        try:
            proc = subprocess.run([str(binary), "-version"], **kwargs)  # type: ignore[arg-type]
            if proc.returncode == 0:
                lines = (proc.stdout or "").strip().splitlines()
                first = lines[0].strip() if lines else ""
                parts = first.split()
                version = parts[2] if len(parts) >= 3 and parts[0].lower() == "ffmpeg" else first
                return binary, version or "available"
        except Exception:
            continue
    return None, None


def get_ghostscript_info(gs_path: Optional[Path] = None) -> Tuple[Optional[Path], Optional[str]]:
    """Return (resolved_path, version_string) for a working Ghostscript binary."""
    candidates = [gs_path] if gs_path is not None else _iter_ghostscript_candidates()
    for binary in candidates:
        if binary is None or not _is_usable_executable(binary):
            continue
        kwargs: Dict[str, object] = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "timeout": 5,
            "env": get_clean_subprocess_env(binary),
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

        try:
            proc = subprocess.run([str(binary), "--version"], **kwargs)  # type: ignore[arg-type]
            if proc.returncode == 0:
                lines = (proc.stdout or "").strip().splitlines()
                version = lines[0].strip() if lines else ""
                return binary, version or "available"
        except Exception:
            continue
    return None, None
