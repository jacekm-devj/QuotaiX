"""Tests of the Antigravity provider: credential blob, quota parsing, fetch."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.providers import NoCredentialsError, TokenExpiredError
from src.providers import antigravity as ag_mod
from src.providers.antigravity import (
    AntigravityProvider,
    parse_credential_blob,
    parse_gemini_session,
    parse_go_time,
    parse_quota_summary,
)

FIXTURES = Path(__file__).parent / "fixtures"
FAR_FUTURE = "2099-01-01T00:00:00.1234567+02:00"
PAST = "2020-01-01T00:00:00Z"


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def blob(expiry: str = FAR_FUTURE) -> str:
    token = {"access_token": "ya29.test", "expiry": expiry}
    return json.dumps({"token": token, "auth_method": "consumer"})


class TestCredentials:
    def test_parses_token_and_go_expiry(self) -> None:
        creds = parse_credential_blob(blob("2026-10-22T10:13:40.6727895+02:00"))
        assert creds.access_token == "ya29.test"
        assert creds.expires_at == datetime(
            2026, 10, 22, 8, 13, 40, 672789, tzinfo=timezone.utc
        )

    def test_past_expiry_is_expired(self) -> None:
        assert parse_credential_blob(blob(PAST)).is_expired()

    @pytest.mark.parametrize(
        "content",
        ["not json", "[]", '{"token": {}}', '{"token": "x"}'],
        ids=["garbage", "list", "no-access-token", "token-not-object"],
    )
    def test_unknown_shape_gives_none(self, content: str) -> None:
        assert parse_credential_blob(content) is None

    def test_go_time_without_fraction(self) -> None:
        expected = datetime(2026, 10, 22, 8, tzinfo=timezone.utc)
        assert parse_go_time("2026-10-22T08:00:00Z") == expected


class TestQuotaSummary:
    """The "full" fixture is reconstructed from the CLI's own quota view; the
    server currently returns only the Claude/GPT group to us (the other one)."""

    def test_gemini_group_fills_the_account_windows(self) -> None:
        data = load("antigravity_quota_summary_full.json")
        session, weekly, _ = parse_quota_summary(data)
        assert session.percent == pytest.approx(0.16)
        assert weekly.percent == pytest.approx(0.05)
        assert session.resets_at == datetime(2026, 10, 22, 12, 14, 25, tzinfo=timezone.utc)

    def test_other_groups_become_scoped_rows(self) -> None:
        _, _, scoped = parse_quota_summary(load("antigravity_quota_summary_full.json"))
        labels = [s.label for s in scoped]
        assert labels == ["Claude and GPT 7d", "Claude and GPT 5h", "Gemini 4 Argon"]
        assert scoped[2].window.percent == pytest.approx(0.99)

    def test_untouched_window_has_no_reset_time(self) -> None:
        """A full bucket's resetTime slides with every request — meaningless."""
        _, _, scoped = parse_quota_summary(load("antigravity_quota_summary.json"))
        assert all(s.window.percent == 0.0 for s in scoped)
        assert all(s.window.resets_at is None for s in scoped)

    def test_started_window_keeps_its_reset_time(self) -> None:
        _, _, scoped = parse_quota_summary(load("antigravity_quota_summary_full.json"))
        assert scoped[1].window.percent == 25.0
        assert scoped[1].window.resets_at is not None

    def test_without_gemini_group_the_account_windows_are_empty(self) -> None:
        session, weekly, _ = parse_quota_summary(load("antigravity_quota_summary.json"))
        assert session.percent is None and weekly.percent is None

    def test_disabled_buckets_are_skipped(self) -> None:
        bucket = {"window": "5h", "remainingFraction": 0.5, "disabled": True}
        data = {"groups": [{"displayName": "X", "buckets": [bucket]}]}
        assert parse_quota_summary(data)[2] == ()


class TestGeminiSession:
    def test_reads_the_shared_gemini_bucket(self) -> None:
        window = parse_gemini_session(load("antigravity_user_quota.json"))
        assert window.percent == pytest.approx(0.16168)
        assert window.resets_at == datetime(2026, 10, 22, 12, 14, 25, tzinfo=timezone.utc)

    def test_no_gemini_models_gives_empty_window(self) -> None:
        data = {"buckets": [{"modelId": "claude-x", "remainingFraction": 0.5}]}
        assert parse_gemini_session(data).percent is None


class FakeResponse:
    def __init__(self, status: int, payload: dict) -> None:
        self.status_code = status
        self._payload = payload

    def json(self) -> dict:
        return self._payload


@pytest.fixture
def provider(tmp_path: Path) -> AntigravityProvider:
    project = tmp_path / "default_project_id.txt"
    project.write_text("proj-1\n", encoding="utf-8")
    return AntigravityProvider(project_path=project)


def answer_with(name: str):
    return lambda url, json, **kwargs: FakeResponse(200, load(name))


class TestFetch:
    def test_falls_back_to_per_model_quota_for_gemini(self, provider, monkeypatch) -> None:
        calls: list[tuple[str, dict]] = []
        responses = {
            "retrieveUserQuotaSummary": load("antigravity_quota_summary.json"),
            "retrieveUserQuota": load("antigravity_user_quota.json"),
        }

        def fake_post(url, json, **kwargs):
            method = url.rsplit(":", 1)[1]
            calls.append((method, json))
            return FakeResponse(200, responses[method])

        monkeypatch.setattr(ag_mod, "read_credential_blob", lambda: blob())
        monkeypatch.setattr(ag_mod.requests, "post", fake_post)
        snapshot = provider.fetch()
        assert [c[0] for c in calls] == ["retrieveUserQuotaSummary", "retrieveUserQuota"]
        assert all(body == {"project": "proj-1"} for _, body in calls)
        assert snapshot.session.percent == pytest.approx(0.16168)
        assert [s.label for s in snapshot.scoped] == ["Claude and GPT 7d", "Claude and GPT 5h"]

    def test_full_summary_needs_no_second_call(self, provider, monkeypatch) -> None:
        calls: list[str] = []

        def fake_post(url, json, **kwargs):
            calls.append(url)
            return FakeResponse(200, load("antigravity_quota_summary_full.json"))

        monkeypatch.setattr(ag_mod, "read_credential_blob", lambda: blob())
        monkeypatch.setattr(ag_mod.requests, "post", fake_post)
        provider.fetch()
        assert len(calls) == 1

    def test_missing_credential_is_no_credentials(self, provider, monkeypatch) -> None:
        monkeypatch.setattr(ag_mod, "read_credential_blob", lambda: None)
        with pytest.raises(NoCredentialsError):
            provider.fetch()

    def test_expired_token_is_refreshed_via_cli(self, provider, monkeypatch) -> None:
        blobs = iter([blob(PAST), blob()])
        refreshed: list[bool] = []
        monkeypatch.setattr(ag_mod, "read_credential_blob", lambda: next(blobs))
        monkeypatch.setattr(ag_mod, "cli_refresh_token", lambda: refreshed.append(True))
        monkeypatch.setattr(
            ag_mod.requests, "post", answer_with("antigravity_quota_summary_full.json")
        )
        provider.fetch()
        assert refreshed == [True]

    def test_token_still_expired_after_refresh_raises(self, provider, monkeypatch) -> None:
        monkeypatch.setattr(ag_mod, "read_credential_blob", lambda: blob(PAST))
        monkeypatch.setattr(ag_mod, "cli_refresh_token", lambda: None)
        with pytest.raises(TokenExpiredError):
            provider.fetch()
