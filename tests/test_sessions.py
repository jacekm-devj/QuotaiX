"""Tests of the session hook (hooks/quotaix_hook.py) and reader (core/sessions.py)."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.core.sessions import read_active_sessions

HOOK_PATH = Path(__file__).parent.parent / "hooks" / "quotaix_hook.py"

spec = importlib.util.spec_from_file_location("quotaix_hook", HOOK_PATH)
assert spec is not None and spec.loader is not None
hook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hook)

NOW = datetime(2026, 7, 16, 12, 0, tzinfo=timezone.utc)


class TestApplyEvent:
    def test_session_start_adds_entry(self) -> None:
        sessions = hook.apply_event(
            {},
            {"hook_event_name": "SessionStart", "session_id": "s1", "cwd": "/repo"},
            NOW,
        )
        assert sessions["s1"]["project"] == "/repo"
        assert sessions["s1"]["started_at"] == NOW.isoformat()

    def test_session_end_removes_entry(self) -> None:
        sessions = {"s1": {"project": "/repo", "last_activity": NOW.isoformat()}}
        sessions = hook.apply_event(
            sessions, {"hook_event_name": "SessionEnd", "session_id": "s1"}, NOW
        )
        assert sessions == {}

    def test_stop_updates_activity(self) -> None:
        old = (NOW - timedelta(hours=1)).isoformat()
        sessions = {
            "s1": {"project": "/repo", "started_at": old, "last_activity": old}
        }
        sessions = hook.apply_event(
            sessions, {"hook_event_name": "Stop", "session_id": "s1"}, NOW
        )
        assert sessions["s1"]["last_activity"] == NOW.isoformat()
        assert sessions["s1"]["started_at"] == old

    def test_stop_for_unknown_session_registers_it(self) -> None:
        sessions = hook.apply_event(
            {}, {"hook_event_name": "Stop", "session_id": "s2", "cwd": "/x"}, NOW
        )
        assert "s2" in sessions

    def test_missing_session_id_is_ignored(self) -> None:
        assert hook.apply_event({}, {"hook_event_name": "SessionStart"}, NOW) == {}


class TestPruneStale:
    def test_keeps_fresh_drops_stale(self) -> None:
        fresh = (NOW - timedelta(hours=1)).isoformat()
        stale = (NOW - timedelta(hours=13)).isoformat()
        sessions = {
            "fresh": {"last_activity": fresh},
            "stale": {"last_activity": stale},
            "broken": {"last_activity": "nie-data"},
        }
        assert set(hook.prune_stale(sessions, NOW)) == {"fresh"}


class TestHookEndToEnd:
    def test_full_flow_via_stdin(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("APPDATA", str(tmp_path))
        event = json.dumps(
            {"hook_event_name": "SessionStart", "session_id": "e2e", "cwd": "/repo"}
        )
        result = subprocess.run(
            [sys.executable, str(HOOK_PATH)],
            input=event.encode(),
            capture_output=True,
            timeout=30,
        )
        assert result.returncode == 0
        if sys.platform == "win32":
            sessions_file = tmp_path / "QuotaiX" / "sessions.json"
        else:
            sessions_file = tmp_path / ".config" / "QuotaiX" / "sessions.json"
        data = json.loads(sessions_file.read_text(encoding="utf-8"))
        assert "e2e" in data["sessions"]

    def test_garbage_stdin_exits_zero(self) -> None:
        result = subprocess.run(
            [sys.executable, str(HOOK_PATH)],
            input=b"not json at all",
            capture_output=True,
            timeout=30,
        )
        assert result.returncode == 0


class TestReadActiveSessions:
    def test_missing_file_returns_none(self, tmp_path: Path) -> None:
        assert read_active_sessions(tmp_path / "nope.json") is None

    def test_counts_only_fresh(self, tmp_path: Path) -> None:
        path = tmp_path / "sessions.json"
        fresh = (NOW - timedelta(minutes=5)).isoformat()
        stale = (NOW - timedelta(hours=20)).isoformat()
        path.write_text(
            json.dumps(
                {
                    "sessions": {
                        "a": {"project": "/p1", "started_at": fresh, "last_activity": fresh},
                        "b": {"project": "/p2", "started_at": stale, "last_activity": stale},
                    }
                }
            ),
            encoding="utf-8",
        )
        active = read_active_sessions(path, now=NOW)
        assert active is not None
        assert [s.session_id for s in active] == ["a"]
        assert active[0].project == "/p1"

    def test_corrupt_file_returns_none(self, tmp_path: Path) -> None:
        path = tmp_path / "sessions.json"
        path.write_text("{broken", encoding="utf-8")
        assert read_active_sessions(path) is None
