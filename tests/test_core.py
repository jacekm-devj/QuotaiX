"""Tests of the pure core logic: schedule/backoff and settings."""

from __future__ import annotations

import json
from pathlib import Path

from src.core.schedule import MAX_BACKOFF_S, ProviderSchedule, compute_backoff
from src.core.settings import Settings, load, save


class TestComputeBackoff:
    def test_no_failures_uses_base_interval(self) -> None:
        assert compute_backoff(0, 60.0) == 60.0

    def test_exponential_growth(self) -> None:
        assert compute_backoff(1, 60.0) == 120.0
        assert compute_backoff(2, 60.0) == 240.0
        assert compute_backoff(3, 60.0) == 480.0

    def test_capped_at_max(self) -> None:
        assert compute_backoff(10, 60.0) == MAX_BACKOFF_S
        assert compute_backoff(100, 60.0) == MAX_BACKOFF_S


class TestProviderSchedule:
    def test_success_resets_failures(self) -> None:
        schedule = ProviderSchedule(provider=None, consecutive_failures=3)  # type: ignore[arg-type]
        schedule.record_success(60.0, now=1000.0)
        assert schedule.consecutive_failures == 0
        assert schedule.next_poll_at == 1060.0

    def test_failures_accumulate_backoff(self) -> None:
        schedule = ProviderSchedule(provider=None)  # type: ignore[arg-type]
        schedule.record_failure(60.0, now=1000.0)
        assert schedule.consecutive_failures == 1
        assert schedule.next_poll_at == 1120.0
        schedule.record_failure(60.0, now=1120.0)
        assert schedule.next_poll_at == 1120.0 + 240.0


class TestSettings:
    def test_roundtrip(self, tmp_path: Path) -> None:
        path = tmp_path / "settings.json"
        settings = Settings(refresh_interval_s=120, codex_enabled=False, widget_x=42)
        save(settings, path)
        assert load(path) == settings

    def test_missing_file_gives_defaults(self, tmp_path: Path) -> None:
        assert load(tmp_path / "nope.json") == Settings()

    def test_corrupt_file_gives_defaults(self, tmp_path: Path) -> None:
        path = tmp_path / "settings.json"
        path.write_text("{broken", encoding="utf-8")
        assert load(path) == Settings()

    def test_unknown_keys_are_ignored(self, tmp_path: Path) -> None:
        path = tmp_path / "settings.json"
        path.write_text(
            json.dumps({"refresh_interval_s": 30, "future_option": True}),
            encoding="utf-8",
        )
        assert load(path).refresh_interval_s == 30

    def test_interval_clamp(self) -> None:
        assert Settings(refresh_interval_s=1).clamped_interval() == 10
        assert Settings(refresh_interval_s=60).clamped_interval() == 60

    def test_display_mode_defaults_and_roundtrips(self, tmp_path: Path) -> None:
        assert Settings().display_mode == "default"
        path = tmp_path / "settings.json"
        save(Settings(display_mode="slim"), path)
        assert load(path).display_mode == "slim"

    def test_settings_from_before_display_mode_still_load(self, tmp_path: Path) -> None:
        """A file written by an older build has no display_mode key."""
        path = tmp_path / "settings.json"
        path.write_text(json.dumps({"refresh_interval_s": 60}), encoding="utf-8")
        assert load(path).display_mode == "default"

    def test_widget_offset_defaults_to_zero_and_roundtrips(self, tmp_path: Path) -> None:
        assert Settings().widget_offset_x == 0
        assert Settings().widget_offset_y == 0
        path = tmp_path / "settings.json"
        save(Settings(widget_offset_x=-40, widget_offset_y=2), path)
        loaded = load(path)
        assert (loaded.widget_offset_x, loaded.widget_offset_y) == (-40, 2)
