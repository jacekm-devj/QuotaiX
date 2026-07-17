"""Tests of the shared provider model (UsageWindow formatting)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from src.providers.base import DATE_THRESHOLD_S, UsageWindow

NOW = datetime(2026, 7, 17, 12, 0, tzinfo=timezone.utc)


def window_in(**delta: float) -> UsageWindow:
    return UsageWindow(percent=50.0, resets_at=NOW + timedelta(**delta))


def expected_date(window: UsageWindow) -> str:
    return window.resets_at.astimezone().strftime("%a %H:%M")


class TestCountdownText:
    def test_formats_hours_and_minutes(self) -> None:
        assert window_in(hours=2, minutes=53).countdown_text(NOW) == "02:53"

    def test_hours_are_not_wrapped_at_a_day(self) -> None:
        assert window_in(hours=167, minutes=59).countdown_text(NOW) == "167:59"

    def test_empty_without_data(self) -> None:
        assert UsageWindow().countdown_text(NOW) == ""


class TestResetText:
    """Under a day a countdown is what you plan with; past it, a date is."""

    def test_countdown_when_close(self) -> None:
        assert window_in(hours=2, minutes=53).reset_text(NOW) == "02:53"

    def test_countdown_when_just_under_the_threshold(self) -> None:
        assert window_in(hours=23, minutes=59).reset_text(NOW) == "23:59"

    def test_countdown_exactly_at_the_threshold(self) -> None:
        """The boundary belongs to the countdown — 24:00 still reads fine."""
        assert window_in(seconds=DATE_THRESHOLD_S).reset_text(NOW) == "24:00"

    def test_date_just_past_the_threshold(self) -> None:
        window = window_in(seconds=DATE_THRESHOLD_S + 60)
        assert window.reset_text(NOW) == expected_date(window)

    def test_date_for_a_weekly_window(self) -> None:
        window = window_in(hours=167, minutes=59)
        result = window.reset_text(NOW)
        assert result == expected_date(window)
        assert ":" in result and "167" not in result

    def test_empty_without_data(self) -> None:
        assert UsageWindow().reset_text(NOW) == ""
        assert UsageWindow(percent=10.0).reset_text(NOW) == ""

    def test_past_reset_counts_down_to_zero(self) -> None:
        assert window_in(hours=-3).reset_text(NOW) == "00:00"
