"""Windows-specific hook implementations.

Handles Win32 cursor tracking, mouse button and modifier key state queries,
DPI awareness across Windows 7/8/10/11, and UIPI elevation awareness.
"""

import ctypes
from ctypes import wintypes
import logging
import sys
from typing import Dict, Optional, Tuple

from smol.platform.base import PlatformCapabilities, PlatformHooksBase

logger = logging.getLogger(__name__)


class WindowsHooks(PlatformHooksBase):
    """Windows-specific implementation using ctypes and Win32 APIs."""

    _VK_MAP: Dict[str, Tuple[int, ...]] = {
        "ctrl": (0x11, 0xA2, 0xA3),
        "ctrl_l": (0xA2,),
        "ctrl_r": (0xA3,),
        "alt": (0x12, 0xA4, 0xA5),
        "alt_l": (0xA4,),
        "alt_r": (0xA5,),
        "alt_gr": (0xA5,),
        "shift": (0x10, 0xA0, 0xA1),
        "shift_l": (0xA0,),
        "shift_r": (0xA1,),
        "super": (0x5B, 0x5C),
        "super_l": (0x5B,),
        "super_r": (0x5C,),
        "cmd": (0x5B, 0x5C),
        "cmd_l": (0x5B,),
        "cmd_r": (0x5C,),
        "caps_lock": (0x14,),
        "tab": (0x09,),
        "space": (0x20,),
        "esc": (0x1B,),
        "enter": (0x0D,),
    }

    def configure_dpi_awareness(self) -> None:
        """Enable crisp HiDPI scaling on Windows 7 through Windows 11."""
        if sys.platform != "win32":
            return
        try:
            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            # Windows 10 1703+: DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 (-4)
            if hasattr(user32, "SetProcessDpiAwarenessContext"):
                if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
                    return
        except Exception as exc:
            logger.debug("SetProcessDpiAwarenessContext unavailable: %s", exc)

        try:
            shcore = ctypes.windll.shcore  # type: ignore[attr-defined]
            # Windows 8.1+: PROCESS_PER_MONITOR_DPI_AWARE (2)
            shcore.SetProcessDpiAwareness(2)
            return
        except Exception as exc:
            logger.debug("SetProcessDpiAwareness unavailable: %s", exc)

        try:
            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            # Windows 7 fallback
            user32.SetProcessDPIAware()
        except Exception as exc:
            logger.debug("SetProcessDPIAware fallback failed: %s", exc)

    def get_cursor_position(self) -> Tuple[int, int]:
        """Fetch cursor position via Win32 GetCursorPos (with QCursor fallback)."""
        if sys.platform == "win32":
            try:
                point = wintypes.POINT()
                if ctypes.windll.user32.GetCursorPos(ctypes.byref(point)):  # type: ignore[attr-defined]
                    return int(point.x), int(point.y)
            except Exception as exc:
                logger.debug("Win32 GetCursorPos failed: %s", exc)

        try:
            from PyQt5.QtGui import QCursor

            pos = QCursor.pos()
            return int(pos.x()), int(pos.y())
        except Exception:
            return (0, 0)

    def is_left_mouse_pressed(self) -> bool:
        """Check Win32 primary mouse button async state (respecting swapped buttons)."""
        if sys.platform == "win32":
            try:
                user32 = ctypes.windll.user32  # type: ignore[attr-defined]
                # SM_SWAPBUTTON (23): non-zero if left and right mouse buttons are swapped
                swapped = bool(user32.GetSystemMetrics(23))
                vk = 0x02 if swapped else 0x01
                state = user32.GetAsyncKeyState(vk)
                return bool(state & 0x8000)
            except Exception as exc:
                logger.debug("Win32 GetAsyncKeyState mouse check failed: %s", exc)

        try:
            from PyQt5.QtCore import Qt
            from PyQt5.QtWidgets import QApplication

            return bool(QApplication.mouseButtons() & Qt.LeftButton)
        except Exception:
            return False

    def is_key_pressed(self, key_token: str) -> Optional[bool]:
        """Check Win32 GetAsyncKeyState for normalized trigger key token."""
        if sys.platform != "win32":
            return None
        token = str(key_token or "").strip().lower()
        if not token:
            return None

        vks: Optional[Tuple[int, ...]] = self._VK_MAP.get(token)
        if vks is None:
            if token.startswith("f") and token[1:].isdigit():
                fn_num = int(token[1:])
                if 1 <= fn_num <= 24:
                    vks = (0x70 + fn_num - 1,)
            elif len(token) == 1 and token.isalnum():
                vks = (ord(token.upper()),)

        if not vks:
            return None

        try:
            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            return any(bool(user32.GetAsyncKeyState(vk) & 0x8000) for vk in vks)
        except Exception as exc:
            logger.debug("Win32 GetAsyncKeyState failed for '%s': %s", token, exc)
            return None

    def is_wayland(self) -> bool:
        """Never Wayland on Windows."""
        return False

    def get_capabilities(self) -> PlatformCapabilities:
        """Return Windows capability diagnostics including UIPI elevation guidance."""
        return PlatformCapabilities(
            platform_name="Windows",
            is_wayland=False,
            global_hooks_supported=True,
            transparency_supported=True,
            status_summary="Windows global shortcut & floating donut ready",
            detail_note=(
                "Note: Windows blocks drag-and-drop and low-level hooks from elevated "
                "(Run as Administrator) windows into standard apps. Use Summon Donut or "
                "Choose Files… if dragging from an admin window."
            ),
        )
