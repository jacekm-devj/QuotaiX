"""Wspólny interfejs providerów usage.

Ten moduł jest sercem logiki QuotaiX i celowo NIE zależy od Qt ani win32 —
będzie przepisywany 1:1 do Swifta dla wersji iOS. Trzymaj tu wyłącznie
czyste modele danych i kontrakt providera.

Kontrakt providera
------------------
Provider czyta lokalne credentiale CLI (nigdy ich nie zapisuje), odpytuje
endpoint usage swojego dostawcy i zwraca ``UsageSnapshot``:

* ``session`` — krótkie okno rozliczeniowe (Claude: 5h, Codex: okno sesyjne),
* ``weekly`` — długie okno (Claude: 7 dni, Codex: tygodniowe),
* każde okno ma procent zużycia 0–100 i moment resetu (UTC).

Błędy sygnalizowane są wyjątkami z hierarchii ``ProviderError`` — UI mapuje
je na stany widgetu ("zaloguj się", "?", retry z backoffem), nigdy nie
crashuje.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


class ProviderError(Exception):
    """Bazowy błąd providera. Komunikat NIE może zawierać sekretów."""


class NoCredentialsError(ProviderError):
    """Brak pliku credentiali — użytkownik nie zalogował się w CLI."""


class AuthRequiredError(ProviderError):
    """Endpoint odrzucił token (401/403) — wymagane ponowne logowanie."""


class TokenExpiredError(ProviderError):
    """Token wygasł i nie udało się go odświeżyć przez lokalne CLI."""


class RequestFailedError(ProviderError):
    """Błąd sieci albo nieparsowalna odpowiedź."""


@dataclass(frozen=True)
class UsageWindow:
    """Jedno okno rozliczeniowe (np. 5h albo 7d).

    percent   – zużycie okna w procentach (0.0–100.0); None = brak danych
    resets_at – moment resetu okna w UTC; None = endpoint nie podał
    """

    percent: float | None = None
    resets_at: datetime | None = None

    def remaining(self, now: datetime | None = None) -> float | None:
        """Sekundy do resetu okna (0 jeśli reset już minął), None gdy brak danych."""
        if self.resets_at is None:
            return None
        now = now or datetime.now(timezone.utc)
        return max(0.0, (self.resets_at - now).total_seconds())

    def countdown_text(self, now: datetime | None = None) -> str:
        """Odliczanie ``hh:mm`` do resetu; pusty string gdy brak danych."""
        secs = self.remaining(now)
        if secs is None:
            return ""
        total_minutes = int(secs) // 60
        hours, minutes = divmod(total_minutes, 60)
        return f"{hours:02d}:{minutes:02d}"


@dataclass(frozen=True)
class UsageSnapshot:
    """Pełny odczyt limitów jednego providera w jednym momencie."""

    provider: str  # identyfikator: "claude" | "codex"
    session: UsageWindow = field(default_factory=UsageWindow)
    weekly: UsageWindow = field(default_factory=UsageWindow)
    fetched_at: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    raw: dict[str, Any] | None = None  # surowa odpowiedź do --diagnose


class Provider(abc.ABC):
    """Interfejs providera usage."""

    #: identyfikator techniczny ("claude", "codex")
    name: str
    #: nazwa pokazywana w UI ("Claude Code", "Codex")
    display_name: str

    @abc.abstractmethod
    def fetch(self) -> UsageSnapshot:
        """Pobierz aktualny stan limitów.

        Raises:
            NoCredentialsError: brak pliku credentiali (niezalogowany).
            AuthRequiredError: token odrzucony, refresh przez CLI nie pomógł.
            TokenExpiredError: token wygasł i nie dało się go odświeżyć.
            RequestFailedError: błąd sieci / parsowania.
        """


def parse_iso8601(value: str | None) -> datetime | None:
    """Parsuje timestamp ISO 8601 (np. ``2026-03-05T08:00:00.321598+00:00``).

    Zwraca datetime w UTC albo None. Wartość bez strefy traktujemy jako UTC.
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
    """Unix epoch (sekundy) -> datetime UTC; None dla braku/ujemnych wartości."""
    if value is None or value < 0:
        return None
    return datetime.fromtimestamp(value, tz=timezone.utc)
