"""Linux-specific hook implementations.

Handles X11 pointer/button/modifier queries via python-xlib with thread safety,
Qt fallback, and clear Wayland detection + diagnostics.
"""

import logging
import os
from pathlib import Path
import threading
from typing import Any, Dict, Optional, Tuple

from smol.platform.base import PlatformCapabilities, PlatformHooksBase
from smol.utils.env_check import format_import_diagnostics

logger = logging.getLogger(__name__)


class LinuxHooks(PlatformHooksBase):
    """Linux-specific hooks supporting X11 and Wayland awareness."""

    _KEYSYM_NAMES: Dict[str, Tuple[str, ...]] = {
        "ctrl": ("Control_L", "Control_R"),
        "ctrl_l": ("Control_L",),
        "ctrl_r": ("Control_R",),
        "shift": ("Shift_L", "Shift_R"),
        "shift_l": ("Shift_L",),
        "shift_r": ("Shift_R",),
        "alt": ("Alt_L", "Alt_R", "ISO_Level3_Shift", "Mode_switch"),
        "alt_l": ("Alt_L",),
        "alt_r": ("Alt_R",),
        "alt_gr": ("ISO_Level3_Shift", "Mode_switch"),
        "super": ("Super_L", "Super_R"),
        "super_l": ("Super_L",),
        "super_r": ("Super_R",),
        "cmd": ("Super_L", "Super_R"),
        "cmd_l": ("Super_L",),
        "cmd_r": ("Super_R",),
        "caps_lock": ("Caps_Lock",),
        "tab": ("Tab",),
        "space": ("space",),
        "esc": ("Escape",),
        "enter": ("Return", "KP_Enter"),
    }

    _MASK_MAP: Dict[str, int] = {
        "shift": 1 << 0,   # ShiftMask
        "ctrl": 1 << 2,    # ControlMask
        "alt": 1 << 3,     # Mod1Mask
        "super": 1 << 6,   # Mod4Mask
    }

    def __init__(self) -> None:
        self._x_display: Optional[Any] = None
        self._x_failed = False
        self._x_lock = threading.Lock()
        self._x_error_logged = False

    @staticmethod
    def _resolve_qt_platformthemes_dir() -> Optional[Path]:
        """Return Qt5's bundled platformthemes plugin directory if present."""
        try:
            from PyQt5.QtCore import QLibraryInfo

            plugins_path = QLibraryInfo.location(QLibraryInfo.PluginsPath)
            if plugins_path:
                candidate = Path(plugins_path) / "platformthemes"
                if candidate.is_dir():
                    return candidate
        except Exception:
            pass
        try:
            import PyQt5

            candidate = Path(PyQt5.__file__).resolve().parent / "Qt5" / "plugins" / "platformthemes"
            if candidate.is_dir():
                return candidate
        except Exception:
            pass
        return None

    def configure_native_dialogs(self) -> None:
        """Ensure PyQt5 uses xdg-desktop-portal for native OS file dialogs on Linux.

        PyQt5 wheels and PyInstaller bundles ship ``libqxdgdesktopportal.so``
        without ``libqgtk3.so``. When ``QT_QPA_PLATFORMTHEME`` is unset (common on
        GNOME, Cinnamon, MATE, XFCE) or points to a theme plugin missing from the
        bundle, Qt5 falls back to ``QGenericUnixTheme`` and renders Qt's built-in
        non-native ``Look in:`` widget instead of the OS file chooser.
        """
        qt_platform = os.environ.get("QT_QPA_PLATFORM", "").strip().lower()
        if qt_platform in ("offscreen", "minimal", "minimalegl"):
            return

        if not (os.environ.get("DBUS_SESSION_BUS_ADDRESS") or os.environ.get("XDG_RUNTIME_DIR")):
            return

        themes_dir = self._resolve_qt_platformthemes_dir()
        if themes_dir is None:
            return

        portal_plugin = themes_dir / "libqxdgdesktopportal.so"
        if not portal_plugin.is_file():
            return

        current_theme = os.environ.get("QT_QPA_PLATFORMTHEME", "").strip()
        if current_theme:
            theme_key = current_theme.lower()
            has_theme_plugin = any(
                (themes_dir / fname).is_file()
                for fname in (f"libq{theme_key}.so", f"lib{theme_key}.so")
            )
            if has_theme_plugin:
                return

        os.environ["QT_QPA_PLATFORMTHEME"] = "xdgdesktopportal"
        os.environ.setdefault("GTK_USE_PORTAL", "1")

    def _get_x_display_locked(self) -> Optional[Any]:
        if self._x_failed or self.is_wayland():
            return None
        if self._x_display is not None:
            return self._x_display
        if not os.environ.get("DISPLAY"):
            self._x_failed = True
            return None
        try:
            from Xlib import display as xdisplay  # type: ignore

            self._x_display = xdisplay.Display()
            return self._x_display
        except Exception as exc:
            self._x_failed = True
            if not self._x_error_logged:
                if isinstance(exc, ModuleNotFoundError):
                    logger.warning(
                        "X11 pointer/key queries unavailable: %s",
                        format_import_diagnostics("Xlib", exc=exc),
                    )
                else:
                    logger.warning("Failed to open X11 display for pointer/key queries: %s", exc)
                self._x_error_logged = True
            return None

    def reset_x11_state(self) -> None:
        """Clear cached X11 display/error state so hooks can retry cleanly."""
        with self._x_lock:
            self._reset_x_display_locked()
            self._x_failed = False
            self._x_error_logged = False

    def _reset_x_display_locked(self) -> None:
        if self._x_display is not None:
            try:
                self._x_display.close()
            except Exception:
                pass
            self._x_display = None

    def get_cursor_position(self) -> Tuple[int, int]:
        """Fetch cursor position using X11 query_pointer or QCursor fallback."""
        with self._x_lock:
            disp = self._get_x_display_locked()
            if disp is not None:
                try:
                    root = disp.screen().root
                    pointer = root.query_pointer()
                    return int(pointer.root_x), int(pointer.root_y)
                except Exception as exc:
                    logger.debug("X11 query_pointer cursor lookup failed, resetting display: %s", exc)
                    self._reset_x_display_locked()

        try:
            from PyQt5.QtGui import QCursor

            pos = QCursor.pos()
            return int(pos.x()), int(pos.y())
        except Exception:
            return (0, 0)

    def is_left_mouse_pressed(self) -> bool:
        """Check X11 pointer Button1Mask or Qt mouseButtons fallback."""
        with self._x_lock:
            disp = self._get_x_display_locked()
            if disp is not None:
                try:
                    root = disp.screen().root
                    pointer = root.query_pointer()
                    # Button1Mask is 1 << 8 (256) in X11
                    return bool(pointer.mask & 256)
                except Exception as exc:
                    logger.debug("X11 query_pointer button lookup failed, resetting display: %s", exc)
                    self._reset_x_display_locked()

        try:
            from PyQt5.QtCore import Qt
            from PyQt5.QtWidgets import QApplication

            return bool(QApplication.mouseButtons() & Qt.LeftButton)
        except Exception:
            return False

    def is_key_pressed(self, key_token: str) -> Optional[bool]:
        """Query X11 keymap / modifier mask for the given normalized trigger key token."""
        token = str(key_token or "").strip().lower()
        if not token or self.is_wayland():
            return None

        with self._x_lock:
            disp = self._get_x_display_locked()
            if disp is None:
                return None

            try:
                import Xlib.XK  # type: ignore

                # Fast check via modifier mask for generic modifier families
                if token in self._MASK_MAP:
                    pointer = disp.screen().root.query_pointer()
                    if pointer.mask & self._MASK_MAP[token]:
                        return True
                    # For Alt, also allow AltGr/Mode_switch/ISO_Level3_Shift via keymap below
                    if token != "alt":
                        return False

                symbols = self._KEYSYM_NAMES.get(token)
                if symbols is None:
                    # Try direct keysym lookup for function keys / letters (e.g. f8 -> F8)
                    if token.startswith("f") and token[1:].isdigit():
                        symbols = (f"F{token[1:]}",)
                    elif len(token) == 1:
                        symbols = (token.lower(), token.upper())
                    else:
                        symbols = (token,)

                keymap = disp.query_keymap()
                matched_any_keycode = False
                for sym_name in symbols:
                    keysym = Xlib.XK.string_to_keysym(sym_name)
                    if not keysym:
                        continue
                    keycode = disp.keysym_to_keycode(keysym)
                    if keycode <= 0:
                        continue
                    matched_any_keycode = True
                    byte_idx = keycode // 8
                    bit_mask = 1 << (keycode % 8)
                    if byte_idx < len(keymap) and (keymap[byte_idx] & bit_mask):
                        return True
                return False if matched_any_keycode else None
            except Exception as exc:
                logger.debug("X11 keymap query failed for '%s': %s", token, exc)
                self._reset_x_display_locked()
                return None

    def is_wayland(self) -> bool:
        """Check XDG_SESSION_TYPE, WAYLAND_DISPLAY, or QT_QPA_PLATFORM for Wayland."""
        session = os.environ.get("XDG_SESSION_TYPE", "").lower()
        qt_platform = os.environ.get("QT_QPA_PLATFORM", "").lower()
        return (
            session == "wayland"
            or bool(os.environ.get("WAYLAND_DISPLAY"))
            or qt_platform.startswith("wayland")
        )

    def get_capabilities(self) -> PlatformCapabilities:
        """Diagnose X11 vs Wayland capabilities cleanly."""
        if self.is_wayland():
            logger.info(
                "Wayland session detected (XDG_SESSION_TYPE=%r, WAYLAND_DISPLAY=%r): "
                "global keyboard/mouse hooks are restricted by compositor security.",
                os.environ.get("XDG_SESSION_TYPE", ""),
                os.environ.get("WAYLAND_DISPLAY", ""),
            )
            return PlatformCapabilities(
                platform_name="Linux (Wayland)",
                is_wayland=True,
                global_hooks_supported=False,
                transparency_supported=True,
                status_summary="Wayland session detected — global key hooks limited",
                detail_note=(
                    "Wayland restricts background apps from capturing global keys or moving "
                    "floating overlays freely. Use the main window drop zone, file picker, "
                    "or Summon Donut (Ctrl+Shift+S) inside SMOL."
                ),
            )

        if not os.environ.get("DISPLAY"):
            logger.info("No X11 DISPLAY environment variable set; global hooks unavailable.")
            return PlatformCapabilities(
                platform_name="Linux (Headless)",
                is_wayland=False,
                global_hooks_supported=False,
                transparency_supported=False,
                status_summary="No X11 DISPLAY detected",
                detail_note="Global keyboard hooks require an active X11 desktop session.",
            )

        with self._x_lock:
            disp = self._get_x_display_locked()
            has_record = False
            if disp is not None:
                try:
                    has_record = bool(disp.has_extension("RECORD"))
                except Exception:
                    has_record = False

        if disp is not None and not has_record:
            logger.warning(
                "X11 server on DISPLAY=%r does not advertise the RECORD extension; "
                "global pynput hooks may be restricted.",
                os.environ.get("DISPLAY", ""),
            )

        return PlatformCapabilities(
            platform_name="Linux (X11)",
            is_wayland=False,
            global_hooks_supported=True,
            transparency_supported=True,
            status_summary="X11 global shortcut & floating donut ready",
            detail_note=(
                "Tip: Hold your activation key, drag file(s) from your file manager, "
                "and drop them onto the floating donut."
            ),
        )
