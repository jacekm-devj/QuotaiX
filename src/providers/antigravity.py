"""Antigravity CLI (``agy``) provider.

Data source — reverse-engineered from agy 1.4.5, no public documentation:

* Credentials: the Windows Credential Manager entry ``gemini:antigravity``,
  written exclusively by the CLI; we only read it. Its blob is JSON::

      {"token": {"access_token": "...", "expiry": "<RFC 3339>", ...},
       "auth_method": "consumer", ...}

* Project: ``~/.gemini/antigravity-cli/cache/default_project_id.txt``, else
  ``cloudaicompanionProject`` from ``POST .../v1internal:loadCodeAssist``.
* Limits: ``POST https://daily-cloudcode-pa.googleapis.com/v1internal:
  retrieveUserQuotaSummary`` with ``{"project": ...}``. Response::

      {"groups": [{"displayName": "Claude and GPT models",
                   "buckets": [{"bucketId": "3p-5h", "window": "5h",
                                "remainingFraction": 1,
                                "resetTime": "<iso>"}, ...]}, ...]}

  ``remainingFraction`` is what is LEFT (0–1), so usage is its complement.
  Models in a group share its 5 h and weekly limits.
* Gemini 5 h fallback: as of October 2026 the summary only lists the
  "Claude and GPT" group for this client, although ``agy`` itself shows
  Gemini and Argon groups too. ``POST .../v1internal:retrieveUserQuota``
  still reports the Gemini 5 h window per model (``buckets[].modelId`` /
  ``remainingFraction`` / ``resetTime``, the same value across ``gemini-*``),
  so the Gemini session window comes from there until the summary carries a
  Gemini group. Gemini's weekly window and Argon have no other source yet.
* Expired token: run ``agy models`` — the CLI refreshes the token in the
  Credential Manager and it costs no quota — then read the entry again.
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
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
)

log = logging.getLogger(__name__)

API_BASE = "https://daily-cloudcode-pa.googleapis.com/v1internal"
CREDENTIAL_TARGET = "gemini:antigravity"
USER_AGENT = "antigravity"
HTTP_TIMEOUT_S = 30
CLI_REFRESH_TIMEOUT_S = 60

CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

#: Bucket ``window`` values of the two account-wide windows.
SESSION_WINDOW = "5h"
WEEKLY_WINDOW = "weekly"
#: Scoped-row suffix per window, matching the widget's column labels.
WINDOW_LABELS = {SESSION_WINDOW: "5h", WEEKLY_WINDOW: "7d"}
#: Model ids of the Gemini family in retrieveUserQuota.
GEMINI_MODEL_PREFIX = "gemini-"


@dataclass(frozen=True)
class AntigravityCredentials:
    """Token read from the Credential Manager. Never log access_token."""

    access_token: str
    expires_at: datetime | None

    def is_expired(self, now: datetime | None = None) -> bool:
        if self.expires_at is None:
            return False
        return (now or datetime.now(timezone.utc)) >= self.expires_at


def parse_go_time(value: Any) -> datetime | None:
    """Parse an RFC 3339 time as Go writes it (up to nanoseconds) to UTC.

    ``datetime.fromisoformat`` takes at most six fractional digits, Go
    writes up to nine, so the fraction is cut to microseconds first.
    """
    if not isinstance(value, str) or not value:
        return None
    trimmed = re.sub(r"(\.\d{6})\d+", r"\1", value)
    return parse_iso8601(trimmed)


def parse_credential_blob(blob: str) -> AntigravityCredentials | None:
    """Parse the Credential Manager blob; None when the shape is unknown."""
    try:
        data = json.loads(blob)
    except json.JSONDecodeError:
        return None
    token = data.get("token") if isinstance(data, dict) else None
    if not isinstance(token, dict):
        return None
    access = token.get("access_token")
    if not isinstance(access, str) or not access:
        return None
    return AntigravityCredentials(access, parse_go_time(token.get("expiry")))


def read_credential_blob(target: str = CREDENTIAL_TARGET) -> str | None:
    """Read a generic credential's blob from the Windows Credential Manager."""
    if sys.platform != "win32":
        return None
    from ctypes import wintypes

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", wintypes.FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        ]

    cred_type_generic = 1
    advapi = ctypes.windll.advapi32
    pointer = ctypes.POINTER(CREDENTIAL)()
    if not advapi.CredReadW(target, cred_type_generic, 0, ctypes.byref(pointer)):
        return None
    try:
        cred = pointer.contents
        blob = bytes(cred.CredentialBlob[: cred.CredentialBlobSize])
    finally:
        advapi.CredFree(pointer)
    for encoding in ("utf-8", "utf-16-le"):
        try:
            return blob.decode(encoding)
        except UnicodeDecodeError:
            continue
    return None


def _used_window(bucket: Mapping[str, Any]) -> UsageWindow:
    """Turn a quota bucket into a usage window.

    A window nobody has used yet reports a ``resetTime`` that slides along
    with every request (always "now + window"), so a full bucket gets no
    reset time — the widget then shows the percentage without a countdown,
    the same as a Claude window that has not started.
    """
    remaining = bucket.get("remainingFraction")
    if not isinstance(remaining, (int, float)) or isinstance(remaining, bool):
        return UsageWindow()
    remaining = max(0.0, min(1.0, float(remaining)))
    resets_at = None if remaining >= 1.0 else parse_iso8601(bucket.get("resetTime"))
    return UsageWindow(percent=(1.0 - remaining) * 100.0, resets_at=resets_at)


def _group_label(group: Mapping[str, Any]) -> str:
    """Short name of a group: "Claude and GPT models" -> "Claude and GPT"."""
    name = str(group.get("displayName") or "").strip()
    return re.sub(r"\s+models?$", "", name, flags=re.IGNORECASE) or "Other"


def _is_gemini_group(group: Mapping[str, Any]) -> bool:
    """The general Gemini group — not the separately capped Argon one."""
    name = str(group.get("displayName") or "").lower()
    return "gemini" in name and "argon" not in name


def parse_quota_summary(
    data: Mapping[str, Any],
) -> tuple[UsageWindow, UsageWindow, tuple[ScopedUsage, ...]]:
    """Parse retrieveUserQuotaSummary -> (Gemini 5h, Gemini weekly, scoped).

    The Gemini group fills the account-wide windows. Every other group
    becomes scoped rows labelled by the group — "Gemini 4 Argon" for a
    group with one window, "Claude and GPT 5h"/"... 7d" for one with both —
    so a group the vendor adds later shows up without a code change.
    """
    session, weekly = UsageWindow(), UsageWindow()
    scoped: list[ScopedUsage] = []
    groups = data.get("groups")
    for group in groups if isinstance(groups, list) else []:
        if not isinstance(group, Mapping):
            continue
        buckets = [
            b
            for b in group.get("buckets") or []
            if isinstance(b, Mapping) and not b.get("disabled")
        ]
        if _is_gemini_group(group):
            for bucket in buckets:
                if bucket.get("window") == SESSION_WINDOW:
                    session = _used_window(bucket)
                elif bucket.get("window") == WEEKLY_WINDOW:
                    weekly = _used_window(bucket)
            continue
        label = _group_label(group)
        for bucket in buckets:
            suffix = WINDOW_LABELS.get(str(bucket.get("window")), "")
            row = f"{label} {suffix}" if len(buckets) > 1 and suffix else label
            scoped.append(ScopedUsage(label=row, window=_used_window(bucket)))
    return session, weekly, tuple(scoped)


def parse_gemini_session(data: Mapping[str, Any]) -> UsageWindow:
    """Gemini's 5 h window from retrieveUserQuota's per-model buckets.

    All Gemini models share one window, so they carry the same fraction; the
    lowest one is taken anyway, in case they ever differ.
    """
    buckets = data.get("buckets")
    gemini: list[Mapping[str, Any]] = []
    for bucket in buckets if isinstance(buckets, list) else []:
        if not isinstance(bucket, Mapping):
            continue
        if not str(bucket.get("modelId", "")).startswith(GEMINI_MODEL_PREFIX):
            continue
        if isinstance(bucket.get("remainingFraction"), (int, float)):
            gemini.append(bucket)
    if not gemini:
        return UsageWindow()
    return _used_window(min(gemini, key=lambda b: float(b["remainingFraction"])))


def default_project_path() -> Path:
    return Path.home() / ".gemini" / "antigravity-cli" / "cache" / "default_project_id.txt"


def _resolve_cli() -> str | None:
    found = shutil.which("agy")
    if found:
        return found
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidate = Path(local) / "agy" / "bin" / "agy.exe"
        if candidate.exists():
            return str(candidate)
    return None


def cli_refresh_token() -> None:
    """Run ``agy models`` so the CLI refreshes its token. Best-effort — the
    outcome is judged by reading the credential again."""
    cli = _resolve_cli()
    if cli is None:
        log.warning("Antigravity CLI (agy) not found — cannot refresh the token")
        return
    log.info("refreshing Antigravity token via CLI")
    try:
        subprocess.run(
            [cli, "models"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=CLI_REFRESH_TIMEOUT_S,
            creationflags=CREATE_NO_WINDOW,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        log.warning("Antigravity token refresh via CLI failed: %s", error)


class AntigravityProvider(Provider):
    """Antigravity limits: Gemini 5h/weekly plus per-group scoped rows."""

    name = "antigravity"
    display_name = "Antigravity"

    def __init__(self, project_path: Path | None = None) -> None:
        self._project_path = project_path or default_project_path()
        self._project: str | None = None

    # -- credentials ---------------------------------------------------

    def _read_credentials(self) -> AntigravityCredentials | None:
        blob = read_credential_blob()
        if blob is None:
            return None
        creds = parse_credential_blob(blob)
        if creds is None:
            log.warning("unknown Antigravity credential structure")
        return creds

    def _credentials_or_raise(self) -> AntigravityCredentials:
        creds = self._read_credentials()
        if creds is None:
            raise NoCredentialsError(
                "no Antigravity credentials — sign in by running `agy` in a terminal"
            )
        if creds.is_expired():
            log.info("Antigravity token expired — trying to refresh via CLI")
            cli_refresh_token()
            creds = self._read_credentials()
            if creds is None or creds.is_expired():
                raise TokenExpiredError(
                    "Antigravity token expired and the CLI did not refresh it — run `agy`"
                )
        return creds

    # -- HTTP ----------------------------------------------------------

    def _post(self, method: str, token: str, body: Mapping[str, Any]) -> dict[str, Any]:
        try:
            response = requests.post(
                f"{API_BASE}:{method}",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "User-Agent": USER_AGENT,
                },
                json=body,
                timeout=HTTP_TIMEOUT_S,
            )
        except requests.RequestException as error:
            raise RequestFailedError(f"{method}: network error: {type(error).__name__}")
        if response.status_code in (401, 403):
            raise AuthRequiredError(
                f"Antigravity {method} returned {response.status_code} — sign in again"
            )
        if response.status_code != 200:
            raise RequestFailedError(f"Antigravity {method} returned {response.status_code}")
        try:
            data = response.json()
        except ValueError:
            raise RequestFailedError(f"Antigravity {method}: unparsable JSON")
        if not isinstance(data, dict):
            raise RequestFailedError(f"Antigravity {method}: unexpected response")
        return data

    def _project_id(self, token: str) -> str | None:
        """The CLI's own project, else the one loadCodeAssist assigns; cached."""
        if self._project:
            return self._project
        try:
            project = self._project_path.read_text(encoding="utf-8").strip()
        except OSError:
            project = ""
        if not project:
            data = self._post("loadCodeAssist", token, {"metadata": {"ideType": "ANTIGRAVITY"}})
            value = data.get("cloudaicompanionProject")
            project = value if isinstance(value, str) else ""
        self._project = project or None
        return self._project

    def fetch(self) -> UsageSnapshot:
        creds = self._credentials_or_raise()
        project = self._project_id(creds.access_token)
        body = {"project": project} if project else {}
        summary = self._post("retrieveUserQuotaSummary", creds.access_token, body)
        session, weekly, scoped = parse_quota_summary(summary)
        raw: dict[str, Any] = {"summary": summary}
        if session.percent is None:
            per_model = self._post("retrieveUserQuota", creds.access_token, body)
            session = parse_gemini_session(per_model)
            raw["per_model"] = per_model
        return UsageSnapshot(
            provider=self.name,
            session=session,
            weekly=weekly,
            scoped=scoped,
            raw=raw,
        )
