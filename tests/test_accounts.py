"""Tests of the account registry built from the settings."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.core import accounts as accounts_mod
from src.core.accounts import all_accounts, enabled_accounts, make_provider, set_enabled
from src.core.settings import Settings, load, save
from src.providers import AntigravityProvider, ClaudeProvider, CodexProvider


def work_settings(**entry: object) -> Settings:
    return Settings(
        claude_accounts=[{"label": "Work", "config_dir": "C:/x/.claude-work", **entry}]
    )


class TestAllAccounts:
    def test_defaults_are_claude_and_codex(self) -> None:
        assert [a.name for a in all_accounts(Settings())] == ["claude", "codex", "antigravity"]

    def test_extra_claude_account_sits_between_claude_and_codex(self) -> None:
        names = [a.name for a in all_accounts(work_settings())]
        assert names == ["claude", "claude-work", "codex", "antigravity"]

    def test_extra_account_fields(self) -> None:
        account = all_accounts(work_settings())[1]
        assert account.kind == "claude"
        assert account.display_name == "Claude Code · Work"
        assert account.badge == "W"
        assert account.config_dir == Path("C:/x/.claude-work")
        assert account.enabled is True

    def test_default_accounts_have_no_badge(self) -> None:
        assert [a.badge for a in all_accounts(Settings())] == [None, None, None]

    def test_explicit_badge_is_one_uppercase_letter(self) -> None:
        assert all_accounts(work_settings(badge="altar"))[1].badge == "A"

    def test_label_is_slugged_into_the_name(self) -> None:
        settings = Settings(
            claude_accounts=[{"label": "My Work Acc", "config_dir": "C:/x"}]
        )
        assert all_accounts(settings)[1].name == "claude-my-work-acc"

    @pytest.mark.parametrize(
        "entry",
        [
            {"config_dir": "C:/x"},
            {"label": "Work"},
            {"label": "Work", "config_dir": ""},
            {"label": "!!!", "config_dir": "C:/x"},
            "not a dict",
        ],
        ids=["no-label", "no-dir", "empty-dir", "unusable-label", "not-a-dict"],
    )
    def test_invalid_entries_are_skipped(self, entry: object) -> None:
        settings = Settings(claude_accounts=[entry])
        assert [a.name for a in all_accounts(settings)] == ["claude", "codex", "antigravity"]

    def test_duplicate_names_keep_the_first(self) -> None:
        settings = Settings(
            claude_accounts=[
                {"label": "Work", "config_dir": "C:/a"},
                {"label": "work", "config_dir": "C:/b"},
            ]
        )
        extras = [a for a in all_accounts(settings) if a.name == "claude-work"]
        assert [a.config_dir for a in extras] == [Path("C:/a")]

    def test_non_list_setting_is_ignored(self) -> None:
        settings = Settings(claude_accounts="oops")  # type: ignore[arg-type]
        assert [a.name for a in all_accounts(settings)] == ["claude", "codex", "antigravity"]


class TestEnabled:
    def test_disabled_extra_account_is_not_enabled(self) -> None:
        names = [a.name for a in enabled_accounts(work_settings(enabled=False))]
        assert names == ["claude", "codex"]

    def test_set_enabled_writes_the_extra_entry(self) -> None:
        settings = work_settings()
        set_enabled(settings, "claude-work", False)
        assert settings.claude_accounts[0]["enabled"] is False

    def test_set_enabled_writes_the_default_flags(self) -> None:
        settings = Settings()
        set_enabled(settings, "claude", False)
        set_enabled(settings, "codex", False)
        assert (settings.claude_enabled, settings.codex_enabled) == (False, False)

    def test_extra_accounts_survive_a_settings_roundtrip(self, tmp_path: Path) -> None:
        path = tmp_path / "settings.json"
        save(work_settings(badge="A"), path)
        assert [a.name for a in all_accounts(load(path))][1] == "claude-work"


class TestMakeProvider:
    def test_extra_account_gets_its_own_claude_provider(self) -> None:
        provider = make_provider(all_accounts(work_settings())[1])
        assert isinstance(provider, ClaudeProvider)
        assert provider.name == "claude-work"
        assert provider._credentials_path == Path("C:/x/.claude-work/.credentials.json")

    def test_codex_account_gets_codex_provider(self) -> None:
        assert isinstance(make_provider(all_accounts(Settings())[-2]), CodexProvider)

    def test_antigravity_account_gets_antigravity_provider(self) -> None:
        assert isinstance(make_provider(all_accounts(Settings())[-1]), AntigravityProvider)

    def test_antigravity_is_off_by_default(self) -> None:
        assert "antigravity" not in [a.name for a in enabled_accounts(Settings())]

    def test_set_enabled_writes_the_antigravity_flag(self) -> None:
        settings = Settings()
        set_enabled(settings, "antigravity", True)
        assert settings.antigravity_enabled is True


class TestDiscovery:
    @pytest.fixture
    def home(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        for name, signed_in in ((".claude-work", True), (".claude-my-side", True),
                                (".claude-old", False), (".claude", True)):
            directory = tmp_path / name
            directory.mkdir()
            if signed_in:
                (directory / ".credentials.json").write_text("{}", encoding="utf-8")
        (tmp_path / ".claude-file").write_text("", encoding="utf-8")
        found = accounts_mod.discover_claude_dirs(tmp_path)
        monkeypatch.setattr(accounts_mod, "discover_claude_dirs", lambda home=None: found)
        return tmp_path

    def test_finds_signed_in_claude_dirs_only(self, home: Path) -> None:
        found = accounts_mod.discover_claude_dirs()
        assert [p.name for p in found] == [".claude-my-side", ".claude-work"]

    def test_discovered_dirs_become_labelled_accounts(self, home: Path) -> None:
        extras = [a for a in all_accounts(Settings()) if a.config_dir is not None]
        assert [(a.name, a.display_name, a.badge) for a in extras] == [
            ("claude-my-side", "Claude Code · My Side", "M"),
            ("claude-work", "Claude Code · Work", "W"),
        ]

    def test_explicit_entry_overrides_a_discovered_dir(self, home: Path) -> None:
        entry = {"label": "Firma", "config_dir": str(home / ".claude-work"), "badge": "F"}
        names = [a.name for a in all_accounts(Settings(claude_accounts=[entry]))]
        assert "claude-firma" in names and "claude-work" not in names

    def test_disabling_a_discovered_account_pins_it_in_settings(self, home: Path) -> None:
        settings = Settings()
        set_enabled(settings, "claude-work", False)
        assert settings.claude_accounts == [
            {"label": "Work", "config_dir": str(home / ".claude-work"), "enabled": False}
        ]
        assert "claude-work" not in [a.name for a in enabled_accounts(settings)]
        assert "claude-work" in [a.name for a in all_accounts(settings)]
