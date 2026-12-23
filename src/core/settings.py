"""Application settings — %APPDATA%/QuotaiX/settings.json.

On systems other than Windows (dev/tests) ``~/.config/QuotaiX/settings.json``
is used instead.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

MIN_REFRESH_INTERVAL_S = 10


def settings_dir() -> Path:
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
        return base / "QuotaiX"
    return Path.home() / ".config" / "QuotaiX"


def settings_path() -> Path:
    return settings_dir() / "settings.json"


@dataclass
class Settings:
    """All persisted settings. Add new fields with a default value —
    load() ignores unknown keys and fills in missing ones, so a file from an
    older version always loads."""

    refresh_interval_s: int = 60
    claude_enabled: bool = True
    codex_enabled: bool = True
    # Off by default: unlike the two above it is not what most users run,
    # and an enabled provider without a signed-in CLI shows "sign in".
    antigravity_enabled: bool = False
    autostart: bool = False
    widget_visible: bool = True
    # Widget position (px, virtual desktop coordinates); None = auto.
    widget_x: int | None = None
    widget_y: int | None = None
    # Manual nudge (px) applied to the AUTO position, e.g. to clear a custom
    # tray tool sitting by the clock. Negative x = left, negative y = up. Rides
    # along with auto-anchoring, so it survives resolution and size changes.
    # Ignored once the widget has been dragged (widget_x/widget_y then pin an
    # absolute spot instead).
    widget_offset_x: int = 0
    widget_offset_y: int = 0
    # Monitor index used for the widget's auto position (0 = primary).
    monitor_index: int = 0
    # Experimental: embed the widget in Shell_TrayWnd via SetParent
    # (Win10; on Win11 leave False = overlay). See SPEC stage 3.
    attach_to_taskbar: bool = False
    # Show the number of active Claude Code sessions (stage 6).
    show_sessions: bool = True
    # Session summary another tool writes (format: core/status.py), e.g.
    # "%TEMP%/claude-dashboard/panel-summary.json". While it is fresh the
    # widget shows waiting / working / done counters instead of ⚡n.
    status_file: str | None = None
    # Command line run when the counters are clicked, e.g. one that opens the
    # dashboard which writes status_file. None = the click opens the popup.
    status_command: str | None = None
    # Presentation mode for the taskbar widget ("default", "slim", ...).
    # Unknown values fall back to the default look, so a mode this build does
    # not know still loads.
    display_mode: str = "default"
    # Widget background. None = sample the taskbar and match it automatically;
    # a hex string like "#182431" pins an explicit colour instead.
    widget_bg: str | None = None
    # Further Claude subscriptions, each in its own CLI config dir, e.g.
    # [{"label": "Work", "config_dir": "C:/Users/me/.claude-work"}].
    # Format and optional keys: core/accounts.py.
    claude_accounts: list[dict[str, Any]] = field(default_factory=list)

    def clamped_interval(self) -> int:
        return max(MIN_REFRESH_INTERVAL_S, int(self.refresh_interval_s))


def load(path: Path | None = None) -> Settings:
    """Load settings; return defaults when the file is missing or corrupt."""
    path = path or settings_path()
    try:
        raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return Settings()
    known = {f.name for f in fields(Settings)}
    kwargs = {k: v for k, v in raw.items() if k in known}
    try:
        return Settings(**kwargs)
    except TypeError:
        log.warning("settings.json has invalid types — using defaults")
        return Settings()


def save(settings: Settings, path: Path | None = None) -> None:
    """Write atomically (tmp + replace) so a crash cannot leave an empty file."""
    path = path or settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(asdict(settings), indent=2, ensure_ascii=False), encoding="utf-8"
    )
    tmp.replace(path)
