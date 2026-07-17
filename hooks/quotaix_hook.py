"""Claude Code hook -> %APPDATA%/QuotaiX/sessions.json.

A standalone script (stdlib only) invoked by the Claude Code hooks
(SessionStart / SessionEnd / Stop / Notification). It reads the event JSON
from stdin and updates the list of active sessions that QuotaiX shows on the
widget (⚡n). Installation: see hooks/README.md.

sessions.json format:
    {"sessions": {"<session_id>": {
        "project": "<session cwd>",
        "started_at": "<iso8601 utc>",
        "last_activity": "<iso8601 utc>"}}}

Rules:
* SessionStart  -> add the session,
* SessionEnd    -> remove the session,
* Stop / Notification / other -> refresh last_activity (the session is alive),
* entries with no activity for more than STALE_AFTER_H hours are removed
  (a safeguard after a killed process that never sent SessionEnd).

The script never raises an exception to Claude Code (always exit 0) — a
failure of the session counter must not get in the way of the CLI.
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
    else:  # Stop, Notification, other — the session is still alive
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
    except Exception:  # noqa: BLE001 - the hook must not break the CLI
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
