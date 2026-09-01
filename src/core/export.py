"""Export the current limit state to %APPDATA%/QuotaiX/usage.json.

QuotaiX already asks both providers for their limits once a minute, so other
tools on the machine have no reason to query the vendor endpoints themselves —
they can read the last answer from a file instead. That is what this module
writes: one small JSON document, rewritten after every poll, holding exactly
what the widget shows.

The file is meant to travel (the author's Ulanzi deck plugin reads it from
another machine over a redirected RDP drive), so it carries **no secrets** —
no tokens, no credentials, and none of ``UsageSnapshot.raw``. Only provider
names, percentages and reset times.

Like ``core/settings.py`` this module is pure logic with no Qt dependency.

Format (version 1)
------------------
``providers`` lists only the providers enabled in the settings, in a fixed
order (claude, codex), and ``windows`` lists only the windows a provider
really reports — Codex currently has no 5h window, which is a normal state
and not an error. On a failed poll the entry keeps the last known windows
together with the ``fetchedAt`` of that last successful read, so a consumer
can show them greyed out the way the taskbar widget does.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..providers import (
    AuthRequiredError,
    ClaudeProvider,
    CodexProvider,
    NoCredentialsError,
    ProviderError,
    RequestFailedError,
    TokenExpiredError,
    UsageSnapshot,
    UsageWindow,
)
from .settings import Settings, settings_dir

log = logging.getLogger(__name__)

#: Bumped only on a breaking change — consumers ignore unknown fields, so
#: adding one does not need a new version.
FORMAT_VERSION = 1

#: Providers in the order they appear in the file, with their display names.
PROVIDER_LABELS: tuple[tuple[str, str], ...] = (
    (ClaudeProvider.name, ClaudeProvider.display_name),
    (CodexProvider.name, CodexProvider.display_name),
)

#: The two account-wide windows, as ``(snapshot attribute, key, label)``.
WINDOW_LABELS: tuple[tuple[str, str, str], ...] = (
    ("session", "session", "5h"),
    ("weekly", "weekly", "7d"),
)

#: Exception type to the error code written to the file. Ordered from the most
#: specific to the least, so subclasses map onto their own code.
ERROR_CODES: tuple[tuple[type[ProviderError], str], ...] = (
    (NoCredentialsError, "no_credentials"),
    (AuthRequiredError, "auth_required"),
    (TokenExpiredError, "token_expired"),
    (RequestFailedError, "request_failed"),
)


def usage_path() -> Path:
    return settings_dir() / "usage.json"


def build_payload(
    snapshots: Mapping[str, UsageSnapshot],
    errors: Mapping[str, ProviderError],
    settings: Settings,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build the JSON document describing the current limit state.

    Args:
        snapshots: last successful reading per provider name.
        errors: last error per provider name; a provider absent here is ok.
        settings: used only to tell which providers are enabled.
        now: timestamp written as ``updatedAt``; defaults to the current time.

    Returns:
        A JSON-serialisable dict in the version 1 format.
    """
    now = now or datetime.now(timezone.utc)
    enabled = _enabled_provider_names(settings)
    providers = [
        _provider_entry(name, label, snapshots.get(name), errors.get(name))
        for name, label in PROVIDER_LABELS
        if name in enabled
    ]
    return {
        "version": FORMAT_VERSION,
        "updatedAt": _iso_z(now),
        "providers": providers,
    }


def write_payload(payload: Mapping[str, Any], path: Path | None = None) -> None:
    """Write the payload atomically (tmp + replace), like settings.save().

    A consumer polls this file, so it must never observe a half-written one.
    """
    path = path or usage_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _enabled_provider_names(settings: Settings) -> list[str]:
    names: list[str] = []
    if settings.claude_enabled:
        names.append("claude")
    if settings.codex_enabled:
        names.append("codex")
    return names


def _provider_entry(
    name: str,
    label: str,
    snapshot: UsageSnapshot | None,
    error: ProviderError | None,
) -> dict[str, Any]:
    """Describe one provider, keeping the last known values on an error."""
    return {
        "name": name,
        "label": label,
        "ok": error is None,
        "error": _error_code(error) if error is not None else None,
        "errorText": str(error) if error is not None else None,
        "fetchedAt": _iso_z(snapshot.fetched_at) if snapshot is not None else None,
        "windows": _windows(snapshot),
        "scoped": _scoped(snapshot),
        "resetCredits": snapshot.reset_credits if snapshot is not None else None,
    }


def _windows(snapshot: UsageSnapshot | None) -> list[dict[str, Any]]:
    """Return the windows the provider really reports (percent is not None)."""
    if snapshot is None:
        return []
    windows = []
    for attribute, key, label in WINDOW_LABELS:
        window: UsageWindow = getattr(snapshot, attribute)
        entry = _window_entry(window)
        if entry is not None:
            windows.append({"key": key, "label": label, **entry})
    return windows


def _scoped(snapshot: UsageSnapshot | None) -> list[dict[str, Any]]:
    """Return per-model caps (e.g. Claude's separate Fable weekly limit)."""
    if snapshot is None:
        return []
    scoped = []
    for usage in snapshot.scoped:
        entry = _window_entry(usage.window)
        if entry is not None:
            scoped.append({"label": usage.label, **entry})
    return scoped


def _window_entry(window: UsageWindow) -> dict[str, Any] | None:
    """Return percent + reset time of a window, or None when it has no data."""
    if window.percent is None:
        return None
    return {
        "percent": round(min(100.0, max(0.0, float(window.percent))), 1),
        "resetsAt": _iso_z(window.resets_at) if window.resets_at is not None else None,
    }


def _error_code(error: ProviderError) -> str:
    for error_class, code in ERROR_CODES:
        if isinstance(error, error_class):
            return code
    return "unknown"


def _iso_z(moment: datetime) -> str:
    """Format a moment as ISO 8601 in UTC with a ``Z`` suffix, to the second."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
