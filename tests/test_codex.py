"""Codex provider parsing tests (against saved JSON fixtures)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from src.providers.codex import parse_auth_file, parse_reset_credits, parse_usage_response

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class TestParseAuthFile:
    def test_parses_tokens(self) -> None:
        creds = parse_auth_file(load_fixture("codex_auth.json"), Path("x"))
        assert creds is not None
        assert creds.access_token == "eyJhbGciOiJSUzI1NiJ9.EXAMPLE-ACCESS.FIXTURE"
        assert creds.account_id == "abc123-account-id"

    def test_missing_account_id_is_none(self) -> None:
        content = json.dumps({"tokens": {"access_token": "tok"}})
        creds = parse_auth_file(content, Path("x"))
        assert creds is not None
        assert creds.account_id is None

    def test_rejects_unknown_structure(self) -> None:
        assert parse_auth_file("{}", Path("x")) is None
        assert parse_auth_file("not json", Path("x")) is None
        assert parse_auth_file('{"tokens": {"access_token": ""}}', Path("x")) is None


class TestParseUsageResponse:
    def test_parses_both_windows(self) -> None:
        data = json.loads(load_fixture("codex_usage_response.json"))
        session, weekly = parse_usage_response(data)
        assert session.percent == 12.5
        assert session.resets_at == datetime.fromtimestamp(1772000000, tz=timezone.utc)
        assert weekly.percent == 88.25
        assert weekly.resets_at == datetime.fromtimestamp(1772400000, tz=timezone.utc)

    def test_missing_rate_limit_gives_empty_windows(self) -> None:
        session, weekly = parse_usage_response({})
        assert session.percent is None
        assert weekly.percent is None

    def test_null_windows(self) -> None:
        session, weekly = parse_usage_response(
            {"rate_limit": {"primary_window": None, "secondary_window": None}}
        )
        assert session.percent is None
        assert weekly.percent is None

    def test_only_primary_window(self) -> None:
        session, weekly = parse_usage_response(
            {"rate_limit": {"primary_window": {"used_percent": 5.0, "reset_at": 1772000000}}}
        )
        assert session.percent == 5.0
        assert weekly.percent is None


class TestWindowsAreFiledByDuration:
    """A window belongs to the bucket its own length says — not its slot.

    Since July 2026 OpenAI ships the weekly limit in ``primary_window`` (the
    old 5 h slot) with no ``secondary_window`` at all.
    """

    def test_weekly_limit_in_primary_slot_is_read_as_weekly(self) -> None:
        data = json.loads(load_fixture("codex_usage_response_weekly_only.json"))
        session, weekly = parse_usage_response(data)
        assert weekly.percent == 37.5
        assert weekly.resets_at == datetime.fromtimestamp(1784888638, tz=timezone.utc)

    def test_weekly_only_response_leaves_session_empty(self) -> None:
        data = json.loads(load_fixture("codex_usage_response_weekly_only.json"))
        session, _ = parse_usage_response(data)
        assert session.percent is None
        assert session.resets_at is None

    def test_session_limit_returning_is_picked_up_without_code_change(self) -> None:
        session, weekly = parse_usage_response(
            {
                "rate_limit": {
                    "primary_window": {"used_percent": 20.0, "limit_window_seconds": 18000},
                    "secondary_window": {"used_percent": 60.0, "limit_window_seconds": 604800},
                }
            }
        )
        assert session.percent == 20.0
        assert weekly.percent == 60.0

    def test_swapped_slots_are_filed_by_duration_not_position(self) -> None:
        session, weekly = parse_usage_response(
            {
                "rate_limit": {
                    "primary_window": {"used_percent": 60.0, "limit_window_seconds": 604800},
                    "secondary_window": {"used_percent": 20.0, "limit_window_seconds": 18000},
                }
            }
        )
        assert session.percent == 20.0
        assert weekly.percent == 60.0

    def test_window_minutes_is_honoured_too(self) -> None:
        session, weekly = parse_usage_response(
            {
                "rate_limit": {
                    "primary_window": {"used_percent": 11.0, "window_minutes": 300},
                    "secondary_window": {"used_percent": 22.0, "window_minutes": 10080},
                }
            }
        )
        assert session.percent == 11.0
        assert weekly.percent == 22.0

    def test_missing_duration_falls_back_to_slot_meaning(self) -> None:
        session, weekly = parse_usage_response(
            {
                "rate_limit": {
                    "primary_window": {"used_percent": 1.0},
                    "secondary_window": {"used_percent": 2.0},
                }
            }
        )
        assert session.percent == 1.0
        assert weekly.percent == 2.0


class TestParseResetCredits:
    def test_reads_available_count(self) -> None:
        credits = parse_reset_credits(
            {"rate_limit_reset_credits": {"available_count": 4}}
        )
        assert credits == 4

    def test_ignores_undocumented_applicable_count(self) -> None:
        credits = parse_reset_credits(
            {
                "rate_limit_reset_credits": {
                    "available_count": 4,
                    "applicable_available_count": 0,
                }
            }
        )
        assert credits == 4

    def test_zero_credits_is_reported_not_hidden(self) -> None:
        """0 means "you have none", which is a fact worth showing."""
        assert parse_reset_credits({"rate_limit_reset_credits": {"available_count": 0}}) == 0

    def test_absent_credits_is_none_not_zero(self) -> None:
        """None means "not reported" — the UI must not render it as 0."""
        assert parse_reset_credits({}) is None
        assert parse_reset_credits({"rate_limit_reset_credits": None}) is None
        assert parse_reset_credits({"rate_limit_reset_credits": {}}) is None

    def test_rejects_non_numeric_count(self) -> None:
        assert parse_reset_credits({"rate_limit_reset_credits": {"available_count": "4"}}) is None
        assert parse_reset_credits({"rate_limit_reset_credits": {"available_count": True}}) is None

    def test_negative_count_is_clamped(self) -> None:
        assert parse_reset_credits({"rate_limit_reset_credits": {"available_count": -1}}) == 0
