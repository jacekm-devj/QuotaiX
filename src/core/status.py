"""Session status summary from a file another tool writes (setting ``status_file``).

QuotaiX can only count sessions (core/sessions.py); it cannot tell whether one
is waiting for you. A session dashboard that already knows does: it writes a
small summary and QuotaiX shows three counters from it — waiting for you,
working, done recently — instead of ⚡n. QuotaiX only reads the file::

    {
      "version": 1,
      "updated_at": "2026-12-23T10:00:00.000+01:00",
      "waiting": [{"name": "Fix login", "project": "app", "detail": "Which variant?"}],
      "working": [{"name": "Refactor", "project": "api", "detail": ""}],
      "done":    [{"name": "Docs", "project": "web", "detail": ""}]
    }

The writer decides what each list means (e.g. when a finished session stops
counting as done). ``updated_at`` older than STALE_AFTER_S means the writer
is no longer running: the widget then shows the badges faint, with a dash.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

STALE_AFTER_S = 60

#: .NET writes seven fractional digits; Python before 3.11 accepted only six.
_FRACTION = re.compile(r"(\.\d{6})\d+")


@dataclass(frozen=True)
class StatusItem:
    name: str
    project: str
    detail: str


@dataclass(frozen=True)
class SessionStatus:
    waiting: tuple[StatusItem, ...]
    working: tuple[StatusItem, ...]
    done: tuple[StatusItem, ...]
    #: False: status_file is set but missing or stale — the writer is not
    #: running. The widget then shows faint dashes rather than falling back to
    #: ⚡n, so a dead dashboard is visible instead of silently looking calm.
    available: bool = True


#: What the app passes while status_file is set but gives no fresh summary.
UNAVAILABLE = SessionStatus((), (), (), available=False)


def resolve_path(raw: str) -> Path:
    """Settings path with ``%TEMP%``/``$HOME``-style variables and ``~`` expanded."""
    return Path(os.path.expandvars(os.path.expanduser(raw)))


def _items(raw: object) -> tuple[StatusItem, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(
        StatusItem(
            name=str(entry.get("name") or ""),
            project=str(entry.get("project") or ""),
            detail=str(entry.get("detail") or ""),
        )
        for entry in raw
        if isinstance(entry, dict)
    )


def read_status(path: Path, now: datetime | None = None) -> SessionStatus | None:
    """The summary, or None when the file is missing, malformed or stale."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        updated = datetime.fromisoformat(_FRACTION.sub(r"\1", str(data["updated_at"])))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(data, dict) or updated.tzinfo is None:
        return None
    now = now or datetime.now(timezone.utc)
    if now - updated > timedelta(seconds=STALE_AFTER_S):
        return None
    return SessionStatus(
        waiting=_items(data.get("waiting")),
        working=_items(data.get("working")),
        done=_items(data.get("done")),
    )
