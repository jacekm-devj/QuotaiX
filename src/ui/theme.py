"""Colours and warning thresholds shared by the tray and the widget.

SPEC: green < 70%, yellow 70–90%, red > 90%.
"""

from __future__ import annotations

GREEN = "#23a55a"
YELLOW = "#e0a800"
RED = "#d83c3e"
UNKNOWN = "#6d6f78"  # the "?" state — no data / error

WIDGET_BG = "#1f2026"
WIDGET_TEXT = "#e8e9ed"
WIDGET_SUBTEXT = "#a5a8b3"
BAR_TRACK = "#3a3c46"

YELLOW_THRESHOLD = 70.0
RED_THRESHOLD = 90.0


def status_color(percent: float | None) -> str:
    """Return the warning colour for a window usage percentage."""
    if percent is None:
        return UNKNOWN
    if percent > RED_THRESHOLD:
        return RED
    if percent >= YELLOW_THRESHOLD:
        return YELLOW
    return GREEN
