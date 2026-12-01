"""Cross-platform login autostart helpers for SMOL (Linux XDG & Windows Run)."""

import os
from pathlib import Path
import sys
from typing import Optional


def _resolve_launch_command() -> str:
    """Resolve the safest executable/command line for launching SMOL at login."""
    if getattr(sys, "frozen", False):
        exe = str(Path(sys.executable).resolve())
        return f'"{exe}"' if " " in exe else exe
    repo_root = Path(__file__).resolve().parents[3]
    run_sh = repo_root / "run_smol.sh"
    if sys.platform != "win32" and run_sh.is_file():
        return str(run_sh)
    exe = str(Path(sys.executable).resolve())
    return f'"{exe}" -m smol.main'


def get_linux_autostart_path(config_home: Optional[Path] = None) -> Path:
    """Return the XDG autostart .desktop file path for SMOL."""
    base = (
        Path(config_home)
        if config_home is not None
        else Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    )
    return base / "autostart" / "smol.desktop"


def is_autostart_enabled(config_home: Optional[Path] = None) -> bool:
    """Return True if SMOL login autostart is currently configured."""
    if sys.platform == "win32":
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
        except Exception:
            return False

    return get_linux_autostart_path(config_home).is_file()


def set_autostart_enabled(enabled: bool, config_home: Optional[Path] = None) -> bool:
    """Enable or disable SMOL login autostart safely on Linux or Windows."""
    if sys.platform == "win32":
        try:
            import winreg  # type: ignore

            subkey = r"Software\Microsoft\Windows\CurrentVersion\Run"
            if enabled:
                with winreg.CreateKey(winreg.HKEY_CURRENT_USER, subkey) as key:
                    winreg.SetValueEx(key, "SMOL", 0, winreg.REG_SZ, _resolve_launch_command())
            else:
                with winreg.OpenKey(
                    winreg.HKEY_CURRENT_USER,
                    subkey,
                    0,
                    winreg.KEY_SET_VALUE,
                ) as key:
                    try:
                        winreg.DeleteValue(key, "SMOL")
                    except FileNotFoundError:
                        pass
            return True
        except Exception:
            return False

    desktop_path = get_linux_autostart_path(config_home)
    try:
        if enabled:
            desktop_path.parent.mkdir(parents=True, exist_ok=True)
            cmd = _resolve_launch_command()
            desktop_path.write_text(
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Name=SMOL\n"
                "Comment=Hold. Drag. Drop. SMOL.\n"
                f"Exec={cmd}\n"
                "Icon=smol\n"
                "Terminal=false\n"
                "X-GNOME-Autostart-enabled=true\n",
                encoding="utf-8",
            )
        else:
            if desktop_path.exists():
                desktop_path.unlink()
        return True
    except OSError:
        return False
