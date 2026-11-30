"""Runtime environment diagnostics and canonical interpreter verification.

Helps prevent intermittent missing-dependency failures (e.g. launching with
system ``/usr/bin/python3`` instead of the project's ``venv``) by surfacing
actionable ``sys.executable`` / ``sys.path`` diagnostics and optionally
delegating to the project virtualenv when invoked directly from source.
"""

from dataclasses import dataclass
import importlib.util
import logging
import os
from pathlib import Path
import subprocess
import sys
from typing import List, Optional, Sequence

from smol.utils.binary_resolver import get_ghostscript_info

logger = logging.getLogger(__name__)


@dataclass
class EnvironmentReport:
    """Snapshot of active Python interpreter, packages, and Ghostscript availability."""

    executable: str
    virtual_env: Optional[str]
    sys_path: List[str]
    missing_required: List[str]
    missing_optional: List[str]
    ghostscript_path: Optional[Path]
    ghostscript_version: Optional[str]
    project_venv_python: Optional[Path]


def get_repo_root() -> Path:
    """Return repository root derived from ``src/smol/utils/env_check.py``."""
    return Path(__file__).resolve().parents[3]


def check_module_spec(module_name: str) -> bool:
    """Return True if *module_name* is discoverable on ``sys.path`` without importing it."""
    try:
        return importlib.util.find_spec(module_name) is not None
    except (ImportError, ValueError, AttributeError):
        return False


def find_project_venv_python(repo_root: Optional[Path] = None) -> Optional[Path]:
    """Locate ``venv`` or ``.venv`` Python executable at the project root, if present."""
    root = repo_root or get_repo_root()
    candidates: List[Path] = []
    for venv_name in ("venv", ".venv"):
        venv_dir = root / venv_name
        if sys.platform == "win32":
            candidates.append(venv_dir / "Scripts" / "python.exe")
        else:
            candidates.append(venv_dir / "bin" / "python3")
            candidates.append(venv_dir / "bin" / "python")

    for candidate in candidates:
        if candidate.is_file():
            if sys.platform == "win32" or os.access(str(candidate), os.X_OK):
                return candidate
    return None


def is_running_in_venv(venv_root: Path) -> bool:
    """Return True if the active interpreter's prefix matches *venv_root*."""
    try:
        return Path(sys.prefix).resolve() == venv_root.resolve()
    except OSError:
        return os.path.abspath(sys.prefix) == os.path.abspath(str(venv_root))


def format_search_paths(paths: Optional[Sequence[str]] = None) -> str:
    """Format ``sys.path`` entries cleanly for diagnostic output."""
    entries = list(sys.path if paths is None else paths)
    if not entries:
        return "[]"
    return "[" + ", ".join(repr(p or "<cwd>") for p in entries) + "]"


def format_import_diagnostics(
    module_name: str,
    exc: Optional[BaseException] = None,
    install_hint: Optional[str] = None,
    repo_root: Optional[Path] = None,
) -> str:
    """Build an actionable diagnostic string with interpreter, venv, and ``sys.path``."""
    venv_env = os.environ.get("VIRTUAL_ENV") or "none"
    venv_python = find_project_venv_python(repo_root=repo_root)
    spec_found = check_module_spec(module_name)

    parts: List[str] = []
    if exc is not None:
        if isinstance(exc, ModuleNotFoundError) or not spec_found:
            parts.append(f"Missing Python module '{module_name}' ({exc}).")
        else:
            parts.append(
                f"Module '{module_name}' is installed but failed to initialize ({exc})."
            )
    elif not spec_found:
        parts.append(f"Missing Python module '{module_name}'.")
    else:
        parts.append(f"Module '{module_name}' failed check.")

    parts.append(f"Interpreter sys.executable={sys.executable!r} (VIRTUAL_ENV={venv_env!r}).")
    parts.append(f"Searched sys.path={format_search_paths()}.")

    if not spec_found:
        if venv_python is not None and not is_running_in_venv(venv_python.parent.parent):
            parts.append(
                f"Project venv detected at {str(venv_python)!r}; run with '{venv_python} -m smol.main' "
                "or './run_smol.sh'."
            )
        elif install_hint:
            parts.append(install_hint)
        else:
            parts.append(
                f"Install dependencies into this interpreter with: {sys.executable} -m pip install -r requirements.txt"
            )
    elif install_hint:
        parts.append(install_hint)

    return " ".join(parts)


def diagnose_runtime_environment(repo_root: Optional[Path] = None) -> EnvironmentReport:
    """Inspect required/optional Python dependencies and Ghostscript availability."""
    missing_required: List[str] = []
    for mod in ("PyQt5", "PIL"):
        if not check_module_spec(mod):
            missing_required.append(mod)

    missing_optional: List[str] = []
    if not check_module_spec("pynput"):
        missing_optional.append("pynput")
    if sys.platform != "win32" and not check_module_spec("Xlib"):
        missing_optional.append("python-xlib (Xlib)")

    gs_path, gs_version = get_ghostscript_info()
    return EnvironmentReport(
        executable=sys.executable,
        virtual_env=os.environ.get("VIRTUAL_ENV"),
        sys_path=list(sys.path),
        missing_required=missing_required,
        missing_optional=missing_optional,
        ghostscript_path=gs_path,
        ghostscript_version=gs_version,
        project_venv_python=find_project_venv_python(repo_root=repo_root),
    )


def _venv_has_modules(venv_python: Path, modules: Sequence[str]) -> bool:
    """Return True if *venv_python* can locate all requested top-level modules."""
    if not modules:
        return True
    check_code = (
        "import importlib.util, sys; "
        "missing = [m for m in sys.argv[1:] if importlib.util.find_spec(m) is None]; "
        "sys.exit(0 if not missing else 1)"
    )
    try:
        proc = subprocess.run(
            [str(venv_python), "-c", check_code, *modules],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        return proc.returncode == 0
    except Exception:
        return False


def maybe_reexec_into_project_venv(
    argv: Sequence[str],
    logger_obj: Optional[logging.Logger] = None,
    repo_root: Optional[Path] = None,
) -> None:
    """Re-exec into the repo's ``venv`` when launched from an incomplete interpreter.

    Prevents silent fallback (e.g. running ``PYTHONPATH=src python3 -m smol.main``
    with system ``/usr/bin/python3`` when ``pynput`` is only installed in ``venv``).
    Skipped when frozen, when ``SMOL_NO_VENV_REEXEC=1``, or after one re-exec.
    """
    if getattr(sys, "frozen", False):
        return
    if os.environ.get("_SMOL_VENV_REEXEC") == "1":
        return
    if os.environ.get("SMOL_NO_VENV_REEXEC") == "1":
        return

    modules_to_check = ["PyQt5", "PIL", "pynput"]
    if sys.platform != "win32":
        modules_to_check.append("Xlib")

    missing = [mod for mod in modules_to_check if not check_module_spec(mod)]
    if not missing:
        return

    root = repo_root or get_repo_root()
    venv_python = find_project_venv_python(repo_root=root)
    if venv_python is None:
        return

    venv_root = venv_python.parent.parent
    if is_running_in_venv(venv_root):
        return

    if not _venv_has_modules(venv_python, missing):
        return

    log = logger_obj or logger
    log.warning(
        "Interpreter %r is missing %s (VIRTUAL_ENV=%r, sys.path=%s); "
        "switching to canonical project virtualenv %r.",
        sys.executable,
        ", ".join(missing),
        os.environ.get("VIRTUAL_ENV") or "none",
        format_search_paths(),
        str(venv_python),
    )

    env = os.environ.copy()
    env["_SMOL_VENV_REEXEC"] = "1"
    env["VIRTUAL_ENV"] = str(venv_root)
    src_dir = str(root / "src")
    existing_pp = env.get("PYTHONPATH", "")
    pp_parts = [p for p in existing_pp.split(os.pathsep) if p]
    if src_dir not in pp_parts:
        pp_parts.insert(0, src_dir)
    env["PYTHONPATH"] = os.pathsep.join(pp_parts)

    if sys.platform == "win32":
        rc = subprocess.call(
            [str(venv_python), "-m", "smol.main", *argv],
            env=env,
        )
        sys.exit(rc)
        return

    os.execve(str(venv_python), [str(venv_python), "-m", "smol.main", *argv], env)
