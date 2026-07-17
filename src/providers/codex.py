"""OpenAI Codex provider.

Data source (see SPEC.md — hard requirement):

* Credentials: ``$CODEX_HOME/auth.json``, fallback ``~/.codex/auth.json``:
  ``{"tokens": {"access_token": "...", "account_id": "..."}}``.
  The file is written exclusively by the Codex CLI; we only read it.
* Usage: ``GET https://chatgpt.com/backend-api/wham/usage`` with headers
  ``Authorization: Bearer <token>``, ``ChatGPT-Account-Id: <account_id>``
  (when known) and ``User-Agent: codex-cli``. Response::

      {"rate_limit": {
          "primary_window":   {"used_percent": 12.5, "reset_at": 1700000000,
                               "limit_window_seconds": 18000},
          "secondary_window": {"used_percent":  3.0, "reset_at": 1700400000,
                               "limit_window_seconds": 604800}}}

  ``reset_at`` is in unix seconds. Do NOT read the slot names as durations —
  see ``parse_usage_response``: which window is which is decided by
  ``limit_window_seconds``, not by the key it arrived under.
* Expired token (401/403): run ``codex exec .`` locally — the CLI refreshes
  the token and rewrites auth.json — then read the file again.

Format derived from CodeZeno/Claude-Code-Usage-Monitor (src/poller.rs)
and steipete/CodexBar (docs/codex-oauth.md).
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import requests

from .base import (
    AuthRequiredError,
    NoCredentialsError,
    Provider,
    RequestFailedError,
    TokenExpiredError,
    UsageSnapshot,
    UsageWindow,
    parse_unix_timestamp,
)

log = logging.getLogger(__name__)

USAGE_URL = "https://chatgpt.com/backend-api/wham/usage"
USER_AGENT = "codex-cli"
HTTP_TIMEOUT_S = 30
CLI_REFRESH_TIMEOUT_S = 30

CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

#: A rate-limit window at or below this length is the short "session" window,
#: anything longer is the weekly one. The real values are 5 h (18 000 s) and
#: 7 d (604 800 s), so the boundary is nowhere near either.
SESSION_WINDOW_MAX_S = 24 * 3600


@dataclass(frozen=True)
class CodexCredentials:
    """Token read from auth.json. Never log access_token."""

    access_token: str
    account_id: str | None
    source: Path


def default_auth_path() -> Path:
    codex_home = os.environ.get("CODEX_HOME")
    if codex_home:
        return Path(codex_home) / "auth.json"
    return Path.home() / ".codex" / "auth.json"


def parse_auth_file(content: str, source: Path) -> CodexCredentials | None:
    """Parse the contents of auth.json; None when the shape is unknown/empty."""
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        return None
    tokens = data.get("tokens")
    if not isinstance(tokens, dict):
        return None
    access_token = tokens.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        return None
    account_id = tokens.get("account_id")
    if not isinstance(account_id, str) or not account_id:
        account_id = None
    return CodexCredentials(access_token=access_token, account_id=account_id, source=source)


def parse_reset_credits(data: Mapping[str, Any]) -> int | None:
    """Count of banked rate-limit resets the account can still spend.

    Codex lets you bank a rate-limit reset and redeem it later, and the usage
    response carries the balance in ``rate_limit_reset_credits``::

        {"rate_limit_reset_credits": {"available_count": 4,
                                      "applicable_available_count": 0}}

    We read ``available_count`` — the documented "how many credits are
    available to spend". The sibling ``applicable_available_count`` is not
    documented anywhere (neither the openai/codex issues asking for these to
    be exposed, nor the tooling that redeems them, mention it), so we do not
    guess at a meaning and surface it as fact.

    Returns None when the response says nothing about credits — meaning "not
    reported", which the UI must not render as "you have 0".
    """
    credits = data.get("rate_limit_reset_credits")
    if not isinstance(credits, Mapping):
        return None
    count = credits.get("available_count")
    if isinstance(count, bool) or not isinstance(count, (int, float)):
        return None
    return max(0, int(count))


def _window_duration_s(raw: Mapping[str, Any]) -> float | None:
    """Length of a rate-limit window in seconds, or None when not reported."""
    seconds = raw.get("limit_window_seconds")
    if isinstance(seconds, (int, float)) and seconds > 0:
        return float(seconds)
    minutes = raw.get("window_minutes")
    if isinstance(minutes, (int, float)) and minutes > 0:
        return float(minutes) * 60.0
    return None


def _parse_window(raw: Mapping[str, Any]) -> UsageWindow:
    used = raw.get("used_percent")
    percent = float(used) if isinstance(used, (int, float)) else None
    reset_at = raw.get("reset_at")
    resets = parse_unix_timestamp(reset_at) if isinstance(reset_at, (int, float)) else None
    return UsageWindow(percent=percent, resets_at=resets)


def parse_usage_response(data: Mapping[str, Any]) -> tuple[UsageWindow, UsageWindow]:
    """Parse the wham/usage response -> (session window, weekly window).

    Each window is filed by the length it reports (``limit_window_seconds``),
    NOT by the slot it arrives in. That distinction matters: in July 2026
    OpenAI removed the 5 h limit on Plus/Business/Pro, and ``primary_window``
    — historically the 5 h window — started carrying the weekly limit
    (``limit_window_seconds: 604800``) with ``secondary_window: null``. Slot
    position is therefore not a reliable signal of duration.

    OpenAI called that removal temporary ("should return once the incident is
    resolved"), so reading the duration also means the 5 h window reappears in
    the session slot by itself, with no code change, whenever it comes back.

    Windows that report no duration fall back to the historical slot meaning
    (primary = session, secondary = weekly). A window absent from the response
    stays empty — the UI then simply does not draw it.
    """
    rate_limit = data.get("rate_limit")
    if not isinstance(rate_limit, Mapping):
        return UsageWindow(), UsageWindow()

    buckets: dict[str, UsageWindow] = {}
    for key, fallback in (("primary_window", "session"), ("secondary_window", "weekly")):
        raw = rate_limit.get(key)
        if not isinstance(raw, Mapping):
            continue
        duration = _window_duration_s(raw)
        if duration is None:
            bucket = fallback
        else:
            bucket = "session" if duration <= SESSION_WINDOW_MAX_S else "weekly"
        buckets[bucket] = _parse_window(raw)

    return buckets.get("session", UsageWindow()), buckets.get("weekly", UsageWindow())


def _resolve_cli_command() -> list[str]:
    if sys.platform == "win32":
        return ["cmd.exe", "/c", "codex.cmd", "exec", "."]
    return ["codex", "exec", "."]


def cli_refresh_token() -> None:
    """Run the local Codex CLI so that it refreshes the token in auth.json."""
    cmd = _resolve_cli_command()
    log.info("refreshing Codex token via CLI: %s", cmd[0])
    try:
        subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=CLI_REFRESH_TIMEOUT_S,
            creationflags=CREATE_NO_WINDOW,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        log.warning("Codex token refresh via CLI failed: %s", error)


class CodexProvider(Provider):
    """OpenAI Codex limits provider (session and weekly windows)."""

    name = "codex"
    display_name = "Codex"

    def __init__(self, auth_path: Path | None = None) -> None:
        self._auth_path = auth_path or default_auth_path()

    def _read_credentials(self) -> CodexCredentials | None:
        try:
            content = self._auth_path.read_text(encoding="utf-8")
        except OSError:
            return None
        creds = parse_auth_file(content, self._auth_path)
        if creds is None:
            log.warning("unknown auth.json file structure: %s", self._auth_path)
        return creds

    def fetch(self) -> UsageSnapshot:
        creds = self._read_credentials()
        if creds is None:
            raise NoCredentialsError(
                "no Codex credentials — sign in by running `codex` in a terminal"
            )
        try:
            return self._fetch_usage(creds)
        except AuthRequiredError:
            # Token rejected: the CLI refreshes it, we read the file again.
            log.info("Codex token rejected — trying to refresh via CLI")
            cli_refresh_token()
            refreshed = self._read_credentials()
            if refreshed is None:
                raise TokenExpiredError(
                    "Codex token expired and the CLI did not refresh it — run `codex`"
                )
            return self._fetch_usage(refreshed)

    def _fetch_usage(self, creds: CodexCredentials) -> UsageSnapshot:
        headers = {
            "Authorization": f"Bearer {creds.access_token}",
            "User-Agent": USER_AGENT,
        }
        if creds.account_id:
            headers["ChatGPT-Account-Id"] = creds.account_id
        try:
            response = requests.get(USAGE_URL, headers=headers, timeout=HTTP_TIMEOUT_S)
        except requests.RequestException as error:
            raise RequestFailedError(f"Codex usage endpoint: network error: {type(error).__name__}")
        if response.status_code in (401, 403):
            raise AuthRequiredError(
                f"Codex usage endpoint returned {response.status_code}"
            )
        if response.status_code != 200:
            raise RequestFailedError(f"Codex usage endpoint returned {response.status_code}")
        try:
            data = response.json()
        except ValueError:
            raise RequestFailedError("Codex usage endpoint: unparsable JSON")
        session, weekly = parse_usage_response(data)
        return UsageSnapshot(
            provider=self.name,
            session=session,
            weekly=weekly,
            reset_credits=parse_reset_credits(data),
            raw=data,
        )
