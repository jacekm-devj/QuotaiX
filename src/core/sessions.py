"""Reading active Claude Code sessions from sessions.json (stage 6).

The file is written by the Claude Code hooks (hooks/quotaix_hook.py); QuotaiX
only reads it. A missing file means the feature is not configured (we return
None and the widget hides the counter).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .settings import settings_dir

STALE_AFTER_H = 12


def sessions_path() -> Path:
    return settings_dir() / "sessions.json"


@dataclass(frozen=True)
class ActiveSession:
    session_id: str
    project: str
    started_at: datetime | None


def read_active_sessions(
    path: Path | None = None, now: datetime | None = None
) -> list[ActiveSession] | None:
    """Return active sessions; None when the file does not exist (hooks off)."""
    path = path or sessions_path()
    try:
        content = path.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        return None
    raw_sessions = data.get("sessions")
    if not isinstance(raw_sessions, dict):
        return None

    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=STALE_AFTER_H)
    active: list[ActiveSession] = []
    for session_id, entry in raw_sessions.items():
        if not isinstance(entry, dict):
            continue
        try:
            last = datetime.fromisoformat(entry.get("last_activity", ""))
        except ValueError:
            continue
        if last < cutoff:
            continue
        try:
            started = datetime.fromisoformat(entry.get("started_at", ""))
        except ValueError:
            started = None
        active.append(
            ActiveSession(
                session_id=session_id,
                project=str(entry.get("project", "")),
                started_at=started,
            )
        )
    return active
