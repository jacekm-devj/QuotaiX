"""Kolory i progi ostrzegawcze wspólne dla tray i widgetu.

SPEC: zielony < 70%, żółty 70–90%, czerwony > 90%.
"""

from __future__ import annotations

GREEN = "#23a55a"
YELLOW = "#e0a800"
RED = "#d83c3e"
UNKNOWN = "#6d6f78"  # stan "?" — brak danych / błąd

WIDGET_BG = "#1f2026"
WIDGET_TEXT = "#e8e9ed"
WIDGET_SUBTEXT = "#a5a8b3"
BAR_TRACK = "#3a3c46"

YELLOW_THRESHOLD = 70.0
RED_THRESHOLD = 90.0


def status_color(percent: float | None) -> str:
    """Kolor ostrzegawczy dla procentu zużycia okna."""
    if percent is None:
        return UNKNOWN
    if percent > RED_THRESHOLD:
        return RED
    if percent >= YELLOW_THRESHOLD:
        return YELLOW
    return GREEN
