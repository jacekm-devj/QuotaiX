"""Colours and warning thresholds shared by the tray and the widget.

SPEC: green < 70%, yellow 70–90%, red > 90%.
"""

from __future__ import annotations

from dataclasses import dataclass

GREEN = "#23a55a"
YELLOW = "#e0a800"
RED = "#d83c3e"
#: Session counters (core/status.py): done recently, beside green working.
BLUE = "#4a90e2"
UNKNOWN = "#6d6f78"  # the "?" state — no data / error

WIDGET_BG = "#1f2026"
WIDGET_TEXT = "#e8e9ed"
WIDGET_SUBTEXT = "#a5a8b3"
BAR_TRACK = "#3a3c46"

#: Text colours for a light background (when the widget matches a light bar).
DARK_TEXT = "#1c1d21"
DARK_SUBTEXT = "#5a5d66"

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


def _rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#{:02x}{:02x}{:02x}".format(*(max(0, min(255, round(c))) for c in rgb))


def relative_luminance(hex_color: str) -> float:
    """Perceived brightness 0–255 (Rec. 601), for light/dark decisions."""
    r, g, b = _rgb(hex_color)
    return 0.299 * r + 0.587 * g + 0.114 * b


def mix(a: str, b: str, t: float) -> str:
    """Blend ``a`` toward ``b`` by fraction ``t`` (0 = a, 1 = b)."""
    ar, ag, ab = _rgb(a)
    br, bg, bb = _rgb(b)
    return _hex((ar + (br - ar) * t, ag + (bg - ag) * t, ab + (bb - ab) * t))


@dataclass(frozen=True)
class Palette:
    """The widget's colours resolved against a concrete background.

    When the widget adopts the taskbar's own colour it can no longer rely on
    fixed text/track shades — a light bar would swallow light text. Everything
    here is derived from ``bg`` so the widget stays legible whatever the bar is.
    """

    bg: str
    text: str
    subtext: str
    track: str


def palette_for(bg: str) -> Palette:
    """Derive a legible text/track palette for a given background colour."""
    if relative_luminance(bg) < 128:
        text, subtext = WIDGET_TEXT, WIDGET_SUBTEXT
    else:
        text, subtext = DARK_TEXT, DARK_SUBTEXT
    # A track that reads as a faint groove in the same hue as the background,
    # rather than the old fixed grey that clashed with a tinted bar.
    return Palette(bg=bg, text=text, subtext=subtext, track=mix(bg, text, 0.16))


#: Palette used before a background is resolved, and off Windows (dev).
DEFAULT_PALETTE = palette_for(WIDGET_BG)
