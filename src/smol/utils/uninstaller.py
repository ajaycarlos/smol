"""Cross-platform uninstallation and cleanup helpers for SMOL.

Handles complete removal of SMOL configuration, single-instance lock files,
temporary files, autostart entries, desktop shortcuts, registry Run entries,
and packaged installation directories while safely preserving source checkouts.
"""

from dataclasses import dataclass, field
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import List, Optional

from smol.config.store import get_default_config_path
from smol.utils.file_ops import GLOBAL_TEMP_MANAGER

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class InstallContext:
    """Describes how SMOL is currently installed and running."""

    platform: str
    is_frozen: bool
    is_source_checkout: bool
    install_dir: Optional[Path]
    inno_uninstaller: Optional[Path]
    is_system_deb: bool


@dataclass
class UninstallPlan:
    """Resolved list of paths and OS registrations targeted for removal."""

    context: InstallContext
    config_dir: Path
    config_file: Path
    lock_file: Path
    autostart_files: List[Path] = field(default_factory=list)
    shortcut_files: List[Path] = field(default_factory=list)
    user_bundle_dirs: List[Path] = field(default_factory=list)
    windows_run_key_present: bool = False
    manual_notes: List[str] = field(default_factory=list)


@dataclass
class UninstallResult:
    """Summary of completed and deferred uninstall actions."""

    removed_paths: List[str] = field(default_factory=list)
    removed_registry_entries: List[str] = field(default_factory=list)
    deferred_cleanup: Optional[str] = None
    errors: List[str] = field(default_factory=list)
    manual_notes: List[str] = field(default_factory=list)


def _repo_root_from_source() -> Path:
    return Path(__file__).resolve().parents[3]


def detect_install_context(
    *,
    platform: Optional[str] = None,
    is_frozen: Optional[bool] = None,
    executable_path: Optional[Path] = None,
) -> InstallContext:
    """Inspect the active runtime to determine whether SMOL is packaged or running from source."""
    plat = platform or sys.platform
    frozen = bool(getattr(sys, "frozen", False)) if is_frozen is None else bool(is_frozen)
    exe = Path(executable_path) if executable_path is not None else Path(sys.executable)

    install_dir: Optional[Path] = None
    inno_uninstaller: Optional[Path] = None
    is_system_deb = False
    is_source = False

    if frozen:
        try:
            install_dir = exe.resolve().parent
        except OSError:
            install_dir = exe.parent
        if plat == "win32":
            candidate = install_dir / "unins000.exe"
            if candidate.is_file():
                inno_uninstaller = candidate
        elif plat.startswith("linux"):
            if str(install_dir) == "/opt/smol" or Path("/var/lib/dpkg/info/smol.list").is_file():
                is_system_deb = True
    else:
        repo_root = _repo_root_from_source()
        if (repo_root / "src" / "smol").is_dir() or (repo_root / ".git").exists():
            is_source = True
        if plat.startswith("linux") and Path("/var/lib/dpkg/info/smol.list").is_file():
            is_system_deb = True

    return InstallContext(
        platform=plat,
        is_frozen=frozen,
        is_source_checkout=is_source,
        install_dir=install_dir,
        inno_uninstaller=inno_uninstaller,
        is_system_deb=is_system_deb,
    )


def _has_windows_run_entry() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg  # type: ignore

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_READ,
        ) as key:
            winreg.QueryValueEx(key, "SMOL")
            return True
    except OSError:
        return False
    except Exception:
        return False


def _remove_windows_run_entry() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg  # type: ignore

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_SET_VALUE,
        ) as key:
            winreg.DeleteValue(key, "SMOL")
            return True
    except FileNotFoundError:
        return False
    except OSError:
        return False
    except Exception:
        return False


def collect_uninstall_targets(
    *,
    context: Optional[InstallContext] = None,
    config_file: Optional[Path] = None,
    home_dir: Optional[Path] = None,
    appdata_dir: Optional[Path] = None,
    user_profile_dir: Optional[Path] = None,
) -> UninstallPlan:
    """Discover all SMOL user data, autostart entries, shortcuts, and packaged files."""
    ctx = context or detect_install_context()
    cfg_file = Path(config_file) if config_file is not None else get_default_config_path()
    cfg_dir = cfg_file.parent
    lock_file = cfg_dir / "smol.lock"

    home = Path(home_dir) if home_dir is not None else Path.home()
    plan = UninstallPlan(
        context=ctx,
        config_dir=cfg_dir,
        config_file=cfg_file,
        lock_file=lock_file,
    )

    if ctx.platform == "win32":
        appdata = Path(appdata_dir) if appdata_dir is not None else Path(
            os.environ.get("APPDATA") or (home / "AppData" / "Roaming")
        )
        profile = Path(user_profile_dir) if user_profile_dir is not None else Path(
            os.environ.get("USERPROFILE") or home
        )
        startup_lnk = appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "SMOL.lnk"
        if startup_lnk.exists():
            plan.autostart_files.append(startup_lnk)

        for candidate in (
            appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "SMOL.lnk",
            appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "SMOL" / "SMOL.lnk",
            appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "SMOL" / "Uninstall SMOL.lnk",
            profile / "Desktop" / "SMOL.lnk",
        ):
            if candidate.exists():
                plan.shortcut_files.append(candidate)

        plan.windows_run_key_present = _has_windows_run_entry()
        if ctx.is_frozen and ctx.install_dir is not None:
            plan.user_bundle_dirs.append(ctx.install_dir)
    else:
        xdg_config = Path(os.environ.get("XDG_CONFIG_HOME") or (home / ".config"))
        xdg_data = Path(os.environ.get("XDG_DATA_HOME") or (home / ".local" / "share"))

        autostart_desktop = xdg_config / "autostart" / "smol.desktop"
        if autostart_desktop.exists():
            plan.autostart_files.append(autostart_desktop)

        shortcut_candidates: List[Path] = [
            xdg_data / "applications" / "smol.desktop",
            home / ".local" / "bin" / "smol",
            home / "Desktop" / "smol.desktop",
            xdg_data / "icons" / "hicolor" / "scalable" / "apps" / "smol.svg",
        ]
        for sz in (16, 24, 32, 48, 64, 128, 256, 512):
            shortcut_candidates.append(
                xdg_data / "icons" / "hicolor" / f"{sz}x{sz}" / "apps" / "smol.png"
            )
        for candidate in shortcut_candidates:
            if candidate.exists() or candidate.is_symlink():
                plan.shortcut_files.append(candidate)

        local_bundle = xdg_data / "smol"
        if local_bundle.exists():
            plan.user_bundle_dirs.append(local_bundle)

        if ctx.is_system_deb:
            plan.manual_notes.append(
                "System package detected (/opt/smol). Remove system files with: sudo apt purge smol"
            )

    if ctx.is_source_checkout:
        plan.manual_notes.append(
            "Running from a source checkout — source code and virtualenv files are preserved."
        )

    return plan


def _remove_path_safe(path: Path, removed: List[str], errors: List[str]) -> None:
    try:
        if path.is_symlink() or path.is_file():
            path.unlink()
            removed.append(str(path))
        elif path.is_dir():
            shutil.rmtree(str(path))
            removed.append(str(path))
    except FileNotFoundError:
        pass
    except OSError as exc:
        errors.append(f"Failed to remove {path}: {exc}")


def _schedule_deferred_cleanup(plan: UninstallPlan) -> Optional[str]:
    """Schedule post-exit cleanup for a running frozen bundle that cannot delete itself in-process."""
    ctx = plan.context
    if not ctx.is_frozen or ctx.install_dir is None:
        return None

    if ctx.platform == "win32":
        if ctx.inno_uninstaller is not None and ctx.inno_uninstaller.is_file():
            cmd = [
                str(ctx.inno_uninstaller),
                "/SILENT",
                "/SUPPRESSMSGBOXES",
                "/NORESTART",
            ]
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
            subprocess.Popen(cmd, creationflags=flags, close_fds=True)
            return f"Launched Windows uninstaller: {ctx.inno_uninstaller}"

        install_str = str(ctx.install_dir)
        batch_cmd = f'ping 127.0.0.1 -n 3 > nul & rmdir /s /q "{install_str}"'
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        ) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen(["cmd.exe", "/c", batch_cmd], creationflags=flags, close_fds=True)
        return f"Scheduled deferred folder removal: {install_str}"

    if ctx.platform.startswith("linux") and not ctx.is_system_deb:
        if os.access(str(ctx.install_dir.parent), os.W_OK):
            install_str = str(ctx.install_dir)
            subprocess.Popen(
                ["sh", "-c", 'sleep 1; rm -rf -- "$1"', "smol-uninstall", install_str],
                start_new_session=True,
                close_fds=True,
            )
            return f"Scheduled deferred folder removal: {install_str}"
    return None


def perform_uninstall(
    plan: UninstallPlan,
    *,
    remove_config: bool = True,
    remove_registry: bool = True,
    launch_deferred_cleanup: bool = True,
) -> UninstallResult:
    """Execute cleanup according to *plan*, returning a detailed summary."""
    result = UninstallResult(manual_notes=list(plan.manual_notes))

    GLOBAL_TEMP_MANAGER.cleanup_all()

    if plan.lock_file.exists():
        _remove_path_safe(plan.lock_file, result.removed_paths, result.errors)

    if remove_config:
        if plan.config_file.exists():
            _remove_path_safe(plan.config_file, result.removed_paths, result.errors)
        if plan.config_dir.is_dir():
            try:
                remaining = list(plan.config_dir.iterdir())
                if not remaining:
                    plan.config_dir.rmdir()
                    result.removed_paths.append(str(plan.config_dir))
                else:
                    shutil.rmtree(str(plan.config_dir))
                    result.removed_paths.append(str(plan.config_dir))
            except OSError as exc:
                result.errors.append(f"Failed to remove {plan.config_dir}: {exc}")

    for path in plan.autostart_files + plan.shortcut_files:
        _remove_path_safe(path, result.removed_paths, result.errors)

    if remove_registry and plan.windows_run_key_present:
        if _remove_windows_run_entry():
            result.removed_registry_entries.append(
                r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run\SMOL"
            )

    for bundle_dir in plan.user_bundle_dirs:
        if plan.context.is_frozen and plan.context.install_dir == bundle_dir:
            continue
        _remove_path_safe(bundle_dir, result.removed_paths, result.errors)

    if launch_deferred_cleanup and plan.context.is_frozen:
        try:
            result.deferred_cleanup = _schedule_deferred_cleanup(plan)
        except OSError as exc:
            result.errors.append(f"Failed to schedule deferred bundle cleanup: {exc}")

    return result
