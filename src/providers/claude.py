"""Claude Code provider.

Data source (see SPEC.md — hard requirement):

* Credentials: ``~/.claude/.credentials.json`` — key ``claudeAiOauth``:
  ``{"claudeAiOauth": {"accessToken": "...", "expiresAt": 1700000000000}}``
  (``expiresAt`` in unix milliseconds). The file is written exclusively by
  the Claude CLI; we only read it.
* Usage: ``GET https://api.anthropic.com/api/oauth/usage`` with headers
  ``Authorization: Bearer <token>`` and ``anthropic-beta: oauth-2025-04-20``.
  Response: ``{"five_hour": {"utilization": 12.5, "resets_at": "<iso>"},
  "seven_day": {...}}`` — ``utilization`` is already a percentage.
* Fallback: ``POST https://api.anthropic.com/v1/messages`` (max_tokens=1) and
  read the ``anthropic-ratelimit-unified-5h-utilization`` (a fraction 0–1!),
  ``...-5h-reset`` (unix s) headers, likewise for ``7d``, plus
  ``...-status`` / ``...-representative-claim`` on rejection.
* Expired token: run ``claude -p .`` locally (the CLI refreshes the token and
  rewrites the file), then read the file again. We never refresh the token
  ourselves and never write credentials.
* A second subscription lives in its own Claude config dir (the CLI's
  ``CLAUDE_CONFIG_DIR``, e.g. ``~/.claude-work``): the same files, read from
  that dir, and the CLI refresh runs with ``CLAUDE_CONFIG_DIR`` pointing at it.

Format derived from CodeZeno/Claude-Code-Usage-Monitor (src/poller.rs).
"""

from __future__ import annotations

import json
import logging
import shutil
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
    ScopedUsage,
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

#: How long to leave the usage endpoint alone after it rate-limits us.
#:
#: That endpoint throttles hard and then stays wedged: once it starts
#: answering 429 it keeps doing so for the rest of the session, with
#: ``retry-after: 0`` and no hint of when it frees up, and continuing to poll
#: is what keeps it shut (anthropics/claude-code#30930, #31637, #31021). Any
#: tool polling it every 30–60 s trips this within minutes.
#:
#: So a 429 is not "retry soon" here — it means stop asking. The Messages API
#: fallback carries us in the meantime, and we re-probe rarely.
USAGE_THROTTLE_COOLDOWN_S = 30 * 60

# Cheap model for the Messages API fallback (we only care about the headers).
MODEL_FALLBACK_CHAIN = ("claude-3-haiku-20240307", "claude-haiku-4-5-20251001")

# Windows flag: do not open a console window when invoking the CLI.
CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class _UsageEndpointThrottled(RequestFailedError):
    """The usage endpoint answered 429.

    Separate from "the endpoint is down", because the response differs: a
    throttle means back off for a long time, not retry on the next poll.
    """


@dataclass(frozen=True)
class ClaudeCredentials:
    """OAuth token read from the CLI file. Never log access_token."""

    access_token: str
    expires_at_ms: int | None  # unix epoch in milliseconds
    source: Path
    # Name of the WSL distro the credentials came from; None = Windows file.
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
    """Parse the contents of .credentials.json; None when the shape is unknown."""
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


# -- WSL (stage 4) ----------------------------------------------------------
#
# When there are no credentials on Windows, look for them in WSL distros —
# `wsl.exe -d <distro> cat ~/.claude/.credentials.json`. `wsl.exe -l -q`
# prints names in UTF-16LE, hence the dedicated decoder.


def decode_wsl_text(data: bytes) -> str:
    """Decode wsl.exe output (UTF-16LE with/without BOM, or UTF-8)."""
    if not data:
        return ""
    if data.startswith(b"\xff\xfe"):
        return data[2:].decode("utf-16-le", errors="replace")
    # Heuristic: many zero bytes at odd positions means UTF-16LE.
    sample = data[:128]
    if len(sample) >= 2:
        zero_high = sum(1 for i in range(1, len(sample), 2) if sample[i] == 0)
        if zero_high * 2 >= len(sample) // 2:
            return data.decode("utf-16-le", errors="replace")
    return data.decode("utf-8", errors="replace")


def list_wsl_distros(timeout_s: float = 5.0) -> list[str]:
    """Return names of installed WSL distros (empty list off Windows)."""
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
    """Read ~/.claude/.credentials.json from inside a WSL distro."""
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
    """Refresh the token via `claude -p .` run inside WSL."""
    log.info("refreshing Claude token via CLI in WSL (%s)", distro)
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
        log.warning("Claude token refresh in WSL failed: %s", error)


def parse_usage_response(data: Mapping[str, Any]) -> tuple[UsageWindow, UsageWindow]:
    """Parse the /api/oauth/usage response -> (5h window, 7d window)."""

    def window(bucket: Any) -> UsageWindow:
        if not isinstance(bucket, Mapping):
            return UsageWindow()
        utilization = bucket.get("utilization")
        percent = float(utilization) if isinstance(utilization, (int, float)) else None
        return UsageWindow(percent=percent, resets_at=parse_iso8601(bucket.get("resets_at")))

    return window(data.get("five_hour")), window(data.get("seven_day"))


def parse_scoped_limits(data: Mapping[str, Any]) -> tuple[ScopedUsage, ...]:
    """Read per-model limits from the usage response's ``limits`` array.

    That array lists every limit uniformly. Most entries are account-wide —
    ``session`` and ``weekly_all``, already covered by parse_usage_response's
    top-level ``five_hour``/``seven_day`` — but some carry a
    ``scope.model.display_name`` and apply to just that model (Claude's
    per-model weekly caps, e.g. Fable)::

        {"kind": "weekly_scoped", "percent": 0, "resets_at": "<iso>",
         "scope": {"model": {"display_name": "Fable"}}}

    We keep only the model-scoped entries and read the model name from the
    response — never a hard-coded "Fable" — so any cap the vendor adds later
    appears without a code change. The Messages API fallback has no ``limits``
    array, so this returns nothing there and the UI shows no per-model rows.
    """
    limits = data.get("limits")
    if not isinstance(limits, list):
        return ()
    scoped: list[ScopedUsage] = []
    for entry in limits:
        if not isinstance(entry, Mapping):
            continue
        scope = entry.get("scope")
        model = scope.get("model") if isinstance(scope, Mapping) else None
        label = model.get("display_name") if isinstance(model, Mapping) else None
        if not isinstance(label, str) or not label:
            continue
        percent = entry.get("percent")
        has_percent = isinstance(percent, (int, float)) and not isinstance(percent, bool)
        window = UsageWindow(
            percent=float(percent) if has_percent else None,
            resets_at=parse_iso8601(entry.get("resets_at")),
        )
        scoped.append(ScopedUsage(label=label, window=window))
    return tuple(scoped)


def parse_rate_limit_headers(headers: Mapping[str, str]) -> tuple[UsageWindow, UsageWindow]:
    """Parse Messages API rate-limit headers -> (5h window, 7d window).

    Note: the ``*-utilization`` headers are a fraction 0–1 (unlike the usage
    endpoint, which returns percentages). ``*-reset`` is a unix epoch in
    seconds.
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

    # On a full rejection (status=rejected) the utilization headers can be
    # zero — we then treat the representative window as 100%.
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


#: Where the native installer puts the CLI — not always on a GUI app's PATH.
NATIVE_CLI_PATH = (
    Path.home() / ".local" / "bin" / ("claude.exe" if sys.platform == "win32" else "claude")
)


#: The minimal prompt. Without --no-session-persistence every refresh leaves a
#: stored session that /resume and session pickers then list.
REFRESH_ARGS = ["-p", ".", "--no-session-persistence"]


def _resolve_cli_command() -> list[str]:
    """Command that launches the Claude CLI with a minimal prompt.

    Two installs exist: the native one (``claude.exe`` in ``~/.local/bin``)
    and npm's (a ``claude.cmd`` shim). Looking only for the shim left native
    installs without token refresh, so search PATH for either, then the
    native location. A batch shim has to run through ``cmd.exe``.
    """
    found = shutil.which("claude")
    if found is None and NATIVE_CLI_PATH.exists():
        found = str(NATIVE_CLI_PATH)
    if found is None:
        found = "claude.cmd" if sys.platform == "win32" else "claude"
    if found.lower().endswith((".cmd", ".bat")):
        return ["cmd.exe", "/c", found, *REFRESH_ARGS]
    return [found, *REFRESH_ARGS]


def cli_refresh_token(config_dir: Path | None = None) -> None:
    """Run the local Claude CLI with a minimal prompt so that the CLI itself
    refreshes the OAuth token and rewrites .credentials.json. Best-effort —
    failures are logged, the outcome is judged by re-reading the file.

    ``config_dir`` selects the account: the CLI gets it as
    ``CLAUDE_CONFIG_DIR``; None means the default ``~/.claude``, so an
    inherited ``CLAUDE_CONFIG_DIR`` is dropped rather than refreshing some
    other account's token."""
    cmd = _resolve_cli_command()
    log.info("refreshing Claude token via CLI: %s", cmd[0])
    try:
        env_overrides = {"CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CONFIG_DIR"}
        import os

        env = {k: v for k, v in os.environ.items() if k not in env_overrides}
        if config_dir is not None:
            env["CLAUDE_CONFIG_DIR"] = str(config_dir)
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
        log.warning("Claude token refresh via CLI failed: %s", error)


class ClaudeProvider(Provider):
    """Claude Code limits provider (5h and 7d windows)."""

    name = "claude"
    display_name = "Claude Code"

    def __init__(
        self,
        credentials_path: Path | None = None,
        *,
        config_dir: Path | None = None,
        name: str | None = None,
        display_name: str | None = None,
    ) -> None:
        """``config_dir`` reads another account's Claude config dir instead of
        ``~/.claude``; such an account never falls back to WSL, which would
        find the default account there. ``name``/``display_name`` tell the
        accounts apart in the UI and must be unique per provider instance."""
        if config_dir is not None:
            credentials_path = credentials_path or config_dir / ".credentials.json"
        self._credentials_path = credentials_path or default_credentials_path()
        self._config_dir = config_dir
        if name is not None:
            self.name = name
        if display_name is not None:
            self.display_name = display_name
        #: time.monotonic() before which the usage endpoint is not worth
        #: asking; 0 = ask now. See USAGE_THROTTLE_COOLDOWN_S.
        self._usage_retry_at = 0.0

    # -- credentials ---------------------------------------------------

    def _read_credentials(self) -> ClaudeCredentials | None:
        path = self._credentials_path
        try:
            content = path.read_text(encoding="utf-8")
        except OSError:
            return None if self._config_dir else self._read_wsl_credentials()
        creds = parse_credentials(content, path)
        if creds is None:
            log.warning("unknown credentials file structure: %s", path)
        return creds

    def _read_wsl_credentials(self) -> ClaudeCredentials | None:
        """Fallback: the first valid credentials found in a WSL distro."""
        for distro in list_wsl_distros():
            creds = read_wsl_credentials(distro)
            if creds is not None:
                return creds
        return None

    def _credentials_or_raise(self) -> ClaudeCredentials:
        creds = self._read_credentials()
        if creds is None:
            raise NoCredentialsError(
                "no Claude credentials — sign in by running `claude` in a terminal"
            )
        if creds.is_expired():
            log.info("Claude token expired — trying to refresh via CLI")
            if creds.wsl_distro:
                cli_refresh_token_wsl(creds.wsl_distro)
            else:
                cli_refresh_token(self._config_dir)
            creds = self._read_credentials()
            if creds is None or creds.is_expired():
                raise TokenExpiredError(
                    "Claude token expired and the CLI did not refresh it — run `claude`"
                )
        return creds

    # -- HTTP ----------------------------------------------------------

    def fetch(self) -> UsageSnapshot:
        """Read the limits, preferring the usage endpoint over the fallback.

        The fallback is not free: it POSTs to the Messages API, so it spends a
        sliver of the very quota it reports. That is fine occasionally and
        wrong to do while also hammering an endpoint that has already told us
        to go away — hence the cooldown.
        """
        creds = self._credentials_or_raise()
        if time.monotonic() >= self._usage_retry_at:
            try:
                snapshot = self._fetch_usage_endpoint(creds.access_token)
            except AuthRequiredError:
                raise
            except _UsageEndpointThrottled:
                self._usage_retry_at = time.monotonic() + USAGE_THROTTLE_COOLDOWN_S
                log.info(
                    "usage endpoint rate limited — Messages API fallback for the "
                    "next %d min",
                    USAGE_THROTTLE_COOLDOWN_S // 60,
                )
            except RequestFailedError as error:
                log.info("usage endpoint unavailable (%s) — falling back", error)
            else:
                self._usage_retry_at = 0.0
                return snapshot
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
            raise RequestFailedError(f"usage endpoint: network error: {type(error).__name__}")
        if response.status_code in (401, 403):
            raise AuthRequiredError(
                f"usage endpoint returned {response.status_code} — sign in again"
            )
        if response.status_code == 429:
            raise _UsageEndpointThrottled("usage endpoint returned 429")
        if response.status_code != 200:
            raise RequestFailedError(f"usage endpoint returned {response.status_code}")
        try:
            data = response.json()
        except ValueError:
            raise RequestFailedError("usage endpoint: unparsable JSON")
        session, weekly = parse_usage_response(data)
        return UsageSnapshot(
            provider=self.name,
            session=session,
            weekly=weekly,
            scoped=parse_scoped_limits(data),
            raw=data,
        )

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
                    f"Messages API returned {response.status_code} — sign in again"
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
        raise RequestFailedError("usage endpoint and Messages API fallback both failed")
