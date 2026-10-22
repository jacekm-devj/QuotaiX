"""Shared test setup."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.core import accounts


@pytest.fixture(autouse=True)
def no_claude_dir_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the developer's own ``~/.claude-*`` dirs out of every test.

    Without this, a test's account list depends on which Claude subscriptions
    the machine running it happens to be signed in to. Discovery itself stays
    testable by passing an explicit ``home``.
    """
    real = accounts.discover_claude_dirs

    def discover(home: Path | None = None) -> list[Path]:
        return real(home) if home is not None else []

    monkeypatch.setattr(accounts, "discover_claude_dirs", discover)
