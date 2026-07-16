"""Testy parsowania providera Claude (na zapisanych fixture'ach JSON)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from src.providers.claude import (
    parse_credentials,
    parse_rate_limit_headers,
    parse_usage_response,
)

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class TestParseCredentials:
    def test_parses_token_and_expiry(self) -> None:
        creds = parse_credentials(load_fixture("claude_credentials.json"), Path("x"))
        assert creds is not None
        assert creds.access_token == "sk-ant-oat01-EXAMPLE-FIXTURE-TOKEN"
        assert creds.expires_at_ms == 1893456000000

    def test_expiry_check(self) -> None:
        creds = parse_credentials(load_fixture("claude_credentials.json"), Path("x"))
        assert creds is not None
        assert not creds.is_expired(now_ms=1893455999999)
        assert creds.is_expired(now_ms=1893456000000)

    def test_missing_expiry_means_not_expired(self) -> None:
        content = json.dumps({"claudeAiOauth": {"accessToken": "tok"}})
        creds = parse_credentials(content, Path("x"))
        assert creds is not None
        assert creds.expires_at_ms is None
        assert not creds.is_expired()

    def test_rejects_unknown_structure(self) -> None:
        assert parse_credentials("{}", Path("x")) is None
        assert parse_credentials("not json", Path("x")) is None
        assert parse_credentials('{"claudeAiOauth": {"accessToken": ""}}', Path("x")) is None


class TestParseUsageResponse:
    def test_parses_both_windows(self) -> None:
        data = json.loads(load_fixture("claude_usage_response.json"))
        session, weekly = parse_usage_response(data)
        assert session.percent == 34.5
        assert session.resets_at == datetime(
            2026, 3, 5, 8, 0, 0, 321598, tzinfo=timezone.utc
        )
        assert weekly.percent == 71.0
        assert weekly.resets_at == datetime(2026, 3, 9, 0, 0, 0, tzinfo=timezone.utc)

    def test_missing_buckets_give_empty_windows(self) -> None:
        session, weekly = parse_usage_response({})
        assert session.percent is None
        assert session.resets_at is None
        assert weekly.percent is None

    def test_missing_reset_timestamp(self) -> None:
        session, _ = parse_usage_response({"five_hour": {"utilization": 5.0}})
        assert session.percent == 5.0
        assert session.resets_at is None


class TestParseRateLimitHeaders:
    def test_utilization_headers_are_fractions(self) -> None:
        headers = {
            "anthropic-ratelimit-unified-5h-utilization": "0.345",
            "anthropic-ratelimit-unified-5h-reset": "1772000000",
            "anthropic-ratelimit-unified-7d-utilization": "0.71",
            "anthropic-ratelimit-unified-7d-reset": "1772400000",
        }
        session, weekly = parse_rate_limit_headers(headers)
        assert session.percent is not None and abs(session.percent - 34.5) < 1e-9
        assert session.resets_at == datetime.fromtimestamp(1772000000, tz=timezone.utc)
        assert weekly.percent is not None and abs(weekly.percent - 71.0) < 1e-9

    def test_rejected_status_marks_representative_window_full(self) -> None:
        headers = {
            "anthropic-ratelimit-unified-status": "rejected",
            "anthropic-ratelimit-unified-representative-claim": "five_hour",
            "anthropic-ratelimit-unified-reset": "1772000000",
        }
        session, weekly = parse_rate_limit_headers(headers)
        assert session.percent == 100.0
        assert weekly.percent == 0.0
        assert session.resets_at == datetime.fromtimestamp(1772000000, tz=timezone.utc)

    def test_rejected_seven_day_claim(self) -> None:
        headers = {
            "anthropic-ratelimit-unified-status": "rejected",
            "anthropic-ratelimit-unified-representative-claim": "seven_day",
        }
        session, weekly = parse_rate_limit_headers(headers)
        assert session.percent == 0.0
        assert weekly.percent == 100.0


class TestUsageWindowFormatting:
    def test_countdown_text(self) -> None:
        from src.providers.base import UsageWindow

        now = datetime(2026, 3, 5, 6, 30, tzinfo=timezone.utc)
        window = UsageWindow(
            percent=50.0, resets_at=datetime(2026, 3, 5, 8, 0, tzinfo=timezone.utc)
        )
        assert window.countdown_text(now) == "01:30"

    def test_countdown_past_reset_is_zero(self) -> None:
        from src.providers.base import UsageWindow

        now = datetime(2026, 3, 5, 9, 0, tzinfo=timezone.utc)
        window = UsageWindow(
            percent=50.0, resets_at=datetime(2026, 3, 5, 8, 0, tzinfo=timezone.utc)
        )
        assert window.countdown_text(now) == "00:00"

    def test_countdown_over_a_day(self) -> None:
        from src.providers.base import UsageWindow

        now = datetime(2026, 3, 5, 0, 0, tzinfo=timezone.utc)
        window = UsageWindow(
            percent=10.0, resets_at=datetime(2026, 3, 7, 2, 15, tzinfo=timezone.utc)
        )
        assert window.countdown_text(now) == "50:15"


class TestWslDecoding:
    def test_utf16le_with_bom(self) -> None:
        from src.providers.claude import decode_wsl_text

        data = "﻿Ubuntu\r\nDebian\r\n".encode("utf-16-le")
        assert decode_wsl_text(data).split() == ["Ubuntu", "Debian"]

    def test_utf16le_without_bom(self) -> None:
        from src.providers.claude import decode_wsl_text

        data = "Ubuntu-22.04\r\n".encode("utf-16-le")
        assert decode_wsl_text(data).strip() == "Ubuntu-22.04"

    def test_plain_utf8(self) -> None:
        from src.providers.claude import decode_wsl_text

        assert decode_wsl_text(b"Ubuntu\n").strip() == "Ubuntu"

    def test_empty(self) -> None:
        from src.providers.claude import decode_wsl_text

        assert decode_wsl_text(b"") == ""


class TestWslCredentials:
    def test_parse_credentials_keeps_distro(self) -> None:
        from pathlib import Path

        from src.providers.claude import parse_credentials

        creds = parse_credentials(
            load_fixture("claude_credentials.json"), Path("x"), wsl_distro="Ubuntu"
        )
        assert creds is not None
        assert creds.wsl_distro == "Ubuntu"
