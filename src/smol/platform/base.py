"""Base classes and interfaces for OS-specific hooks and desktop integration."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional, Tuple


@dataclass
class PlatformCapabilities:
    """Describes OS-level hook, drag-and-drop, and overlay capabilities."""

    platform_name: str
    is_wayland: bool = False
    global_hooks_supported: bool = True
    transparency_supported: bool = True
    status_summary: str = "Global hotkey & floating donut ready"
    detail_note: str = ""


class PlatformHooksBase(ABC):
    """Abstract base class defining platform-specific capabilities."""

    @abstractmethod
    def get_cursor_position(self) -> Tuple[int, int]:
        """Return the current screen coordinates of the mouse cursor."""

    @abstractmethod
    def is_wayland(self) -> bool:
        """Check if running under a Wayland display server."""

    @abstractmethod
    def is_left_mouse_pressed(self) -> bool:
        """Return True if the primary mouse button is currently pressed."""

    def is_key_pressed(self, key_token: str) -> Optional[bool]:
        """Return True/False if OS state for key_token can be queried, else None."""
        return None

    def configure_dpi_awareness(self) -> None:
        """Configure OS DPI awareness before UI initialization if applicable."""
        return None

    def configure_native_dialogs(self) -> None:
        """Configure native OS file/folder dialog integration before QApplication creation."""
        return None

    @abstractmethod
    def get_capabilities(self) -> PlatformCapabilities:
        """Return platform capability diagnostics and plain-language notes."""
