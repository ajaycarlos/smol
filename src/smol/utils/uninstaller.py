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
from typing import Dict, List, Optional, Tuple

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
    windows_context_menu_present: bool = False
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


def _has_windows_context_menu_entry() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg  # type: ignore

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Classes\*\shell\SMOL",
            0,
            winreg.KEY_READ,
        ):
            return True
    except OSError:
        return False
    except Exception:
        return False


def _delete_reg_key_tree(root_key: int, subkey_path: str) -> bool:
    """Recursively delete a Windows registry key and all subkeys."""
    try:
        import winreg  # type: ignore

        with winreg.OpenKey(root_key, subkey_path, 0, winreg.KEY_ALL_ACCESS) as key:
            while True:
                try:
                    child = winreg.EnumKey(key, 0)
                    _delete_reg_key_tree(root_key, f"{subkey_path}\\{child}")
                except OSError:
                    break
        winreg.DeleteKey(root_key, subkey_path)
        return True
    except FileNotFoundError:
        return True
    except OSError:
        return False
    except Exception:
        return False


def _remove_windows_context_menu_entry() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg  # type: ignore

        return _delete_reg_key_tree(winreg.HKEY_CURRENT_USER, r"Software\Classes\*\shell\SMOL")
    except Exception:
        return False


def update_linux_desktop_caches(data_home: Optional[Path] = None) -> None:
    """Refresh XDG desktop menu and icon databases so uninstalled apps vanish immediately."""
    if not sys.platform.startswith("linux"):
        return
    home = Path.home()
    apps_dir = str(data_home / "applications") if data_home is not None else str(
        Path(os.environ.get("XDG_DATA_HOME") or (home / ".local" / "share")) / "applications"
    )
    icons_dir = str(data_home / "icons" / "hicolor") if data_home is not None else str(
        Path(os.environ.get("XDG_DATA_HOME") or (home / ".local" / "share")) / "icons" / "hicolor"
    )

    for app_path in (apps_dir, "/usr/share/applications"):
        if Path(app_path).is_dir():
            try:
                subprocess.run(
                    ["update-desktop-database", app_path],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3,
                )
            except Exception:
                pass

    for icon_path in (icons_dir, "/usr/share/icons/hicolor"):
        icon_dir = Path(icon_path)
        if icon_dir.is_dir():
            try:
                os.utime(str(icon_dir), None)
            except OSError:
                pass
            for cmd in (
                ["gtk-update-icon-cache", "-f", "-t", icon_path],
                ["update-icon-caches", icon_path],
            ):
                try:
                    subprocess.run(
                        cmd,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=3,
                    )
                except Exception:
                    pass

    try:
        subprocess.run(
            ["xdg-icon-resource", "forceupdate"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
    except Exception:
        pass

    # KDE Sycoca refresh if available
    for sycoca_bin in ("kbuildsycoca6", "kbuildsycoca5"):
        try:
            subprocess.run(
                [sycoca_bin, "--noincremental"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
            )
            break
        except Exception:
            pass


def find_linux_privilege_escalator() -> Optional[str]:
    """Find the first available graphical privilege escalation binary."""
    for binary in ("pkexec", "gksudo", "kdesudo"):
        path = shutil.which(binary)
        if path:
            return path
    return None


def purge_linux_system_deb(
    package_name: str = "smol",
    *,
    escalator: Optional[str] = None,
    timeout: int = 120,
) -> Tuple[bool, str]:
    """Purge a system-installed Debian/Ubuntu package with graphical privilege escalation.

    Returns (success, message). When escalation is unavailable or rejected, returns
    clear terminal fallback commands so the package can be purged manually.
    """
    esc = escalator or find_linux_privilege_escalator()
    terminal_hint = f"sudo apt purge -y {package_name}  (or: sudo dpkg -P {package_name})"
    if not esc:
        return False, (
            f"No graphical privilege prompt (pkexec, gksudo, or kdesudo) was found.\n"
            f"To completely remove SMOL, run this command in a terminal:\n"
            f"  {terminal_hint}"
        )

    purge_args: List[str]
    if shutil.which("apt-get"):
        purge_args = ["apt-get", "purge", "-y", package_name]
    elif shutil.which("apt"):
        purge_args = ["apt", "purge", "-y", package_name]
    else:
        purge_args = ["dpkg", "-P", package_name]

    if esc.endswith("gksudo") or esc.endswith("kdesudo"):
        cmd = [esc, "--"] + purge_args
    else:
        cmd = [esc] + purge_args

    env = dict(os.environ)
    if not env.get("DISPLAY") and not env.get("WAYLAND_DISPLAY"):
        env["DISPLAY"] = ":0"
    if "XAUTHORITY" not in env:
        candidate_xauth = Path.home() / ".Xauthority"
        if candidate_xauth.is_file():
            env["XAUTHORITY"] = str(candidate_xauth)

    try:
        proc = subprocess.run(
            cmd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
        )
        if proc.returncode == 0:
            return True, f"Successfully purged package '{package_name}' via {Path(esc).name}."

        # If apt-get failed (e.g. front-end lock), attempt direct dpkg -P fallback
        if purge_args[0] != "dpkg" and shutil.which("dpkg"):
            dpkg_args = ["dpkg", "-P", package_name]
            dpkg_cmd = [esc, "--"] + dpkg_args if (esc.endswith("gksudo") or esc.endswith("kdesudo")) else [esc] + dpkg_args
            dpkg_proc = subprocess.run(
                dpkg_cmd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=timeout,
            )
            if dpkg_proc.returncode == 0:
                return True, f"Successfully purged package '{package_name}' via {Path(esc).name} (dpkg -P)."

        err_out = (proc.stderr or proc.stdout or "").strip()
        return False, (
            f"Administrator privilege was declined or package purge failed ({Path(esc).name} returned {proc.returncode}).\n"
            f"{err_out}\n\n"
            f"To finish removing SMOL, run this command in a terminal:\n"
            f"  {terminal_hint}"
        )
    except subprocess.TimeoutExpired:
        return False, (
            f"Administrator prompt timed out after {timeout} seconds.\n"
            f"To finish removing SMOL, run this command in a terminal:\n"
            f"  {terminal_hint}"
        )
    except Exception as exc:
        return False, (
            f"Failed to launch {Path(esc).name}: {exc}\n"
            f"To finish removing SMOL, run this command in a terminal:\n"
            f"  {terminal_hint}"
        )


def mask_linux_system_desktop_entry(data_home: Optional[Path] = None) -> bool:
    """Mask system-wide desktop entry for current user per XDG spec if root uninstall isn't possible."""
    try:
        home = Path.home()
        user_apps = (data_home / "applications") if data_home is not None else (
            Path(os.environ.get("XDG_DATA_HOME") or (home / ".local" / "share")) / "applications"
        )
        user_apps.mkdir(parents=True, exist_ok=True)
        masked_desktop = user_apps / "smol.desktop"
        masked_desktop.write_text(
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=SMOL\n"
            "NoDisplay=true\n"
            "Hidden=true\n",
            encoding="utf-8",
        )
        return True
    except Exception as exc:
        logger.warning("Could not mask system desktop entry: %s", exc)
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
        plan.windows_context_menu_present = _has_windows_context_menu_entry()
        if ctx.is_frozen and ctx.install_dir is not None:
            plan.user_bundle_dirs.append(ctx.install_dir)
    else:
        xdg_config = Path(os.environ.get("XDG_CONFIG_HOME") or (home / ".config"))
        xdg_data = Path(os.environ.get("XDG_DATA_HOME") or (home / ".local" / "share"))

        # Autostart entries
        autostart_dir = xdg_config / "autostart"
        if autostart_dir.is_dir():
            try:
                for p in autostart_dir.iterdir():
                    if p.is_file() and ("smol" in p.name.lower()):
                        plan.autostart_files.append(p)
            except OSError:
                pass
        autostart_desktop = autostart_dir / "smol.desktop"
        if autostart_desktop.exists() and autostart_desktop not in plan.autostart_files:
            plan.autostart_files.append(autostart_desktop)

        # Applications menu (.desktop files) & shortcuts
        shortcut_candidates: List[Path] = [
            xdg_data / "applications" / "smol.desktop",
            xdg_data / "applications" / "smol-actions.desktop",
            xdg_data / "applications" / "smol-compress.desktop",
            home / ".local" / "bin" / "smol",
            home / "Desktop" / "smol.desktop",
            home / "Desktop" / "SMOL.desktop",
            xdg_data / "kio" / "servicemenus" / "smol-compress.desktop",
            xdg_data / "kservices5" / "ServiceMenus" / "smol-compress.desktop",
            xdg_data / "kservices6" / "ServiceMenus" / "smol-compress.desktop",
            xdg_data / "nautilus" / "scripts" / "Compress with SMOL",
            xdg_data / "nautilus" / "scripts" / "Compress to Smallest (SMOL)",
            xdg_data / "metainfo" / "smol.appdata.xml",
            xdg_data / "metainfo" / "smol.metainfo.xml",
            xdg_data / "icons" / "hicolor" / "scalable" / "apps" / "smol.svg",
            xdg_data / "pixmaps" / "smol.png",
            xdg_data / "icons" / "smol.png",
        ]

        app_dir = xdg_data / "applications"
        if app_dir.is_dir():
            try:
                for p in app_dir.iterdir():
                    if p.is_file() and "smol" in p.name.lower() and p.name.endswith(".desktop"):
                        if p not in shortcut_candidates:
                            shortcut_candidates.append(p)
            except OSError:
                pass

        metainfo_dir = xdg_data / "metainfo"
        if metainfo_dir.is_dir():
            try:
                for p in metainfo_dir.iterdir():
                    if p.is_file() and "smol" in p.name.lower():
                        if p not in shortcut_candidates:
                            shortcut_candidates.append(p)
            except OSError:
                pass

        for sz in (16, 24, 32, 48, 64, 128, 256, 512):
            shortcut_candidates.append(
                xdg_data / "icons" / "hicolor" / f"{sz}x{sz}" / "apps" / "smol.png"
            )
            shortcut_candidates.append(
                xdg_data / "icons" / f"{sz}x{sz}" / "apps" / "smol.png"
            )

        appimage_path = os.environ.get("APPIMAGE")
        if appimage_path:
            p_ai = Path(appimage_path)
            try:
                if p_ai.is_file() and str(p_ai.resolve()).startswith(str(home.resolve())):
                    if p_ai not in shortcut_candidates:
                        shortcut_candidates.append(p_ai)
            except OSError:
                pass

        for candidate in shortcut_candidates:
            if candidate.exists() or candidate.is_symlink():
                if candidate not in plan.shortcut_files:
                    plan.shortcut_files.append(candidate)

        local_bundle = xdg_data / "smol"
        if local_bundle.exists() and local_bundle not in plan.user_bundle_dirs:
            plan.user_bundle_dirs.append(local_bundle)
        if ctx.is_frozen and ctx.install_dir is not None:
            try:
                if str(ctx.install_dir.resolve()).startswith(str(home.resolve())):
                    if ctx.install_dir not in plan.user_bundle_dirs:
                        plan.user_bundle_dirs.append(ctx.install_dir)
            except OSError:
                if ctx.install_dir not in plan.user_bundle_dirs:
                    plan.user_bundle_dirs.append(ctx.install_dir)

        if ctx.is_system_deb:
            plan.manual_notes.append(
                "System package (.deb) detected. Administrator privilege will be requested to cleanly purge the package and system files."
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
        if ctx.install_dir.exists() and os.access(str(ctx.install_dir.parent), os.W_OK):
            install_str = str(ctx.install_dir)
            # Remove immediately without sleep to avoid being reaped by systemd cgroup termination
            subprocess.Popen(
                ["sh", "-c", 'rm -rf -- "$1"', "smol-uninstall", install_str],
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

    if remove_registry and plan.windows_context_menu_present:
        if _remove_windows_context_menu_entry():
            result.removed_registry_entries.append(
                r"HKCU\Software\Classes\*\shell\SMOL"
            )

    for bundle_dir in plan.user_bundle_dirs:
        # On Linux, open executables and files can be unlinked immediately in-process
        if plan.context.platform.startswith("linux"):
            _remove_path_safe(bundle_dir, result.removed_paths, result.errors)
        else:
            if plan.context.is_frozen and plan.context.install_dir == bundle_dir:
                continue
            _remove_path_safe(bundle_dir, result.removed_paths, result.errors)

    if plan.context.platform.startswith("linux"):
        xdg_data = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
        if plan.context.is_system_deb:
            deb_success, deb_msg = purge_linux_system_deb(package_name="smol")
            if deb_success:
                result.removed_paths.append(deb_msg)
                masked_entry = xdg_data / "applications" / "smol.desktop"
                if masked_entry.is_file():
                    try:
                        content = masked_entry.read_text(encoding="utf-8")
                        if "NoDisplay=true" in content:
                            masked_entry.unlink()
                            result.removed_paths.append(str(masked_entry))
                    except OSError:
                        pass
                result.manual_notes = [
                    n
                    for n in result.manual_notes
                    if not n.startswith("System package (.deb) detected")
                ]
            else:
                result.errors.append(deb_msg)
                mask_linux_system_desktop_entry(xdg_data)
        update_linux_desktop_caches(xdg_data)

    if launch_deferred_cleanup and plan.context.is_frozen:
        try:
            result.deferred_cleanup = _schedule_deferred_cleanup(plan)
        except OSError as exc:
            result.errors.append(f"Failed to schedule deferred bundle cleanup: {exc}")

    return result
