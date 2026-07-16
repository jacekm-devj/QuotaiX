"""Testy parsowania providera Codex (na zapisanych fixture'ach JSON)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from src.providers.codex import parse_auth_file, parse_usage_response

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
