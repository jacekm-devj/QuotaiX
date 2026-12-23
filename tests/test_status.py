"""Session summary written by another tool (core/status.py)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.core.status import STALE_AFTER_S, StatusItem, read_status, resolve_path

NOW = datetime(2026, 12, 23, 10, 0, tzinfo=timezone.utc)


def write(tmp_path: Path, data: object, raw: str | None = None) -> Path:
    path = tmp_path / "summary.json"
    path.write_text(raw if raw is not None else json.dumps(data), encoding="utf-8")
    return path


def summary(updated: str, **lists: list) -> dict:
    return {"version": 1, "updated_at": updated, **lists}


def test_reads_the_three_lists(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        summary(
            "2026-12-23T10:59:30.1234567+01:00",
            waiting=[{"name": "Fix", "project": "app", "detail": "Which one?"}],
            working=[{"name": "A"}, {"name": "B", "project": "api"}],
            done=[],
        ),
    )
    status = read_status(path, NOW)
    assert status is not None
    assert status.waiting == (StatusItem("Fix", "app", "Which one?"),)
    assert [item.name for item in status.working] == ["A", "B"]
    assert status.working[0] == StatusItem("A", "", "")
    assert status.done == ()


def test_stale_summary_is_ignored(tmp_path: Path) -> None:
    old = NOW - timedelta(seconds=STALE_AFTER_S + 1)
    assert read_status(write(tmp_path, summary(old.isoformat(), waiting=[])), NOW) is None
    fresh = NOW - timedelta(seconds=STALE_AFTER_S - 1)
    assert read_status(write(tmp_path, summary(fresh.isoformat())), NOW) is not None


def test_missing_lists_and_junk_entries_are_empty(tmp_path: Path) -> None:
    path = write(tmp_path, summary(NOW.isoformat(), waiting="x", working=[1, None, {"name": 5}]))
    status = read_status(path, NOW)
    assert status is not None
    assert status.waiting == () and status.done == ()
    assert status.working == (StatusItem("5", "", ""),)


def test_unreadable_files_give_none(tmp_path: Path) -> None:
    assert read_status(tmp_path / "nope.json", NOW) is None
    assert read_status(write(tmp_path, None, raw="{not json"), NOW) is None
    assert read_status(write(tmp_path, [1, 2]), NOW) is None
    assert read_status(write(tmp_path, {"waiting": []}), NOW) is None
    assert read_status(write(tmp_path, summary("yesterday")), NOW) is None
    # a time without a zone cannot be compared with now
    assert read_status(write(tmp_path, summary("2026-12-23T10:00:00")), NOW) is None


def test_bom_is_accepted(tmp_path: Path) -> None:
    path = tmp_path / "summary.json"
    path.write_text(json.dumps(summary(NOW.isoformat())), encoding="utf-8-sig")
    assert read_status(path, NOW) is not None


def test_resolve_path_expands_variables(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("QUOTAIX_TEST_DIR", str(tmp_path))
    assert resolve_path("$QUOTAIX_TEST_DIR/s.json") == tmp_path / "s.json"
