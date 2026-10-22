"""Tests of the usage.json export — payload shape and atomic write."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from src.core.export import build_payload, usage_path, write_payload
from src.core.settings import Settings
from src.providers import (
    NoCredentialsError,
    RequestFailedError,
    ScopedUsage,
    UsageSnapshot,
    UsageWindow,
)

NOW = datetime(2026, 8, 13, 9, 41, 2, tzinfo=timezone.utc)
FETCHED = datetime(2026, 8, 13, 9, 40, 55, tzinfo=timezone.utc)


def claude_snapshot() -> UsageSnapshot:
    return UsageSnapshot(
        provider="claude",
        session=UsageWindow(
            percent=47.2, resets_at=datetime(2026, 8, 13, 11, 0, tzinfo=timezone.utc)
        ),
        weekly=UsageWindow(
            percent=68.0, resets_at=datetime(2026, 8, 15, 7, 0, tzinfo=timezone.utc)
        ),
        fetched_at=FETCHED,
        raw={"token": "secret"},
    )


def codex_snapshot() -> UsageSnapshot:
    """Codex as it behaves today: a weekly window only, no 5h window."""
    return UsageSnapshot(
        provider="codex",
        session=UsageWindow(),
        weekly=UsageWindow(
            percent=41.0, resets_at=datetime(2026, 8, 18, 0, 0, tzinfo=timezone.utc)
        ),
        fetched_at=FETCHED,
        reset_credits=2,
    )


class TestBuildPayload:
    def test_snapshot_becomes_provider_entry(self) -> None:
        payload = build_payload(
            {"claude": claude_snapshot()},
            {},
            Settings(codex_enabled=False),
            now=NOW,
        )
        assert payload["version"] == 1
        assert payload["updatedAt"] == "2026-08-13T09:41:02Z"
        entry = payload["providers"][0]
        assert entry["name"] == "claude"
        assert entry["label"] == "Claude Code"
        assert entry["ok"] is True
        assert entry["error"] is None
        assert entry["errorText"] is None
        assert entry["fetchedAt"] == "2026-08-13T09:40:55Z"
        assert entry["windows"] == [
            {
                "key": "session",
                "label": "5h",
                "percent": 47.2,
                "resetsAt": "2026-08-13T11:00:00Z",
            },
            {
                "key": "weekly",
                "label": "7d",
                "percent": 68.0,
                "resetsAt": "2026-08-15T07:00:00Z",
            },
        ]

    def test_window_without_percent_is_skipped(self) -> None:
        payload = build_payload(
            {"codex": codex_snapshot()}, {}, Settings(claude_enabled=False), now=NOW
        )
        windows = payload["providers"][0]["windows"]
        assert [window["key"] for window in windows] == ["weekly"]
        assert payload["providers"][0]["ok"] is True

    def test_only_enabled_providers_in_fixed_order(self) -> None:
        snapshots = {"claude": claude_snapshot(), "codex": codex_snapshot()}
        both = build_payload(snapshots, {}, Settings(), now=NOW)
        assert [p["name"] for p in both["providers"]] == ["claude", "codex"]

        claude_only = build_payload(
            snapshots, {}, Settings(codex_enabled=False), now=NOW
        )
        assert [p["name"] for p in claude_only["providers"]] == ["claude"]

    def test_extra_claude_account_is_exported_with_its_kind(self) -> None:
        settings = Settings(
            claude_accounts=[{"label": "Work", "config_dir": "C:/x/.claude-work"}]
        )
        snapshots = {"claude": claude_snapshot(), "claude-work": claude_snapshot()}
        payload = build_payload(snapshots, {}, settings, now=NOW)
        entries = [(p["name"], p["kind"], p["label"]) for p in payload["providers"]]
        assert entries == [
            ("claude", "claude", "Claude Code"),
            ("claude-work", "claude", "Claude Code · Work"),
            ("codex", "codex", "Codex"),
        ]

    def test_error_keeps_last_known_values(self) -> None:
        payload = build_payload(
            {"claude": claude_snapshot()},
            {"claude": RequestFailedError("usage endpoint timed out")},
            Settings(codex_enabled=False),
            now=NOW,
        )
        entry = payload["providers"][0]
        assert entry["ok"] is False
        assert entry["error"] == "request_failed"
        assert entry["errorText"] == "usage endpoint timed out"
        assert entry["fetchedAt"] == "2026-08-13T09:40:55Z"
        assert [window["key"] for window in entry["windows"]] == ["session", "weekly"]

    def test_error_without_any_successful_read_has_no_windows(self) -> None:
        payload = build_payload(
            {},
            {"claude": NoCredentialsError("sign in to the claude CLI")},
            Settings(codex_enabled=False),
            now=NOW,
        )
        entry = payload["providers"][0]
        assert entry["ok"] is False
        assert entry["error"] == "no_credentials"
        assert entry["windows"] == []
        assert entry["fetchedAt"] is None

    def test_unknown_error_type_maps_to_unknown(self) -> None:
        class WeirdError(Exception):
            pass

        payload = build_payload(
            {}, {"claude": WeirdError("?")}, Settings(codex_enabled=False), now=NOW
        )
        assert payload["providers"][0]["error"] == "unknown"

    def test_scoped_caps_and_reset_credits(self) -> None:
        snapshot = UsageSnapshot(
            provider="claude",
            weekly=UsageWindow(percent=10.0),
            scoped=(
                ScopedUsage("Fable", UsageWindow(percent=12.5)),
                ScopedUsage("Nothing yet", UsageWindow()),
            ),
            fetched_at=FETCHED,
        )
        entry = build_payload(
            {"claude": snapshot}, {}, Settings(codex_enabled=False), now=NOW
        )["providers"][0]
        assert entry["scoped"] == [
            {"label": "Fable", "percent": 12.5, "resetsAt": None}
        ]
        assert entry["resetCredits"] is None

        codex = build_payload(
            {"codex": codex_snapshot()}, {}, Settings(claude_enabled=False), now=NOW
        )["providers"][0]
        assert codex["resetCredits"] == 2

    def test_percent_is_rounded_and_clamped(self) -> None:
        snapshot = UsageSnapshot(
            provider="claude",
            session=UsageWindow(percent=47.19999),
            weekly=UsageWindow(percent=140.0),
            fetched_at=FETCHED,
        )
        windows = build_payload(
            {"claude": snapshot}, {}, Settings(codex_enabled=False), now=NOW
        )["providers"][0]["windows"]
        assert [window["percent"] for window in windows] == [47.2, 100.0]

    def test_naive_fetched_at_is_treated_as_utc(self) -> None:
        snapshot = UsageSnapshot(
            provider="claude",
            weekly=UsageWindow(percent=1.0),
            fetched_at=datetime(2026, 8, 13, 9, 40, 55),
        )
        entry = build_payload(
            {"claude": snapshot}, {}, Settings(codex_enabled=False), now=NOW
        )["providers"][0]
        assert entry["fetchedAt"] == "2026-08-13T09:40:55Z"

    def test_raw_response_never_reaches_the_file(self) -> None:
        payload = build_payload(
            {"claude": claude_snapshot()}, {}, Settings(), now=NOW
        )
        assert "secret" not in json.dumps(payload)


class TestWritePayload:
    def test_writes_readable_json(self, tmp_path: Path) -> None:
        path = tmp_path / "usage.json"
        payload = build_payload(
            {"claude": claude_snapshot()}, {}, Settings(), now=NOW
        )
        write_payload(payload, path)
        assert json.loads(path.read_text(encoding="utf-8")) == payload

    def test_creates_missing_directory(self, tmp_path: Path) -> None:
        path = tmp_path / "nested" / "usage.json"
        write_payload({"version": 1}, path)
        assert path.exists()

    def test_leaves_no_temporary_file_behind(self, tmp_path: Path) -> None:
        path = tmp_path / "usage.json"
        write_payload({"version": 1}, path)
        write_payload({"version": 1}, path)
        assert [p.name for p in tmp_path.iterdir()] == ["usage.json"]

    def test_replaces_previous_content_in_full(self, tmp_path: Path) -> None:
        path = tmp_path / "usage.json"
        path.write_text("x" * 5000, encoding="utf-8")
        write_payload({"version": 1, "providers": []}, path)
        assert json.loads(path.read_text(encoding="utf-8")) == {
            "version": 1,
            "providers": [],
        }

    def test_default_path_sits_next_to_settings(self) -> None:
        assert usage_path().name == "usage.json"
        assert usage_path().parent.name == "QuotaiX"
