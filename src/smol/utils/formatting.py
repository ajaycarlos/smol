"""Human-readable formatting utilities for byte sizes, savings, and durations."""

from typing import Tuple


def format_bytes(byte_count: int) -> str:
    """Convert an integer byte count into a human-readable decimal SI size string."""
    size = max(0, int(byte_count))
    units = ("B", "KB", "MB", "GB")
    value = float(size)
    for unit in units:
        if value < 1000.0 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1000.0
    return f"{size} B"


def format_reduction(original_bytes: int, final_bytes: int) -> Tuple[int, float, str]:
    """Return (saved_bytes, percentage_saved, formatted_badge)."""
    if original_bytes <= 0:
        return 0, 0.0, "0%"
    saved = original_bytes - final_bytes
    pct = (saved / float(original_bytes)) * 100.0
    if saved > 0:
        return saved, pct, f"-{pct:.1f}%"
    if saved == 0:
        return 0, 0.0, "0%"
    return saved, pct, f"+{abs(pct):.1f}%"


def format_percent(pct: float) -> str:
    """Format percentage value cleanly."""
    return f"{max(0.0, float(pct)):.1f}%"


def format_duration_ms(elapsed_ms: int) -> str:
    """Format elapsed milliseconds cleanly."""
    if elapsed_ms < 1000:
        return f"{max(0, int(elapsed_ms))} ms"
    return f"{elapsed_ms / 1000.0:.2f} s"
