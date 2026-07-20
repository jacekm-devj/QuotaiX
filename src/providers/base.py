"""Shared interface for usage providers.

This module is the heart of QuotaiX's logic and deliberately does NOT depend
on Qt or win32 — it will be ported 1:1 to Swift for the iOS version. Keep
only pure data models and the provider contract here.

Provider contract
-----------------
A provider reads the local CLI credentials (never writes them), queries its
vendor's usage endpoint and returns a ``UsageSnapshot``:

* ``session`` — the short billing window (Claude: 5h, Codex: session window),
* ``weekly`` — the long window (Claude: 7 days, Codex: weekly),
* each window carries a 0–100 usage percentage and a reset time (UTC).

Errors are signalled with exceptions from the ``ProviderError`` hierarchy —
the UI maps them onto widget states ("sign in", "?", retry with backoff) and
never crashes.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


#: Past this distance a countdown stops being readable and a date serves
#: better. See ``UsageWindow.reset_text``.
DATE_THRESHOLD_S = 24 * 3600


class ProviderError(Exception):
    """Base provider error. The message MUST NOT contain secrets."""


class NoCredentialsError(ProviderError):
    """Credentials file missing — the user has not signed in to the CLI."""


class AuthRequiredError(ProviderError):
    """Endpoint rejected the token (401/403) — signing in again is required."""


class TokenExpiredError(ProviderError):
    """Token expired and the local CLI failed to refresh it."""


class RequestFailedError(ProviderError):
    """Network error or unparsable response."""


@dataclass(frozen=True)
class UsageWindow:
    """A single billing window (e.g. 5h or 7d).

    percent   – window usage in percent (0.0–100.0); None = no data
    resets_at – window reset time in UTC; None = not reported by the endpoint
    """

    percent: float | None = None
    resets_at: datetime | None = None

    def remaining(self, now: datetime | None = None) -> float | None:
        """Return seconds until reset (0 once past), None when no data."""
        if self.resets_at is None:
            return None
        now = now or datetime.now(timezone.utc)
        return max(0.0, (self.resets_at - now).total_seconds())

    def countdown_text(self, now: datetime | None = None) -> str:
        """Return an ``hh:mm`` countdown to reset; empty string when no data."""
        secs = self.remaining(now)
        if secs is None:
            return ""
        total_minutes = int(secs) // 60
        hours, minutes = divmod(total_minutes, 60)
        return f"{hours:02d}:{minutes:02d}"

    def reset_text(self, now: datetime | None = None) -> str:
        """Return the reset moment phrased the way a human reads it.

        Within a day, a countdown answers the real question ("can I finish
        this task?"), so we keep ``hh:mm``. Beyond a day it stops meaning
        anything — a weekly window reads ``167:22``, which nobody converts to
        "Friday lunchtime" in their head — so we switch to the local weekday
        and clock time instead.

        The threshold therefore falls exactly where the countdown starts to
        matter: a window still shows a date while it is far away, and turns
        into a ticking clock on its final day. Empty string when no data.
        """
        secs = self.remaining(now)
        if secs is None or self.resets_at is None:
            return ""
        if secs <= DATE_THRESHOLD_S:
            return self.countdown_text(now)
        return self.resets_at.astimezone().strftime("%a %H:%M")


@dataclass(frozen=True)
class ScopedUsage:
    """A usage window that applies to one model, not the whole account.

    Claude Code exposes per-model weekly caps (e.g. a separate Fable limit)
    alongside the account-wide session and weekly windows. ``label`` is the
    model's display name exactly as the vendor reports it — never hard-coded,
    so a cap the vendor adds later appears on its own.
    """

    label: str
    window: UsageWindow


@dataclass(frozen=True)
class UsageSnapshot:
    """A complete reading of one provider's limits at a point in time."""

    provider: str  # identifier: "claude" | "codex"
    session: UsageWindow = field(default_factory=UsageWindow)
    weekly: UsageWindow = field(default_factory=UsageWindow)
    #: Per-model limits reported on top of session/weekly (e.g. Claude's
    #: separate Fable weekly cap). Empty when none are reported — including
    #: the Messages API fallback, which carries no per-model data.
    scoped: tuple[ScopedUsage, ...] = ()
    fetched_at: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    #: Credits the vendor granted that reset a limit window early ("banked
    #: resets"). Codex grants them; Claude has no equivalent.
    #:
    #: None and 0 mean different things and the UI must not conflate them:
    #: None = this provider does not report the concept, so say nothing;
    #: 0 = it does, and you have none left.
    reset_credits: int | None = None
    raw: dict[str, Any] | None = None  # raw response, for --diagnose


class Provider(abc.ABC):
    """Usage provider interface."""

    #: technical identifier ("claude", "codex")
    name: str
    #: name shown in the UI ("Claude Code", "Codex")
    display_name: str

    @abc.abstractmethod
    def fetch(self) -> UsageSnapshot:
        """Fetch the current limit state.

        Raises:
            NoCredentialsError: credentials file missing (not signed in).
            AuthRequiredError: token rejected, CLI refresh did not help.
            TokenExpiredError: token expired and could not be refreshed.
            RequestFailedError: network or parsing error.
        """


def parse_iso8601(value: str | None) -> datetime | None:
    """Parse an ISO 8601 timestamp (e.g. ``2026-03-05T08:00:00.321598+00:00``).

    Return a datetime in UTC, or None. A value without a timezone is treated
    as UTC.
    """
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def parse_unix_timestamp(value: int | float | None) -> datetime | None:
    """Convert unix epoch (seconds) to a UTC datetime; None when missing/negative."""
    if value is None or value < 0:
        return None
    return datetime.fromtimestamp(value, tz=timezone.utc)
