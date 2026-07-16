"""Ustawienia aplikacji — %APPDATA%/QuotaiX/settings.json.

Na systemach innych niż Windows (dev/testy) używany jest
``~/.config/QuotaiX/settings.json``.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import asdict, dataclass, fields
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
    """Wszystkie trwałe ustawienia. Nowe pola dodawaj z wartością domyślną —
    load() ignoruje nieznane klucze i uzupełnia brakujące, więc plik ze
    starszej wersji zawsze się wczyta."""

    refresh_interval_s: int = 60
    claude_enabled: bool = True
    codex_enabled: bool = True
    autostart: bool = False
    widget_visible: bool = True
    # Pozycja widgetu (px, współrzędne wirtualnego pulpitu); None = auto.
    widget_x: int | None = None
    widget_y: int | None = None
    # Indeks monitora dla auto-pozycji widgetu (0 = główny).
    monitor_index: int = 0
    # Eksperymentalnie: osadź widget w Shell_TrayWnd przez SetParent
    # (Win10; na Win11 zostaw False = overlay). Patrz SPEC etap 3.
    attach_to_taskbar: bool = False
    # Pokazuj liczbę aktywnych sesji Claude Code (etap 6).
    show_sessions: bool = True

    def clamped_interval(self) -> int:
        return max(MIN_REFRESH_INTERVAL_S, int(self.refresh_interval_s))


def load(path: Path | None = None) -> Settings:
    """Wczytuje ustawienia; przy braku/uszkodzeniu pliku zwraca domyślne."""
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
        log.warning("settings.json ma nieprawidłowe typy — używam domyślnych")
        return Settings()


def save(settings: Settings, path: Path | None = None) -> None:
    """Zapis atomowy (tmp + replace), żeby crash nie zostawił pustego pliku."""
    path = path or settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(asdict(settings), indent=2, ensure_ascii=False), encoding="utf-8"
    )
    tmp.replace(path)
