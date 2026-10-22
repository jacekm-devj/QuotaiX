"""The accounts QuotaiX polls, in display order — the one place that knows them.

The default Claude Code account, Codex and Antigravity are always known and
toggled by ``claude_enabled`` / ``codex_enabled`` / ``antigravity_enabled``.

Further Claude subscriptions each live in their own CLI config dir (the one
the CLI was started with via ``CLAUDE_CONFIG_DIR``) and are found on their
own: every ``~/.claude-<name>`` holding a ``.credentials.json`` is an account
labelled after ``<name>`` (``.claude-work`` -> "Work"). Discovery runs once
per process, so a newly signed-in dir appears after a restart.

``Settings.claude_accounts`` refines that, keyed by ``config_dir``: it renames
or hides a discovered dir, or adds one that does not follow the naming::

    "claude_accounts": [
      {"label": "Work", "config_dir": "C:/Users/me/.claude-work"}
    ]

Optional keys: ``enabled`` (default true) and ``badge`` (default: the label's
first letter) — the letter drawn on the account's mark, because two Claude
accounts otherwise share the very same Clawd. Toggling a discovered account
from the menu writes such an entry.

The account's ``name`` (``claude-work`` above) is what the poller, the widget
and ``usage.json`` key it by, so it is derived from the label and must be
unique; an entry that would clash with one already listed is skipped.

Like ``settings.py`` this module is pure logic with no Qt dependency.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..providers import AntigravityProvider, ClaudeProvider, CodexProvider, Provider
from .settings import Settings

log = logging.getLogger(__name__)

#: ``~/.claude-<name>`` dirs are candidate accounts; the file marks a signed-in one.
CLAUDE_DIR_PREFIX = ".claude-"
CREDENTIALS_FILE = ".credentials.json"


@dataclass(frozen=True)
class Account:
    """One polled account.

    name         – unique provider id ("claude", "claude-work", "codex")
    kind         – which vendor it is ("claude" | "codex" | "antigravity"): picks the provider
                   class and the product mark
    display_name – shown in the popup, tray tooltip and usage.json
    badge        – letter drawn on the mark; None for the default accounts
    config_dir   – Claude config dir of an extra account; None = the default
    """

    name: str
    kind: str
    display_name: str
    enabled: bool
    badge: str | None = None
    config_dir: Path | None = None


def all_accounts(settings: Settings) -> list[Account]:
    """Every configured account, enabled or not, in display order."""
    accounts = [
        Account(
            ClaudeProvider.name,
            "claude",
            ClaudeProvider.display_name,
            settings.claude_enabled,
        )
    ]
    for entry in _claude_entries(settings):
        account = _extra_claude_account(entry)
        if account is None:
            continue
        if any(a.name == account.name for a in accounts):
            log.warning("duplicate Claude account %r — skipped", account.name)
            continue
        accounts.append(account)
    accounts.append(
        Account(
            CodexProvider.name, "codex", CodexProvider.display_name, settings.codex_enabled
        )
    )
    accounts.append(
        Account(
            AntigravityProvider.name,
            "antigravity",
            AntigravityProvider.display_name,
            settings.antigravity_enabled,
        )
    )
    return accounts


def enabled_accounts(settings: Settings) -> list[Account]:
    return [a for a in all_accounts(settings) if a.enabled]


def set_enabled(settings: Settings, name: str, enabled: bool) -> None:
    """Toggle an account by name, writing to wherever its flag lives."""
    if name == ClaudeProvider.name:
        settings.claude_enabled = enabled
    elif name == CodexProvider.name:
        settings.codex_enabled = enabled
    elif name == AntigravityProvider.name:
        settings.antigravity_enabled = enabled
    else:
        for entry in _account_entries(settings):
            account = _extra_claude_account(entry)
            if account is not None and account.name == name:
                entry["enabled"] = enabled
                return
        # A discovered dir with no entry yet: pin it, carrying the flag.
        for entry in _claude_entries(settings):
            account = _extra_claude_account(entry)
            if account is not None and account.name == name:
                if not isinstance(settings.claude_accounts, list):
                    settings.claude_accounts = []
                settings.claude_accounts.append({**entry, "enabled": enabled})
                return


def make_provider(account: Account) -> Provider:
    if account.kind == "codex":
        return CodexProvider()
    if account.kind == "antigravity":
        return AntigravityProvider()
    return ClaudeProvider(
        config_dir=account.config_dir,
        name=account.name,
        display_name=account.display_name,
    )


def discover_claude_dirs(home: Path | None = None) -> list[Path]:
    """Return the signed-in ``~/.claude-<name>`` dirs, sorted by name."""
    return list(_discover_cached(home or Path.home()))


@lru_cache(maxsize=None)
def _discover_cached(home: Path) -> tuple[Path, ...]:
    try:
        candidates = sorted(home.glob(f"{CLAUDE_DIR_PREFIX}*"))
    except OSError:
        return ()
    return tuple(
        path
        for path in candidates
        if path.is_dir() and (path / CREDENTIALS_FILE).is_file()
    )


def _label_from_dir(path: Path) -> str:
    """``.claude-my-work`` -> "My Work"."""
    name = path.name[len(CLAUDE_DIR_PREFIX):]
    return " ".join(part.capitalize() for part in re.split(r"[-_. ]+", name) if part)


def _same_dir(a: str | Path, b: str | Path) -> bool:
    def norm(path: str | Path) -> str:
        return os.path.normcase(os.path.abspath(Path(path).expanduser()))

    return norm(a) == norm(b)


def _claude_entries(settings: Settings) -> list[dict[str, Any]]:
    """Explicit entries first, then every discovered dir none of them covers."""
    entries = _account_entries(settings)
    configured = [e.get("config_dir") for e in entries if isinstance(e.get("config_dir"), str)]
    for path in discover_claude_dirs():
        if any(_same_dir(path, c) for c in configured):
            continue
        label = _label_from_dir(path)
        if label:
            entries.append({"label": label, "config_dir": str(path)})
    return entries


def _account_entries(settings: Settings) -> list[dict[str, Any]]:
    """The raw ``claude_accounts`` dicts, ignoring anything that is not one."""
    entries = settings.claude_accounts
    if not isinstance(entries, list):
        return []
    return [entry for entry in entries if isinstance(entry, dict)]


def _extra_claude_account(entry: dict[str, Any]) -> Account | None:
    label = entry.get("label")
    config_dir = entry.get("config_dir")
    if not isinstance(label, str) or not isinstance(config_dir, str) or not config_dir:
        log.warning("Claude account entry needs a label and a config_dir — skipped")
        return None
    slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")
    if not slug:
        log.warning("Claude account label %r has no usable characters — skipped", label)
        return None
    badge = entry.get("badge")
    if not isinstance(badge, str) or not badge.strip():
        badge = slug[0]
    return Account(
        name=f"{ClaudeProvider.name}-{slug}",
        kind="claude",
        display_name=f"{ClaudeProvider.display_name} · {label}",
        enabled=entry.get("enabled", True) is not False,
        badge=badge.strip()[0].upper(),
        config_dir=Path(config_dir).expanduser(),
    )
