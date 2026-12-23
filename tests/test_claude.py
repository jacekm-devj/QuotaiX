"""Claude provider parsing tests (against saved JSON fixtures)."""

from __future__ import annotations

import pytest

from src.providers import claude as claude_mod
from src.providers.claude import USAGE_THROTTLE_COOLDOWN_S, ClaudeProvider

import json
from datetime import datetime, timezone
from pathlib import Path

from src.providers.claude import (
    parse_credentials,
    parse_rate_limit_headers,
    parse_scoped_limits,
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


class TestParseScopedLimits:
    """Per-model caps come from the ``limits`` array, keyed by model name."""

    def test_extracts_the_fable_cap_from_the_real_response(self) -> None:
        data = json.loads(load_fixture("claude_usage_response_scoped.json"))
        scoped = parse_scoped_limits(data)
        assert len(scoped) == 1
        fable = scoped[0]
        assert fable.label == "Fable"
        assert fable.window.percent == 42.0
        assert fable.window.resets_at == datetime(
            2026, 7, 25, 14, 0, 0, 252258, tzinfo=timezone.utc
        )

    def test_account_wide_limits_are_not_treated_as_scoped(self) -> None:
        """session / weekly_all have no model scope and must be skipped."""
        data = json.loads(load_fixture("claude_usage_response_scoped.json"))
        assert all(s.label == "Fable" for s in parse_scoped_limits(data))

    def test_model_name_is_read_not_hard_coded(self) -> None:
        data = {
            "limits": [
                {"percent": 5, "resets_at": None,
                 "scope": {"model": {"display_name": "Sonnet"}}},
                {"percent": 8, "resets_at": None,
                 "scope": {"model": {"display_name": "Opus"}}},
            ]
        }
        assert [s.label for s in parse_scoped_limits(data)] == ["Sonnet", "Opus"]

    def test_no_limits_array_gives_nothing(self) -> None:
        assert parse_scoped_limits({}) == ()
        assert parse_scoped_limits({"limits": None}) == ()

    def test_scope_without_a_model_is_skipped(self) -> None:
        data = {"limits": [
            {"percent": 1, "scope": None},
            {"percent": 2, "scope": {"model": None}},
            {"percent": 3, "scope": {"surface": "cli"}},
        ]}
        assert parse_scoped_limits(data) == ()

    def test_zero_percent_scoped_limit_is_kept(self) -> None:
        """A fresh Fable cap reads 0% — that is data, not absence."""
        data = {"limits": [
            {"percent": 0, "resets_at": None,
             "scope": {"model": {"display_name": "Fable"}}},
        ]}
        scoped = parse_scoped_limits(data)
        assert len(scoped) == 1
        assert scoped[0].window.percent == 0.0

    def test_missing_percent_is_none_not_zero(self) -> None:
        data = {"limits": [
            {"resets_at": None, "scope": {"model": {"display_name": "Fable"}}},
        ]}
        assert parse_scoped_limits(data)[0].window.percent is None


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


class FakeResponse:
    def __init__(self, status_code: int, headers: dict | None = None, payload=None):
        self.status_code = status_code
        self.headers = headers or {}
        self._payload = payload

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


#: Enough rate-limit headers for the Messages API fallback to build a snapshot.
FALLBACK_HEADERS = {
    "anthropic-ratelimit-unified-5h-utilization": "0.42",
    "anthropic-ratelimit-unified-5h-reset": "1772000000",
    "anthropic-ratelimit-unified-7d-utilization": "0.10",
    "anthropic-ratelimit-unified-7d-reset": "1772400000",
}

USAGE_PAYLOAD = {
    "five_hour": {"utilization": 12.5, "resets_at": "2026-03-05T08:00:00+00:00"},
    "seven_day": {"utilization": 3.0, "resets_at": "2026-03-09T08:00:00+00:00"},
}


class Calls:
    """Counts what actually left the machine."""

    def __init__(self) -> None:
        self.usage = 0
        self.messages = 0


@pytest.fixture
def http(monkeypatch):
    """Stub the network and the clock; return (calls, set_usage_status, tick)."""
    calls = Calls()
    state = {"usage_status": 429, "now": 1000.0}

    def fake_get(url, **kwargs):
        calls.usage += 1
        if state["usage_status"] == 200:
            return FakeResponse(200, payload=USAGE_PAYLOAD)
        return FakeResponse(state["usage_status"])

    def fake_post(url, **kwargs):
        calls.messages += 1
        return FakeResponse(200, headers=dict(FALLBACK_HEADERS), payload={})

    monkeypatch.setattr(claude_mod.requests, "get", fake_get)
    monkeypatch.setattr(claude_mod.requests, "post", fake_post)
    monkeypatch.setattr(claude_mod.time, "monotonic", lambda: state["now"])
    return calls, state


@pytest.fixture
def provider() -> ClaudeProvider:
    return ClaudeProvider(credentials_path=FIXTURES / "claude_credentials.json")


class TestUsageEndpointThrottling:
    """A 429 there means "stop asking", not "retry next minute".

    The endpoint stays wedged while it is polled, so re-probing it every cycle
    both keeps it shut and drives every reading through the fallback — which
    spends real quota on a POST to the Messages API.
    """

    def test_falls_back_to_messages_api_on_429(self, provider, http) -> None:
        calls, _ = http
        snapshot = provider.fetch()
        assert calls.usage == 1 and calls.messages == 1
        assert snapshot.session.percent == 42.0  # 0.42 fraction -> percent

    def test_stops_probing_the_endpoint_while_cooling_down(self, provider, http) -> None:
        calls, state = http
        provider.fetch()
        for _ in range(5):
            state["now"] += 60  # five more polls, one minute apart
            provider.fetch()
        assert calls.usage == 1, "the throttled endpoint must not be re-probed"
        assert calls.messages == 6, "readings keep coming from the fallback"

    def test_probes_again_once_the_cooldown_expires(self, provider, http) -> None:
        calls, state = http
        provider.fetch()
        state["now"] += USAGE_THROTTLE_COOLDOWN_S + 1
        provider.fetch()
        assert calls.usage == 2

    def test_recovery_returns_to_the_endpoint_and_stops_spending_quota(
        self, provider, http
    ) -> None:
        calls, state = http
        provider.fetch()  # 429 -> fallback
        state["usage_status"] = 200
        state["now"] += USAGE_THROTTLE_COOLDOWN_S + 1
        snapshot = provider.fetch()
        assert snapshot.session.percent == 12.5  # straight from the endpoint
        assert calls.messages == 1, "no fallback POST once the endpoint works"

        state["now"] += 60
        provider.fetch()
        assert calls.usage == 3, "a healthy endpoint is polled every cycle"
        assert calls.messages == 1

    def test_healthy_endpoint_never_touches_the_messages_api(self, provider, http) -> None:
        calls, state = http
        state["usage_status"] = 200
        for _ in range(3):
            provider.fetch()
            state["now"] += 60
        assert calls.usage == 3 and calls.messages == 0

    def test_other_failures_do_not_trigger_the_long_cooldown(self, provider, http) -> None:
        """A 500 is transient — unlike a 429 it is worth retrying next poll."""
        calls, state = http
        state["usage_status"] = 500
        provider.fetch()
        state["now"] += 60
        provider.fetch()
        assert calls.usage == 2


class TestSeparateConfigDir:
    """A second subscription lives in its own CLI config dir."""

    def test_reads_credentials_from_the_config_dir(self, tmp_path: Path) -> None:
        (tmp_path / ".credentials.json").write_text(
            load_fixture("claude_credentials.json"), encoding="utf-8"
        )
        provider = ClaudeProvider(config_dir=tmp_path, name="claude-work")
        assert provider._read_credentials().source == tmp_path / ".credentials.json"

    def test_missing_file_does_not_fall_back_to_wsl(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setattr(
            claude_mod, "list_wsl_distros", lambda: pytest.fail("WSL probed")
        )
        provider = ClaudeProvider(config_dir=tmp_path)
        assert provider._read_credentials() is None

    def test_name_and_display_name_are_per_instance(self, tmp_path: Path) -> None:
        extra = ClaudeProvider(config_dir=tmp_path, name="claude-work", display_name="W")
        assert (extra.name, extra.display_name) == ("claude-work", "W")
        assert ClaudeProvider().name == "claude"


class TestCliRefreshEnvironment:
    @pytest.fixture
    def captured_env(self, monkeypatch) -> dict:
        captured: dict = {}

        def fake_run(cmd, **kwargs):
            captured.update(kwargs["env"])

        monkeypatch.setattr(claude_mod.subprocess, "run", fake_run)
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/inherited")
        return captured

    def test_extra_account_refreshes_its_own_config_dir(
        self, captured_env, tmp_path: Path
    ) -> None:
        claude_mod.cli_refresh_token(tmp_path)
        assert captured_env["CLAUDE_CONFIG_DIR"] == str(tmp_path)

    def test_default_account_drops_an_inherited_config_dir(self, captured_env) -> None:
        claude_mod.cli_refresh_token()
        assert "CLAUDE_CONFIG_DIR" not in captured_env


class TestResolveCliCommand:
    def test_native_exe_on_path_runs_directly(self, monkeypatch) -> None:
        monkeypatch.setattr(claude_mod.shutil, "which", lambda name: r"C:\bin\claude.EXE")
        assert claude_mod._resolve_cli_command() == [r"C:\bin\claude.EXE", "-p", ".", "--no-session-persistence"]

    def test_npm_shim_runs_through_cmd(self, monkeypatch) -> None:
        monkeypatch.setattr(claude_mod.shutil, "which", lambda name: r"C:\npm\claude.CMD")
        assert claude_mod._resolve_cli_command()[:3] == ["cmd.exe", "/c", r"C:\npm\claude.CMD"]

    def test_falls_back_to_the_native_install_dir(self, monkeypatch, tmp_path: Path) -> None:
        native = tmp_path / "claude.exe"
        native.write_text("", encoding="utf-8")
        monkeypatch.setattr(claude_mod.shutil, "which", lambda name: None)
        monkeypatch.setattr(claude_mod, "NATIVE_CLI_PATH", native)
        assert claude_mod._resolve_cli_command()[0] == str(native)
