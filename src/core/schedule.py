"""Pure polling schedule logic (no Qt — testable and portable)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..providers import Provider

MAX_BACKOFF_S = 900.0


def compute_backoff(consecutive_failures: int, base_interval_s: float) -> float:
    """Return the delay before the next attempt after a run of failures.

    0 failures -> the normal interval; then 2x, 4x, 8x... up to MAX_BACKOFF_S.
    """
    if consecutive_failures <= 0:
        return base_interval_s
    return min(base_interval_s * (2.0 ** consecutive_failures), MAX_BACKOFF_S)


@dataclass
class ProviderSchedule:
    """Schedule state of a single provider."""

    provider: "Provider"
    consecutive_failures: int = 0
    next_poll_at: float = 0.0  # time.monotonic(); 0 = immediately

    def record_success(self, base_interval_s: float, now: float) -> None:
        self.consecutive_failures = 0
        self.next_poll_at = now + base_interval_s

    def record_failure(self, base_interval_s: float, now: float) -> None:
        self.consecutive_failures += 1
        self.next_poll_at = now + compute_backoff(
            self.consecutive_failures, base_interval_s
        )
