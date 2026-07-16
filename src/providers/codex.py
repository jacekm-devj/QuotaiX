"""Provider OpenAI Codex.

Źródło danych (patrz SPEC.md — twarde wymaganie):

* Credentiale: ``$CODEX_HOME/auth.json``, fallback ``~/.codex/auth.json``:
  ``{"tokens": {"access_token": "...", "account_id": "..."}}``.
  Plik zapisuje wyłącznie Codex CLI; my go tylko czytamy.
* Usage: ``GET https://chatgpt.com/backend-api/wham/usage`` z nagłówkami
  ``Authorization: Bearer <token>``, ``ChatGPT-Account-Id: <account_id>``
  (jeśli znany) i ``User-Agent: codex-cli``. Odpowiedź::

      {"rate_limit": {
          "primary_window":   {"used_percent": 12.5, "reset_at": 1700000000},
          "secondary_window": {"used_percent":  3.0, "reset_at": 1700400000}}}

  ``primary_window`` = okno sesyjne (odpowiednik 5h), ``secondary_window`` =
  okno tygodniowe; ``reset_at`` w sekundach unix.
* Wygasły token (401/403): odpalamy lokalnie ``codex exec .`` — CLI samo
  robi refresh i nadpisuje auth.json — po czym czytamy plik ponownie.

Format wyciągnięty z CodeZeno/Claude-Code-Usage-Monitor (src/poller.rs)
i steipete/CodexBar (docs/codex-oauth.md).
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


@dataclass(frozen=True)
class CodexCredentials:
    """Token odczytany z auth.json. Nigdy nie loguj access_token."""

    access_token: str
    account_id: str | None
    source: Path


def default_auth_path() -> Path:
    codex_home = os.environ.get("CODEX_HOME")
    if codex_home:
        return Path(codex_home) / "auth.json"
    return Path.home() / ".codex" / "auth.json"


def parse_auth_file(content: str, source: Path) -> CodexCredentials | None:
    """Parsuje zawartość auth.json; None gdy struktura nieznana/pusta."""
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


def parse_usage_response(data: Mapping[str, Any]) -> tuple[UsageWindow, UsageWindow]:
    """Parsuje odpowiedź wham/usage -> (okno sesyjne, okno tygodniowe)."""

    def window(raw: Any) -> UsageWindow:
        if not isinstance(raw, Mapping):
            return UsageWindow()
        used = raw.get("used_percent")
        percent = float(used) if isinstance(used, (int, float)) else None
        reset_at = raw.get("reset_at")
        resets = parse_unix_timestamp(reset_at) if isinstance(reset_at, (int, float)) else None
        return UsageWindow(percent=percent, resets_at=resets)

    rate_limit = data.get("rate_limit")
    if not isinstance(rate_limit, Mapping):
        return UsageWindow(), UsageWindow()
    return window(rate_limit.get("primary_window")), window(rate_limit.get("secondary_window"))


def _resolve_cli_command() -> list[str]:
    if sys.platform == "win32":
        return ["cmd.exe", "/c", "codex.cmd", "exec", "."]
    return ["codex", "exec", "."]


def cli_refresh_token() -> None:
    """Odpala lokalne Codex CLI, żeby samo odświeżyło token w auth.json."""
    cmd = _resolve_cli_command()
    log.info("odświeżam token Codex przez CLI: %s", cmd[0])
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
        log.warning("refresh tokenu Codex przez CLI nie powiódł się: %s", error)


class CodexProvider(Provider):
    """Provider limitów OpenAI Codex (okno sesyjne i tygodniowe)."""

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
            log.warning("nieznana struktura pliku auth.json: %s", self._auth_path)
        return creds

    def fetch(self) -> UsageSnapshot:
        creds = self._read_credentials()
        if creds is None:
            raise NoCredentialsError(
                "brak credentiali Codex — zaloguj się przez `codex` w terminalu"
            )
        try:
            return self._fetch_usage(creds)
        except AuthRequiredError:
            # Token odrzucony: CLI robi refresh, my czytamy plik ponownie.
            log.info("token Codex odrzucony — próbuję odświeżyć przez CLI")
            cli_refresh_token()
            refreshed = self._read_credentials()
            if refreshed is None:
                raise TokenExpiredError(
                    "token Codex wygasł i CLI nie odświeżyło go — uruchom `codex`"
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
            raise RequestFailedError(f"endpoint usage Codex: błąd sieci: {type(error).__name__}")
        if response.status_code in (401, 403):
            raise AuthRequiredError(
                f"endpoint usage Codex zwrócił {response.status_code}"
            )
        if response.status_code != 200:
            raise RequestFailedError(f"endpoint usage Codex zwrócił {response.status_code}")
        try:
            data = response.json()
        except ValueError:
            raise RequestFailedError("endpoint usage Codex: nieparsowalny JSON")
        session, weekly = parse_usage_response(data)
        return UsageSnapshot(provider=self.name, session=session, weekly=weekly, raw=data)
