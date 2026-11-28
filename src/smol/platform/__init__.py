"""Platform abstraction package for SMOL."""

import sys

from smol.platform.base import PlatformCapabilities, PlatformHooksBase
from smol.platform.key_listener import KeyHoldListener
from smol.platform.linux_hooks import LinuxHooks
from smol.platform.win_hooks import WindowsHooks


def create_platform_hooks() -> PlatformHooksBase:
    """Instantiate the appropriate platform hook implementation for the current OS."""
    if sys.platform == "win32":
        return WindowsHooks()
    return LinuxHooks()


__all__ = [
    "KeyHoldListener",
    "LinuxHooks",
    "PlatformCapabilities",
    "PlatformHooksBase",
    "WindowsHooks",
    "create_platform_hooks",
]
