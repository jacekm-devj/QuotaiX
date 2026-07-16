"""Hook Claude Code -> %APPDATA%/QuotaiX/sessions.json.

Samodzielny skrypt (wyłącznie stdlib) wywoływany przez hooki Claude Code
(SessionStart / SessionEnd / Stop / Notification). Czyta JSON zdarzenia ze
stdin i aktualizuje listę aktywnych sesji, którą QuotaiX pokazuje na
widgecie (⚡n). Instalacja: patrz hooks/README.md.

Format sessions.json:
    {"sessions": {"<session_id>": {
        "project": "<cwd sesji>",
        "started_at": "<iso8601 utc>",
        "last_activity": "<iso8601 utc>"}}}

Zasady:
* SessionStart  -> dopisz sesję,
* SessionEnd    -> usuń sesję,
* Stop / Notification / inne -> odśwież last_activity (sesja żyje),
* wpisy bez aktywności dłużej niż STALE_AFTER_H godzin są usuwane
  (zabezpieczenie po ubitym procesie, który nie wysłał SessionEnd).

Skrypt nigdy nie podnosi wyjątku do Claude Code (exit 0 zawsze) — awaria
licznika sesji nie może przeszkadzać w pracy CLI.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

STALE_AFTER_H = 12


def sessions_path() -> Path:
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
        return base / "QuotaiX" / "sessions.json"
    return Path.home() / ".config" / "QuotaiX" / "sessions.json"


def load_sessions(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    sessions = data.get("sessions")
    return sessions if isinstance(sessions, dict) else {}


def save_sessions(path: Path, sessions: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps({"sessions": sessions}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    tmp.replace(path)


def prune_stale(sessions: dict, now: datetime) -> dict:
    cutoff = now - timedelta(hours=STALE_AFTER_H)
    kept = {}
    for session_id, entry in sessions.items():
        if not isinstance(entry, dict):
            continue
        try:
            last = datetime.fromisoformat(entry.get("last_activity", ""))
        except ValueError:
            continue
        if last >= cutoff:
            kept[session_id] = entry
    return kept


def apply_event(sessions: dict, event: dict, now: datetime) -> dict:
    session_id = event.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        return sessions
    event_name = event.get("hook_event_name", "")
    now_iso = now.isoformat()

    if event_name == "SessionEnd":
        sessions.pop(session_id, None)
    elif event_name == "SessionStart":
        sessions[session_id] = {
            "project": event.get("cwd", ""),
            "started_at": now_iso,
            "last_activity": now_iso,
        }
    else:  # Stop, Notification, inne — sesja wciąż żyje
        entry = sessions.get(session_id)
        if isinstance(entry, dict):
            entry["last_activity"] = now_iso
        else:
            sessions[session_id] = {
                "project": event.get("cwd", ""),
                "started_at": now_iso,
                "last_activity": now_iso,
            }
    return sessions


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except (json.JSONDecodeError, OSError):
        return 0
    if not isinstance(event, dict):
        return 0
    try:
        now = datetime.now(timezone.utc)
        path = sessions_path()
        sessions = prune_stale(load_sessions(path), now)
        sessions = apply_event(sessions, event, now)
        save_sessions(path, sessions)
    except Exception:  # noqa: BLE001 - hook nie może zepsuć pracy CLI
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
