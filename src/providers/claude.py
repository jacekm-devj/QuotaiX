"""Provider Claude Code.

Źródło danych (patrz SPEC.md — twarde wymaganie):

* Credentiale: ``~/.claude/.credentials.json`` — klucz ``claudeAiOauth``:
  ``{"claudeAiOauth": {"accessToken": "...", "expiresAt": 1700000000000}}``
  (``expiresAt`` w milisekundach unix). Plik zapisuje wyłącznie Claude CLI;
  my go tylko czytamy.
* Usage: ``GET https://api.anthropic.com/api/oauth/usage`` z nagłówkami
  ``Authorization: Bearer <token>`` i ``anthropic-beta: oauth-2025-04-20``.
  Odpowiedź: ``{"five_hour": {"utilization": 12.5, "resets_at": "<iso>"},
  "seven_day": {...}}`` — ``utilization`` już w procentach.
* Fallback: ``POST https://api.anthropic.com/v1/messages`` (max_tokens=1)
  i odczyt nagłówków ``anthropic-ratelimit-unified-5h-utilization`` (ułamek
  0–1!), ``...-5h-reset`` (unix s), analogicznie ``7d``, oraz
  ``...-status`` / ``...-representative-claim`` przy odrzuceniu.
* Wygasły token: odpalamy lokalnie ``claude -p .`` (CLI samo robi refresh
  i nadpisuje plik), po czym czytamy plik ponownie. Nigdy nie odświeżamy
  tokenu samodzielnie i nigdy nie zapisujemy credentiali.

Format wyciągnięty z CodeZeno/Claude-Code-Usage-Monitor (src/poller.rs).
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import time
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
    parse_iso8601,
    parse_unix_timestamp,
)

log = logging.getLogger(__name__)

USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
MESSAGES_URL = "https://api.anthropic.com/v1/messages"
OAUTH_BETA_HEADER = "oauth-2025-04-20"
ANTHROPIC_VERSION = "2023-06-01"
HTTP_TIMEOUT_S = 30
CLI_REFRESH_TIMEOUT_S = 30

# Tani model do fallbacku przez Messages API (interesują nas tylko nagłówki).
MODEL_FALLBACK_CHAIN = ("claude-3-haiku-20240307", "claude-haiku-4-5-20251001")

# Flaga Windows: nie otwieraj okna konsoli przy wołaniu CLI.
CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


@dataclass(frozen=True)
class ClaudeCredentials:
    """Token OAuth odczytany z pliku CLI. Nigdy nie loguj access_token."""

    access_token: str
    expires_at_ms: int | None  # unix epoch w milisekundach
    source: Path
    # Nazwa dystrybucji WSL, z której pochodzą credentiale; None = plik Windows.
    wsl_distro: str | None = None

    def is_expired(self, now_ms: int | None = None) -> bool:
        if self.expires_at_ms is None:
            return False
        now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
        return now_ms >= self.expires_at_ms


def default_credentials_path() -> Path:
    return Path.home() / ".claude" / ".credentials.json"


def parse_credentials(
    content: str, source: Path, wsl_distro: str | None = None
) -> ClaudeCredentials | None:
    """Parsuje zawartość .credentials.json; None gdy struktura nieznana."""
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        return None
    oauth = data.get("claudeAiOauth")
    if not isinstance(oauth, dict):
        return None
    token = oauth.get("accessToken")
    if not isinstance(token, str) or not token:
        return None
    expires = oauth.get("expiresAt")
    expires_ms = int(expires) if isinstance(expires, (int, float)) else None
    return ClaudeCredentials(
        access_token=token,
        expires_at_ms=expires_ms,
        source=source,
        wsl_distro=wsl_distro,
    )


# -- WSL (etap 4) -----------------------------------------------------------
#
# Gdy brak credentiali na Windows, szukamy ich w dystrybucjach WSL —
# `wsl.exe -d <distro> cat ~/.claude/.credentials.json`. `wsl.exe -l -q`
# wypisuje nazwy w UTF-16LE, stąd dedykowany dekoder.


def decode_wsl_text(data: bytes) -> str:
    """Dekoduje wyjście wsl.exe (UTF-16LE z/bez BOM albo UTF-8)."""
    if not data:
        return ""
    if data.startswith(b"\xff\xfe"):
        return data[2:].decode("utf-16-le", errors="replace")
    # Heurystyka: dużo bajtów zerowych na nieparzystych pozycjach = UTF-16LE.
    sample = data[:128]
    if len(sample) >= 2:
        zero_high = sum(1 for i in range(1, len(sample), 2) if sample[i] == 0)
        if zero_high * 2 >= len(sample) // 2:
            return data.decode("utf-16-le", errors="replace")
    return data.decode("utf-8", errors="replace")


def list_wsl_distros(timeout_s: float = 5.0) -> list[str]:
    """Nazwy zainstalowanych dystrybucji WSL (pusta lista poza Windows)."""
    if sys.platform != "win32":
        return []
    try:
        result = subprocess.run(
            ["wsl.exe", "-l", "-q"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout_s,
            creationflags=CREATE_NO_WINDOW,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if result.returncode != 0:
        return []
    text = decode_wsl_text(result.stdout)
    return [line.strip() for line in text.splitlines() if line.strip()]


def read_wsl_credentials(distro: str, timeout_s: float = 5.0) -> ClaudeCredentials | None:
    """Czyta ~/.claude/.credentials.json wewnątrz dystrybucji WSL."""
    try:
        result = subprocess.run(
            ["wsl.exe", "-d", distro, "--", "sh", "-lc",
             "cat ~/.claude/.credentials.json"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout_s,
            creationflags=CREATE_NO_WINDOW,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    content = result.stdout.decode("utf-8", errors="replace")
    pseudo_path = Path(f"//wsl$/{distro}/~/.claude/.credentials.json")
    return parse_credentials(content, pseudo_path, wsl_distro=distro)


def cli_refresh_token_wsl(distro: str) -> None:
    """Refresh tokenu przez `claude -p .` uruchomione wewnątrz WSL."""
    log.info("odświeżam token Claude przez CLI w WSL (%s)", distro)
    script = (
        "if command -v claude >/dev/null 2>&1; then claude -p .; "
        'elif [ -x "$HOME/.local/bin/claude" ]; then "$HOME/.local/bin/claude" -p .; '
        "else exit 127; fi"
    )
    try:
        subprocess.run(
            ["wsl.exe", "-d", distro, "--", "bash", "-lic", script],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=CLI_REFRESH_TIMEOUT_S,
            creationflags=CREATE_NO_WINDOW,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        log.warning("refresh tokenu Claude w WSL nieudany: %s", error)


def parse_usage_response(data: Mapping[str, Any]) -> tuple[UsageWindow, UsageWindow]:
    """Parsuje odpowiedź /api/oauth/usage -> (okno 5h, okno 7d)."""

    def window(bucket: Any) -> UsageWindow:
        if not isinstance(bucket, Mapping):
            return UsageWindow()
        utilization = bucket.get("utilization")
        percent = float(utilization) if isinstance(utilization, (int, float)) else None
        return UsageWindow(percent=percent, resets_at=parse_iso8601(bucket.get("resets_at")))

    return window(data.get("five_hour")), window(data.get("seven_day"))


def parse_rate_limit_headers(headers: Mapping[str, str]) -> tuple[UsageWindow, UsageWindow]:
    """Parsuje nagłówki rate-limit z Messages API -> (okno 5h, okno 7d).

    Uwaga: nagłówki ``*-utilization`` są ułamkiem 0–1 (inaczej niż endpoint
    usage, który zwraca procenty). ``*-reset`` to unix epoch w sekundach.
    """

    def header_float(name: str) -> float | None:
        value = headers.get(name)
        if value is None:
            return None
        try:
            return float(value)
        except ValueError:
            return None

    def header_int(name: str) -> int | None:
        value = headers.get(name)
        if value is None:
            return None
        try:
            return int(value)
        except ValueError:
            return None

    session_util = header_float("anthropic-ratelimit-unified-5h-utilization")
    weekly_util = header_float("anthropic-ratelimit-unified-7d-utilization")
    session_pct = session_util * 100.0 if session_util is not None else 0.0
    weekly_pct = weekly_util * 100.0 if weekly_util is not None else 0.0
    session_reset = parse_unix_timestamp(header_int("anthropic-ratelimit-unified-5h-reset"))
    weekly_reset = parse_unix_timestamp(header_int("anthropic-ratelimit-unified-7d-reset"))

    # Przy pełnym odrzuceniu (status=rejected) nagłówki utilization potrafią
    # być zerowe — reprezentatywne okno traktujemy wtedy jako 100%.
    if session_pct == 0.0 and weekly_pct == 0.0:
        if headers.get("anthropic-ratelimit-unified-status") == "rejected":
            claim = headers.get("anthropic-ratelimit-unified-representative-claim")
            if claim == "five_hour":
                session_pct = 100.0
            elif claim == "seven_day":
                weekly_pct = 100.0
        if session_reset is None:
            session_reset = parse_unix_timestamp(
                header_int("anthropic-ratelimit-unified-reset")
            )

    return (
        UsageWindow(percent=session_pct, resets_at=session_reset),
        UsageWindow(percent=weekly_pct, resets_at=weekly_reset),
    )


def _resolve_cli_command() -> list[str]:
    """Polecenie uruchamiające Claude CLI (na Windows npm instaluje .cmd)."""
    if sys.platform == "win32":
        return ["cmd.exe", "/c", "claude.cmd", "-p", "."]
    return ["claude", "-p", "."]


def cli_refresh_token() -> None:
    """Odpala lokalne Claude CLI z minimalnym promptem, żeby CLI samo
    odświeżyło token OAuth i nadpisało .credentials.json. Best-effort —
    porażka jest logowana, wynik oceniamy ponownym odczytem pliku."""
    cmd = _resolve_cli_command()
    log.info("odświeżam token Claude przez CLI: %s", cmd[0])
    try:
        env_overrides = {"CLAUDECODE": "", "CLAUDE_CODE_ENTRYPOINT": ""}
        import os

        env = {k: v for k, v in os.environ.items() if k not in env_overrides}
        subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=CLI_REFRESH_TIMEOUT_S,
            creationflags=CREATE_NO_WINDOW,
            env=env,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        log.warning("refresh tokenu Claude przez CLI nie powiódł się: %s", error)


class ClaudeProvider(Provider):
    """Provider limitów Claude Code (okna 5h i 7d)."""

    name = "claude"
    display_name = "Claude Code"

    def __init__(self, credentials_path: Path | None = None) -> None:
        self._credentials_path = credentials_path or default_credentials_path()

    # -- credentiale ---------------------------------------------------

    def _read_credentials(self) -> ClaudeCredentials | None:
        path = self._credentials_path
        try:
            content = path.read_text(encoding="utf-8")
        except OSError:
            return self._read_wsl_credentials()
        creds = parse_credentials(content, path)
        if creds is None:
            log.warning("nieznana struktura pliku credentiali: %s", path)
        return creds

    def _read_wsl_credentials(self) -> ClaudeCredentials | None:
        """Fallback: pierwsze poprawne credentiale z dystrybucji WSL."""
        for distro in list_wsl_distros():
            creds = read_wsl_credentials(distro)
            if creds is not None:
                return creds
        return None

    def _credentials_or_raise(self) -> ClaudeCredentials:
        creds = self._read_credentials()
        if creds is None:
            raise NoCredentialsError(
                "brak credentiali Claude — zaloguj się przez `claude` w terminalu"
            )
        if creds.is_expired():
            log.info("token Claude wygasł — próbuję odświeżyć przez CLI")
            if creds.wsl_distro:
                cli_refresh_token_wsl(creds.wsl_distro)
            else:
                cli_refresh_token()
            creds = self._read_credentials()
            if creds is None or creds.is_expired():
                raise TokenExpiredError(
                    "token Claude wygasł i CLI nie odświeżyło go — uruchom `claude`"
                )
        return creds

    # -- HTTP ----------------------------------------------------------

    def fetch(self) -> UsageSnapshot:
        creds = self._credentials_or_raise()
        try:
            return self._fetch_usage_endpoint(creds.access_token)
        except AuthRequiredError:
            raise
        except RequestFailedError:
            log.info("endpoint usage niedostępny — fallback na Messages API")
            return self._fetch_via_messages(creds.access_token)

    def _fetch_usage_endpoint(self, token: str) -> UsageSnapshot:
        try:
            response = requests.get(
                USAGE_URL,
                headers={
                    "Authorization": f"Bearer {token}",
                    "anthropic-beta": OAUTH_BETA_HEADER,
                },
                timeout=HTTP_TIMEOUT_S,
            )
        except requests.RequestException as error:
            raise RequestFailedError(f"endpoint usage: błąd sieci: {type(error).__name__}")
        if response.status_code in (401, 403):
            raise AuthRequiredError(
                f"endpoint usage zwrócił {response.status_code} — zaloguj się ponownie"
            )
        if response.status_code != 200:
            raise RequestFailedError(f"endpoint usage zwrócił {response.status_code}")
        try:
            data = response.json()
        except ValueError:
            raise RequestFailedError("endpoint usage: nieparsowalny JSON")
        session, weekly = parse_usage_response(data)
        return UsageSnapshot(provider=self.name, session=session, weekly=weekly, raw=data)

    def _fetch_via_messages(self, token: str) -> UsageSnapshot:
        for model in MODEL_FALLBACK_CHAIN:
            try:
                response = requests.post(
                    MESSAGES_URL,
                    headers={
                        "Authorization": f"Bearer {token}",
                        "anthropic-version": ANTHROPIC_VERSION,
                        "anthropic-beta": OAUTH_BETA_HEADER,
                    },
                    json={
                        "model": model,
                        "max_tokens": 1,
                        "messages": [{"role": "user", "content": "."}],
                    },
                    timeout=HTTP_TIMEOUT_S,
                )
            except requests.RequestException:
                continue
            if response.status_code in (401, 403):
                raise AuthRequiredError(
                    f"Messages API zwróciło {response.status_code} — zaloguj się ponownie"
                )
            headers = response.headers
            if any(
                name in headers
                for name in (
                    "anthropic-ratelimit-unified-5h-utilization",
                    "anthropic-ratelimit-unified-7d-utilization",
                    "anthropic-ratelimit-unified-status",
                )
            ):
                session, weekly = parse_rate_limit_headers(headers)
                return UsageSnapshot(
                    provider=self.name,
                    session=session,
                    weekly=weekly,
                    raw={"headers": dict(headers)},
                )
        raise RequestFailedError("endpoint usage i fallback Messages API zawiodły")
